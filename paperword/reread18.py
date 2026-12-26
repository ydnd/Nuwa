"""Trace curved Han text lines using only visible ink. Read missing lines in a small batch."""
import re
import cv2
import numpy as np
from .model import Box,Token

HAN=re.compile('[一-鿿]')

def traces(img,region,words,*,pitch_px=None):
    h,w=img.shape[:2]
    sx,sy=region.w/w,region.h/h
    widths=[t.box.w/sx/len(t.text) for t in words if len(HAN.findall(t.text))>=6]
    if pitch_px is not None:
        pitch=pitch_px
    elif len(widths)<3:
        # Sparse landscape forms with decorative borders can lose entire
        # lines, so estimate character width from the smaller printed rows.
        if w<=h or len(words)>12:return
        pitch=float(np.median([t.box.h/sy for t in words]))*.83
    else:pitch=float(np.median(widths))
    if not 9<pitch<85:return
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    ink=cv2.adaptiveThreshold(gray,1,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,int(pitch*.60)*2+1,27)
    # Remove long rules and large solid patches before joining adjacent glyphs.
    _,cc,stats,_=cv2.connectedComponentsWithStats(ink)
    _,_,ww,hh,aa=stats.T
    good=(ww<pitch*2.2)&(hh<pitch*1.48)&(aa>4)
    ink=np.uint8(good[cc])
    kernel=np.ones((max(2,round(pitch*.16)),round(pitch*.94)),np.uint8)
    block=cv2.dilate(ink,kernel)
    _,cc,stats,_=cv2.connectedComponentsWithStats(block)
    for i,(x,y,b,d,area) in enumerate(stats[1:],1):
        if b<max(pitch*7,w*.14) or not pitch*.54<d<pitch*4:continue
        yy,xx=np.where((cc[y:y+d,x:x+b]==i)&(ink[y:y+d,x:x+b]>0))
        if len(xx)<200:continue
        z=xx/(b-1)-.5
        coeff=np.polyfit(z,yy,2)
        if abs(coeff[1])>b*.22 or abs(coeff[0])>b*.37:continue
        dist=np.abs(np.polyval(coeff,z)-yy)
        if np.percentile(dist,95)>pitch*.64:continue
        center=float(y+coeff[2])
        box=Box(float(x*sx),float((center-.59*pitch)*sy),float((x+b)*sx),float((center+.59*pitch)*sy))
        if any(abs(t.box.y-box.y)<pitch*sy*.66 and
               min(t.box.right,box.right)-max(t.box.left,box.left)>.23*min(t.box.w,box.w) for t in words):continue
        dy,dx=np.indices((round(1.43*pitch),b),dtype='f')
        line=np.polyval(coeff,dx/(b-1)-.5)
        crop=cv2.remap(img,(dx+x).astype('f'),(dy+line+y-.71*pitch).astype('f'),cv2.INTER_CUBIC,borderValue=(255,255,255))
        yield box,crop
        if i>8000:return

def supplement(ocr,img,region,words,page):
    if len(words)<4 or sum(len(HAN.findall(t.text)) for t in words)<10:return
    from itertools import islice
    items=list(islice(traces(img,region,words),18))
    if not items:return
    added=0
    for (box,_),(text,score) in zip(items,ocr.read_cells([a for _,a in items])):
        if score<.84 or len(HAN.findall(text))<5:continue
        if any(abs(t.box.y-box.y)<1.8*box.h and text[:6] in t.text for t in words):continue
        if any(abs(t.box.y-box.y)<.55*box.h and box.overlap(t.box)>.19 for t in words):continue
        size=max(6,min(42,box.h*.84,box.w/sum(.55 if ord(c)<256 else 1 for c in text)))
        words.append(Token(box,text.strip(),round(size*2)/2,confidence=float(score)))
        page.review.append(dict(reason='photo-recovered',text=text[:90],bbox=list(box),confidence=round(score,3)))
        added+=1
    if added:
        words.sort(key=lambda t:(t.box.y,t.box.left))
        page.regions.append(dict(type='photo-recovery',lines=added))

def photo_columns(page):
    """Require three sustained, parallel tracks and two genuinely empty gutters."""
    if page.tables or page.rotation or len(page.lines)<9:return
    w=page.width
    rows=[(i,t) for i,l in enumerate(page.lines) for t in l.tokens if
          .17*w<t.box.w<.34*w and len(HAN.findall(t.text))>=6]
    if len(rows)<21:return
    # A short title can be as wide as a column. Locate the body from
    # simultaneous runs first, before testing the actual whitespace.
    shared=[(i,t) for i,t in rows if any(abs(t.box.y-u.box.y)<max(t.size,u.size)*1.5
            and abs(t.box.x-u.box.x)>.16*w for _,u in rows)]
    if len(shared)<18:return
    rows=[(i,t) for i,t in rows if shared[0][0]<=i<=shared[-1][0]]
    centers=np.quantile([t.box.x for _,t in rows],[.15,.5,.85])
    buckets=[[],[],[]]
    for _,t in rows:
        buckets[int(np.argmin(abs(centers-t.box.x)))].append(t)
    if min(map(len,buckets))<6:return
    first=min(i for i,_ in rows)
    end=max(i for i,_ in rows)+1
    cuts=[]
    for a,b in zip(buckets,buckets[1:]):
        low=max(t.box.right for t in a)
        high=min(t.box.left for t in b)
        if not 1<high-low<w*.1:return
        cuts.append((low+high)*.5)
    def safe(l):
        return not any(t.box.left<x<t.box.right for t in l.tokens for x in cuts)
    if not all(safe(l) for l in page.lines[first:end]):return
    while end<len(page.lines) and safe(page.lines[end]) and page.lines[end].box.top-page.lines[end-1].box.bottom<15:
        end+=1
    if any(max(t.box.y for t in b)-min(t.box.y for t in b)<page.height*.12 for b in buckets):return
    return dict(type='reading-columns',first=first,end=end,cuts=cuts,columns=3,scan=True,tracks=True)

def lower_illustration(page,layout,source,encode):
    """Keep a large colour plate below parallel columns. Never swallow body text."""
    from .model import Picture
    w=640
    h=round(w*page.height/page.width)
    if h<450 or h>1600:return
    y0=max(l.box.bottom for l in page.lines[:layout['end']])
    if y0>page.height*.72:return
    small=cv2.resize(source,(w,h),interpolation=cv2.INTER_AREA)
    saturation=cv2.cvtColor(small,cv2.COLOR_BGR2HSV)[:,:,1]
    dense=cv2.blur(np.float32(saturation>50),(25,25))>.43
    dense[:round(h*y0/page.height)+5]=False
    mask=cv2.morphologyEx(np.uint8(dense),cv2.MORPH_CLOSE,np.ones((21,21),np.uint8))
    for c in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,b,d=cv2.boundingRect(c)
        if b<w*.32 or d<h*.18 or b*d>w*h*.37 or cv2.contourArea(c)<.78*b*d:continue
        if np.std(small[y:y+d,x:x+b,1])<25:continue
        plate=Box(max(0,x-4)*page.width/w,(y-4)*page.height/h,
                  min(w,x+b+4)*page.width/w,min(h,y+d+4)*page.height/h)
        inside=[]
        for i,line in enumerate(page.lines[layout['end']:],layout['end']):
            ratio=line.box.overlap(plate)
            if ratio==0:continue
            if ratio<.4 and line.box.left>plate.x:
                plate=plate._replace(right=line.box.left)
            elif ratio>.99 and not HAN.search(line.text) and line.box.w<plate.w*.8:
                inside.append(i)
            else:return
        if len(inside)>3 or any(page.lines[i].box.overlap(plate)<.99 for i in inside):return
        if page.footer and page.footer.box.overlap(plate):return
        if any(.02<p.box.overlap(plate)<.99 for p in page.pictures):return
        sy,sx=source.shape[0]/page.height,source.shape[1]/page.width
        crop=source[round(plate.top*sy):round(plate.bottom*sy),round(plate.left*sx):round(plate.right*sx)]
        picture=Picture(plate,encode(crop),'illustration')
        page.pictures=[p for p in page.pictures if p.box.overlap(plate)<.99]+[picture]
        for i in reversed(inside):page.lines.pop(i)
        page.regions.append(dict(type='photo-illustration',bbox=list(plate),embedded_lines=len(inside)))
        if inside:page.warnings.append('插图内有文字随原图保留，请对照原件核查。')
        return
