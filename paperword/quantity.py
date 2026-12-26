"""Re-read visibly printed quantity glyphs, keeping evidence and ambiguity in the review."""
import re
import cv2
import numpy as np
from .model import Box,Cell,Token
from .refine import patch

def single_quantity(g,cell,words,token,crop,reading,score):
    """Confirm a narrow, single printed digit in an otherwise numeric price row."""
    if (cell.row==0 or cell.across!=1 or cell.down!=1 or g.origin!='raster'
            or token.confidence is None or token.confidence>=.8 or not score>=.985
            or not re.fullmatch(r'[1-9][一-鿿]',token.text) or token.text[0]!=reading
            or token.text[1] in '元万亿千百十件台个套组张只箱本吨米斤天年月时批条项份人倍折角分包'
            or token.box.w>.85*token.box.h):
        return False
    from .money import roles,verify_row,value
    gray=cv2.cvtColor(crop,cv2.COLOR_BGR2GRAY)
    mask=np.uint8(gray<185)
    x,y,w,h=cv2.boundingRect(mask)
    if (h<12 or w>.78*h or cv2.connectedComponents(mask)[0]!=2
            or (np.ptp(crop,axis=2)>45).any()):return False
    def members(c):
        b=g.bounds(c)
        return [t for t in words if b.contains(t.box.x,t.box.y)]
    columns=roles((c.col,''.join(t.text for t in members(c))) for c in g.row(0) if c.across==1)
    if not columns or columns[0]!=(cell.col,''):return False
    amounts=[reading]
    for j,_ in columns[1:]:
        c=g.cells.get((cell.row,j))
        if c is None or c.across!=1 or c.down!=1 or c.nested:return False
        found=members(c)
        if len(found)!=1 or (found[0].confidence or 0)<.95 or not value(found[0].text):return False
        amounts.append(found[0].text)
    return verify_row(amounts,columns) is True

def ruled_columns(img,region,g):
    """Split an apparent merged header only on continuous ink at a known column axis."""
    if g.rows<4 or g.cols<3:
        return
    sx,sy=img.shape[1]/region.w,img.shape[0]/region.h
    for c in list(g.cells.values()):
        if c.row>=3 or c.down!=1 or c.across<2 or c.nested or c.tokens or c.pictures:
            continue
        b=g.bounds(c)
        y0=max(0,round((b.top-region.top)*sy)+3)
        y1=min(img.shape[0],round((b.bottom-region.top)*sy)-3)
        if y1-y0<18:
            continue
        boundaries=[c.col]
        for j in range(c.col+1,c.col+c.across):
            x=round((g.xs[j]-region.left)*sx)
            w=round(min(6,.18*min(g.xs[j]-g.xs[j-1],g.xs[j+1]-g.xs[j]))*sx)
            if not w:
                continue
            if x<w or x+w>=img.shape[1]:
                continue
            strip=img[y0:y1,x-w:x+w+1,2]<160
            # Allow a few pixels of drift in photographed rules.
            if strip.any(axis=1).mean()>.94 and strip.mean(axis=0).max()>.60:
                boundaries.append(j)
        if len(boundaries)>1:
            boundaries.append(c.col+c.across)
            for a,b in zip(boundaries,boundaries[1:]):
                g.cells[c.row,a]=Cell(c.row,a,across=b-a)

def circular_ink(img,region,page):
    """Locate circular overprints including grayscale impressions. Never redraw a seal."""
    scale=min(1,700/img.shape[1])
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    gray=cv2.resize(gray,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    ppm=gray.shape[1]/region.w
    r=max(12,round(37*ppm))
    if min(gray.shape)<3*r:
        return []
    circles=cv2.HoughCircles(cv2.GaussianBlur(gray,(3,3),1.2),cv2.HOUGH_GRADIENT,
                         1,2*r,param1=90,param2=44,minRadius=r,maxRadius=round(1.95*r))
    found=[]
    if circles is None:
        return found
    theta=np.arange(0,2*np.pi,.05)
    for x,y,radius in circles[0][:12]:
        radii=radius+np.arange(-3,4)[:,None]
        xx=np.rint(x+radii*np.cos(theta)).astype(int)
        yy=np.rint(y+radii*np.sin(theta)).astype(int)
        yy=yy.clip(0,gray.shape[0]-1)
        xx=xx.clip(0,gray.shape[1]-1)
        if (gray[yy,xx].min(axis=0)<206).mean()<.7:
            continue
        cx,cy,rad=region.left+float(x)/ppm,region.top+float(y)/ppm,float(radius)/ppm
        found.append((cx,cy,rad))
        page.review.append(dict(reason='possible-seal',bbox=[cx-rad,cy-rad,cx+rad,cy+rad]))
    return found

def match_digit(a,templates):
    """Two other rows must match the glyph at the expected centre, with a margin over alternatives."""
    h,w=a.shape
    scores=[]
    for digit,tpl in templates:
        th,tw=tpl.shape
        if th>h or tw>w:
            continue
        values=cv2.matchTemplate(a,tpl,cv2.TM_CCOEFF_NORMED)
        cy,cx=(h-th)/2,(w-tw)/2
        dx=min(w*.14,th*.42)
        dy=min(h*.22,th*.32)
        x0,y0=max(0,round(cx-dx)),max(0,round(cy-dy))
        roi=values[y0:round(cy+dy)+1,x0:round(cx+dx)+1]
        if not roi.size:
            continue
        _,score,_,(x,y)=cv2.minMaxLoc(roi)
        scores.append((score,digit,(x+x0,y+y0,tw,th)))
    if len(scores)<2:
        return None
    scores.sort(reverse=True)
    best,token,rect=scores[0]
    if best<.8 or scores[1][1]!=token or scores[1][0]<.77:
        return None
    if max((s for s,t,_ in scores if t!=token),default=0)>best-.095:
        return None
    return token,best,rect

def dark_consensus(a,templates):
    """Require two separate contrast cuts to agree on shape and location."""
    matches=[]
    for threshold in (100,145):
        refs=[(label,cv2.subtract(t,threshold)) for label,t in templates
              if int((t>threshold).sum())>=12]
        if len({t for t,_ in refs})<2:
            return
        result=match_digit(cv2.subtract(a,threshold),refs)
        if not result or result[1]<.83:
            return
        matches.append(result)
    (k,s,b),(k2,s2,c)=matches
    if k==k2 and abs(b[0]-c[0])<=2 and abs(b[1]-c[1])<=2:
        return k,min(s,s2),b


def ambiguous_neighbor(ink,x0,y,tw,th,lum,offset,strong):
    """Reject a separate adjacent stroke at type height, decimal or sign.
    Ignore only faint overprint or a fragment completely outside the text band.
    """
    components=cv2.connectedComponentsWithStats(ink.astype('uint8'))[2][1:]
    for xx,yy,ww,hh,n in components:
        if not (n>=4 and ww<th and abs(xx+ww/2-(x0+tw/2))<th):
            continue
        if yy+hh<=y or yy>=y+th:
            continue
        if hh>1.12*th or yy==0 or yy+hh==ink.shape[0]:
            continue
        if not strong:
            return True
        mark=lum[yy:yy+hh,xx+offset:xx+offset+ww]
        if (mark<110).sum()>=2:
            return True
    return False


def reread_quantities(img,region,grids,words,page,seals):
    def inside(box):
        return [t for t in words if box.contains(t.box.x,t.box.y)]
    def overlaps(box):
        return any(max(0,abs(x-box.x)-box.w/2)**2+max(0,abs(y-box.y)-box.h/2)**2 < (r*1.08)**2
                   for x,y,r in seals)
    for g in grids:
        for head in g.row(0):
            if head.across!=1 or ''.join(''.join(t.text for t in inside(g.bounds(head))).split())!='数量':
                continue
            templates=[]
            targets=[]
            for i in range(1,g.rows):
                c=g.cells.get((i,head.col))
                if not c or c.across!=1 or c.down!=1 or c.nested:
                    continue
                b=g.bounds(c)
                owned=inside(b)
                stamp=overlaps(b)
                if stamp:
                    page.review.append(dict(reason='seal-quantity',bbox=list(b),row=i+1,column=c.col+1,
                                            original=[t.text for t in owned]))
                px,area=patch(img,region,b,4)
                if px is None or min(px.shape[:2])<18:
                    continue
                lum=cv2.cvtColor(px,cv2.COLOR_BGR2GRAY)
                h,w=lum.shape
                l,r=int(w*.27),int(w*.73)
                a=cv2.subtract(cv2.subtract(255,lum[:,l:r]),30)
                if len(owned)==1 and re.fullmatch('[0-9]',owned[0].text):
                    if stamp or (owned[0].confidence or 0)<.96:
                        continue
                    mask=np.uint8(a>70)
                    # A grid line at the crop edge corrupts the bounding box
                    # of an otherwise clean reference. Never erase target ink.
                    for edge in (mask,mask[::-1]):
                        for line in edge[:max(1,h//10)]:
                            if line.mean()>.32:
                                line[:]=0
                    x,y,tw,th=cv2.boundingRect(mask)
                    if (9<th<min(h*.88,24*img.shape[1]/region.w)
                            and 3<=tw<th and .31<(x+tw/2)/a.shape[1]<.69
                            and y>=2 and x>=3 and y+th+2<=h):
                        templates.append((owned[0].text,a[y-2:y+th+2,x-3:x+tw+3]))
                elif not owned or len(owned)==1 and owned[0].text in ('I','l','|'):
                    targets.append((c,b,owned,a,area,l,w,h,stamp,lum))
                elif stamp and len(owned)==2:
                    # A mark outside the centre digit can be a stamp fragment.
                    # Keep ambiguous amounts and units, including multipliers.
                    digits=[t for t in owned if t.text.isdecimal() and abs(t.box.x-b.x)<b.w*.12]
                    noise=[t for t in owned if t.text in ('X','×') and (t.confidence or 1)<.60
                           and abs(t.box.x-b.x)>b.w*.27 and overlaps(t.box)]
                    if digits and noise and (digits[0].confidence or 0)>.96:
                        words.remove(noise[0])
                        page.review.append(dict(reason='possible-seal-echo',text=noise[0].text,bbox=list(noise[0].box)))
            if len({d for d,t in templates})<2:
                continue
            for c,b,owned,a,area,l,w,h,stamp,lum in targets:
                candidate=match_digit(a,templates)
                contrast=False
                if stamp and not candidate:
                    candidate=dark_consensus(a,templates)
                    contrast=True
                if not candidate:
                    continue
                digit,score,(x,y,tw,th)=candidate
                x+=l
                # Never silently reduce a multi-digit value, decimal or negative amount.
                ink=lum[:,round(.09*w):round(.91*w)]<165
                x0=x-round(.09*w)
                ink[:,max(0,x0-2):x0+tw+2]=False
                if not stamp and int(ink.sum())>max(4,th*.27):
                    continue
                if stamp:
                    # A second isolated glyph or a decimal adjacent to the match is ambiguous.
                    patch_lum=lum[y:y+th,x:x+tw]
                    strong=score>=.82 and int((patch_lum<100).sum())>=th
                    if ambiguous_neighbor(ink,x0,y,tw,th,lum,round(.09*w),strong):
                        continue
                box=Box(area.left+(x+3)*area.w/w,area.top+(y+2)*area.h/h,
                        area.left+(x+tw-3)*area.w/w,area.top+(y+th-2)*area.h/h)
                if owned:
                    words.remove(owned[0])
                words.append(Token(box,digit,max(6,box.h),confidence=score))
                page.review.append(dict(reason='quantity-glyph-review',bbox=list(b),text=digit,
                    original=owned[0].text if owned else '',row=c.row+1,column=c.col+1,
                    similarity=round(score,4),possible_seal=stamp,contrast_consensus=contrast))
