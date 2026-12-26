"""Optional high-resolution fallback for isolated mathematical displays with legacy TeX glyphs."""
import re
import numpy as np
from .model import Box,Picture
from .geometry import as_lines

def legacy(t):
    return t.font.startswith(('CMEX','MSAM','MSBM')) and any('\ue000'<=c<='\uf8ff' for c in t.text)

def restore(page,raster,render,encode):
    if page.tables or page.mode!='text' or page.pictures:
        return
    equations=[l for l in page.lines if l.equation]
    tokens=[t for l in page.lines if not l.equation for t in l.tokens]
    if sum(map(legacy,tokens))<4 or not any('\u4e00'<=c<='\u9fff' for t in tokens for c in t.text):
        return
    # Tall CMEX glyph boxes can overlap the preceding sentence. Cluster the prose separately.
    parts=as_lines([t for t in tokens if not legacy(t)])
    anchors=[l for l in parts if re.search(r'[\u3400-\u9fff]{2,}|[A-Za-z]{9,}',l.text)]
    if not anchors:
        return
    im=render(raster,240)
    h,w=im.shape[:2]
    sy=h/page.height
    ink=np.min(im,axis=2)<215
    occupied=ink.any(axis=1)
    def separator(point):
        y=round(point*sy)
        pad=max(3,round(4*sy))
        space=[k for k in range(max(1,y-pad),min(h-1,y+pad)) if not occupied[k-1:k+2].any()]
        return min(space,key=lambda k:abs(y-k)) if space else None
    removed=set()
    prose={id(t) for a in anchors for t in a.tokens}
    for prev,nxt in zip([None,*anchors],[*anchors,None]):
        top=prev.box.bottom if prev else 0
        base=nxt.box.top if nxt else (page.footer.box.top if page.footer else page.height)
        if any(top<=l.box.y<=base for l in equations):
            continue
        if not 20<base-top<min(200,page.height*.25):
            continue
        group=[t for t in tokens if id(t) not in prose and (top-1<t.box.y<base or legacy(t) and t.text in (chr(0xf8ee),chr(0xf8f9)) and top-10<t.box.y<top) and id(t) not in removed]
        if (len(group)<4 or not any(t.font.startswith(('CM','EU','MSAM','MSBM')) for t in group)
                or any(re.search(r'[\u3400-\u9fff]',t.text) for t in group)
                or not (any(legacy(t) for t in group) or any('=' in t.text for t in group))):
            continue
        y0=separator(max(top+2,min(t.box.top for t in group)-9))
        y1=separator(min(base-2,max(t.box.bottom for t in group)+8))
        if not y0 or not y1 or y1-y0<12 or any(not y0<=t.box.y*sy<=y1 for t in group if not legacy(t)):
            continue
        ys,xs=np.where(ink[y0:y1])
        if not len(xs):
            continue
        a,b=max(0,int(xs.min())-3),min(w,int(xs.max())+4)
        c,d=max(y0,y0+int(ys.min())-2),min(y1,y0+int(ys.max())+3)
        if b-a<15 or d-c<6:
            continue
        box=Box(a*page.width/w,c/sy,b*page.width/w,d/sy)
        page.pictures.append(Picture(box,encode(im[c:d,a:b]),'math-block'))
        page.regions.append(dict(type='math-block',bbox=list(box),glyphs=len(group)))
        removed.update(map(id,group))
    if removed:
        page.lines=sorted(as_lines([t for t in tokens if id(t) not in removed])+equations,key=lambda l:l.box.top)
        count=sum(p.kind=='math-block' for p in page.pictures)
        page.warnings.append(f'{count} 处独立公式按原图保留，公式内部不能编辑。对照原件核实符号和行号。')
