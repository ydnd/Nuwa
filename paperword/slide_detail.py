"""Evidence-based separation of slide masters, chart frames and axis labels."""
from collections import Counter
import cv2
import numpy as np
from .model import Box
from .native_zones import _islands


def chart_grid(pg,g,curves,page):
    """Only dissolve legend-like grids in a set of independently drawn graphs."""
    b=g.box
    if (len(curves)<3 or len(pg.lines)<90 or b.w>.41*page.width or b.h<65 or len(g.cells)>40
            or sum(len(c.text) for c in g.cells.values())>200):return False
    values=[c for c in g.cells.values() if any(ch.isdigit() for ch in c.text)]
    if len(values)>.55*len(g.cells) or sum(sum(t.isdigit() for t in c.text) for c in values)>24:return False
    traces=[p for p in curves if p.overlap(b)>.34]
    bars=[r for r in pg.rects if r.get('fill') and r['height']>1 and 0<r['width']<24
          and b.contains((r['x0']+r['x1'])/2,r['top'],1)]
    if len({round(r['x0'],1) for r in bars})>=8:return True
    if len(traces)>=2:return True
    # A grid around a single small multiple sometimes encloses only short curves.
    segments=[c for c in pg.curves if c.get('stroke') and len(c.get('pts',()))>=7 and
              c['width']>15 and c['height']>3 and b.contains((c['x0']+c['x1'])/2,(c['top']+c['bottom'])/2)]
    return (not values and len(segments)>=2) or (len(values)<=1 and len(segments)>=5)


def shadow_boxes(pg,page):
    if page.width<=1.17*page.height:return []
    return [Box(i['x0'],i['top'],i['x1'],i['bottom']) for i in pg.images if
            i['width']>=.22*page.width and i['height']<=.16*page.height
            and i['width']>3*i['height'] and i['top']<.15*page.height]


def shadow_mask(pg,page,tokens,layer,source):
    """Discard only neutral, pale shadow pixels spatially supported by visible text."""
    h,w=layer.shape[:2]
    delta=cv2.absdiff(layer,source).max(axis=2)>35
    radius=max(3,round(5*w/page.width))
    letters=cv2.dilate(delta.astype('uint8'),np.ones((radius*2+1,)*2,np.uint8))
    count=0
    main=shadow_boxes(pg,page)
    boxes=main[:]
    # Some slides split a title shadow into small tiles after the title.
    # Require a matching row and validate ink support independently per tile.
    for i in pg.images:
        if i['width']>=.22*page.width or i['width']<8:continue
        if any(abs(b.y-(i['top']+i['bottom'])/2)<4 and
               abs(i['x0']-b.right)<=.09*page.width for b in main):
            boxes.append(Box(i['x0'],i['top'],i['x1'],i['bottom']))
    for box in boxes:
        if sum(t.size>=13 and box.contains(t.box.x,t.box.y) and t.text.isalnum()
               for t in tokens)<(6 if box in main else 1):continue
        a=max(0,round(box.left*w/page.width));c=min(w,round(box.right*w/page.width))
        y=max(0,round(box.top*h/page.height));z=min(h,round(box.bottom*h/page.height))
        if a>=c or y>=z:continue
        crop=layer[y:z,a:c]
        light=(crop.min(axis=2)>=166)&(crop.min(axis=2)<255)&(np.ptp(crop,axis=2)<=2)
        ink=light&(crop.min(axis=2)<245)
        support=letters[y:z,a:c]!=0
        if ink.sum()<80 or (ink&support).sum()<.92*ink.sum():continue
        crop[light&support]=255
        count+=1
    return count


def separate(layer,page,encode):
    """Split connected plots across a sparse vertical gutter, never bisect a label."""
    h,w=layer.shape[:2]
    mask=layer.min(axis=2)<242
    area=mask.sum(axis=0)
    candidates=np.arange(round(w*.38),round(w*.62))
    if not len(candidates):return []
    x=min(candidates,key=lambda i:(area[i],abs(i-w*.5)))
    if area[x]>.12*h or min(mask[:,:x].sum(),mask[:,x:].sum())<w*h*.004:return []
    from dataclasses import replace
    pieces=[]
    for a,c in ((0,x),(x,w)):
        side=replace(page,width=page.width*(c-a)/w)
        found=_islands(layer[:,a:c],side,encode,plots=True,area_limit=.97)
        if not found:return []
        pieces.extend(replace(p,box=p.box.offset(a*page.width/w,0)) for p in found)
    if len(pieces)>120 or any(p.box.w*p.box.h>.63*page.width*page.height for p in pieces):return []
    return pieces


def is_quarter_turn(pg):
    tilted=[t for t in pg.chars if not t.get('upright',True)]
    return bool(tilted) and all('matrix' in t and abs(t['matrix'][0])+abs(t['matrix'][3])<.005
            and t['matrix'][1]*t['matrix'][2]<0 and abs(t['matrix'][1])>.05 for t in tilted)
