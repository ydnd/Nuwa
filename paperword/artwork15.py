"""Keep captioned diagrams together and avoid OCR on purely decorative subimages."""
from collections import defaultdict
import re
import numpy as np
import cv2
from .model import Box,Picture

def figure(page,images,tokens,raster,render,encode,dpi):
    if not images or not tokens or page.tables or page.rotation:return set()
    by_y=defaultdict(list)
    for t in tokens:
        if t.text.strip() and t.size<24:
            by_y[round(t.box.y/3)].append(t)
    rows=[]
    for items in by_y.values():
        items.sort(key=lambda t:t.box.x)
        s=''.join(t.text for t in items).replace(' ','')
        rows.append((min(t.box.top for t in items),max(t.box.bottom for t in items),s))
    keep=set()
    for top,_,s in sorted(rows):
        if not re.match(r'^(?:Figure|FIGURE|Fig\.?|图)\s*[0-9一二三四五六七八九十]+(?:[.：:、\-]|[^\d])',s):continue
        before=max((b for a,b,st in rows if b<top-8 and len(st)>=14 and a<top-12),default=0)
        figs=[b for b in images if before<=b.y<top and b.bottom<=top+2 and b.h>=8 and b.w>=8]
        if not figs or top-max(b.bottom for b in figs)>page.height*.12:continue
        keep.update(figs)
        if (len(figs)<5 or before==0 or top-before>page.height*.44 or
                max(b.right for b in figs)-min(b.left for b in figs)<.45*page.width):continue
        if any(b not in figs and before+3<b.y<top-3 and b.h>8 for b in images):continue
        box=Box(0,before+2,page.width,top-2)
        labels=[t for t in tokens if box.contains(t.box.x,t.box.y)]
        if any(t.box.top<box.top-1 or t.box.bottom>box.bottom+1 or t.field_fill for t in labels):continue
        if not labels or sum(len(t.text) for t in labels)>320:continue
        from .labels17 import draw
        if not draw(page,box,labels,raster,render,encode,dpi,'captioned-figure',len(figs)):continue
        images[:]=[b for b in images if b not in figs]
        ids={id(t) for t in labels}
        tokens[:]=[t for t in tokens if id(t) not in ids]
    return keep

def vector_column(pg,page,tokens,raster,render,encode,dpi):
    """Preserve a tall illustrated column delimited by an actual caption and a clear gutter."""
    if page.rotation or page.tables or page.pictures or len(tokens)<250 or pg.rotation or any(pg.cropbox[:2]):return
    objects=pg.curves+pg.rects+pg.lines
    if len(objects)<60:return
    left=min(t['x0'] for t in objects)
    right=max(t['x1'] for t in objects)
    top=min(t['top'] for t in objects)
    bottom=max(t['bottom'] for t in objects)
    if right-left<.23*page.width or bottom-top<.36*page.height or top>.28*page.height:return
    if right<.498*page.width:
        left_side=True
    elif left>.502*page.width:
        left_side=False
    else:return
    mid=page.width/2
    good=[t for t in tokens if t.text.strip() and page.height*.045<t.box.y<page.height*.91]
    same=[t for t in good if (t.box.x<mid)==left_side]
    other=[t for t in good if (t.box.x<mid)!=left_side]
    if len(other)<230 or any(t.box.left-1<mid<t.box.right+1 for t in good):return
    from .geometry import as_lines
    captions=[l for l in as_lines(same) if bottom<l.box.top<bottom+34 and re.match(r'^(?:Fig(?:ure)?\.?|图)\s*\d',l.text)]
    if not captions:return
    caption=captions[0]
    labels=[t for t in same if t.box.y<caption.box.top-1]
    if not labels or any(len(l.text)>40 and l.box.bottom<top-3 for l in as_lines(labels)):return
    box=Box(0 if left_side else mid,max(0,min(top,min(t.box.top for t in labels))-2),
            mid if left_side else page.width,caption.box.top-1)
    ids={id(t) for t in labels}
    if any(t.text.strip() and box.contains(t.box.x,t.box.y) and id(t) not in ids for t in tokens):return
    from .labels17 import draw
    if not draw(page,box,labels,raster,render,encode,dpi,'vector-column'):return
    tokens[:]=[t for t in tokens if id(t) not in ids]
    page.mode='mixed'

def text_likely(gray):
    # Small icons, decorative shading and logos cannot meet the three-line text requirement.
    h,w=gray.shape
    if max(h,w)>1050:
        gray=cv2.resize(gray,None,fx=1050/max(h,w),fy=1050/max(h,w),interpolation=cv2.INTER_AREA)
    fg=np.uint8(gray<183)
    height,width=fg.shape
    if np.mean(fg)<.005:return False
    if width>120 and height>90:
        # Do not filter a real inset table, including empty forms.
        a=np.count_nonzero(fg.sum(axis=0)>height*.51)
        b=np.count_nonzero(fg.sum(axis=1)>width*.51)
        if a>=2 and b>=2:return True
    count,_,stats,_=cv2.connectedComponentsWithStats(fg,8)
    if count<=8:return False
    x,y,w,h,area=stats[1:].T
    ok=(h>=3)&(h<=height*.27)&(w<width*.26)&(area>=6)
    return np.count_nonzero(ok)>=8

def photo_paper(img):
    """Only rectify a convex sheet with strong contrast to a dark surrounding surface."""
    h,w=img.shape[:2]
    shrink=min(1.,950/max(w,h))
    mini=cv2.resize(img,None,fx=shrink,fy=shrink,interpolation=cv2.INTER_AREA)
    gray=cv2.cvtColor(mini,cv2.COLOR_BGR2GRAY)
    H,W=gray.shape
    from .camera18 import sheet,tilted
    curved=sheet(img,mini)
    if curved is not None and curved[1]['curve']>4:return curved
    edge=np.hstack([gray[0],gray[-1],gray[:,0],gray[:,-1]])
    bright=np.percentile(edge,66)>158
    if bright or np.median(edge)>102:
        from .vision16 import light_sheet
        result=light_sheet(mini)
        if result is not None:return rectify(img,gray,*result,shrink=shrink,bright=True)
        if bright:return tilted(img,mini)
    result=dark_sheet(gray)
    if result is None:return tilted(img,mini)
    if np.count_nonzero(np.any(result[0]>=[W-2,H-2],axis=1))>=2:
        aligned=tilted(img,mini)
        if aligned is not None:return aligned
    return rectify(img,gray,*result,shrink=shrink,bright=False)

def dark_sheet(gray):
    H,W=gray.shape
    smooth=cv2.GaussianBlur(gray,(9,9),0)
    _,mask=cv2.threshold(smooth,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((11,11),np.uint8))
    outlines=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]
    if not outlines:return None
    outer=max(outlines,key=cv2.contourArea)
    area=cv2.contourArea(outer)
    if not .135*W*H<area<.955*W*H or sum(cv2.contourArea(c) for c in outlines)>area*1.09:return None
    poly=cv2.approxPolyDP(cv2.convexHull(outer),.027*cv2.arcLength(outer,True),True)
    if len(poly)!=4 or not cv2.isContourConvex(poly) or abs(cv2.contourArea(poly)/area-1)>.14:return None
    pts=np.float32(poly[:,0,:])
    return pts,area

def rectify(img,gray,pts,area,shrink,bright):
    H,W=gray.shape
    h,w=img.shape[:2]
    pts=np.roll(pts,-np.argmin(pts.sum(axis=1)),axis=0)
    if pts[1,0]<pts[3,0]:pts=pts[[0,3,2,1]]
    lens=np.linalg.norm(pts-np.roll(pts,-1,axis=0),axis=1)
    if min(lens)<.18*min(W,H) or max(lens/np.roll(lens,2))>1.5:return None
    contour=np.zeros_like(gray)
    cv2.fillConvexPoly(contour,np.int32(pts),255)
    if not bright:
        edge=np.hstack([gray[0],gray[-1],gray[:,0],gray[:,-1]])
        if np.median(gray[contour>0])-np.median(edge)<45:return None
    width,height=(lens[:2]+lens[2:])/2
    s=min(.956*w/width,.956*h/height)
    width*=s;height*=s
    x=(w-width)/2;y=(h-height)/2
    dest=np.float32([[x,y],[x+width,y],[x+width,y+height],[x,y+height]])
    M=cv2.getPerspectiveTransform(pts/shrink,dest)
    out=cv2.warpPerspective(img,M,(w,h),flags=cv2.INTER_CUBIC,borderValue=(255,255,255))
    paper=np.zeros((h,w),np.uint8)
    cv2.fillConvexPoly(paper,np.int32(dest),255)
    out[paper==0]=255
    # Estimate illumination at reduced scale. Use a shared gain to retain colour differences.
    low=cv2.resize(cv2.cvtColor(out,cv2.COLOR_BGR2GRAY),(max(16,w//8),max(16,h//8)),interpolation=cv2.INTER_AREA)
    bg=cv2.GaussianBlur(cv2.dilate(low,np.ones((7,7),np.uint8)),(11,11),0)
    gain=np.clip(248/np.maximum(cv2.resize(bg,(w,h)),80).astype(np.float32),1.,2.25)
    corrected=np.minimum(255,out*gain[:,:,None]).astype(np.uint8)
    return corrected,dict(type='photo-rectified',method='colour' if bright else 'luminance',
                          corners=(pts/[W,H]).round(5).tolist(),paper_fraction=round(area/(W*H),3))
