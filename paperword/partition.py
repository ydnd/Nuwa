"""Keep side-by-side source objects from consuming the same vertical space twice."""
from dataclasses import replace
from statistics import median
from bisect import bisect_right
from .model import Grid


def row_tracks(page):
    """Split only repeated full-width merges supported by actual header boundaries."""
    if page.fields or len(page.tables)!=1 or page.labels:return
    g=page.tables[0]
    if (g.origin!='vector' or not 4<=g.cols<=10 or not 9<=g.rows<=65 or g.continued or
            any(c.down>1 or c.nested or c.pictures for c in g.cells.values())):return
    if len(g.row(1))!=g.cols or sum(c.across==g.cols for c in g.cells.values())<g.rows*.65:return
    changes={}
    for c in g.cells.values():
        if c.across!=g.cols or c.row<2:continue
        parts=[[] for _ in range(g.cols)]
        for t in c.tokens:
            col=bisect_right(g.xs,t.box.x)-1
            if not 0<=col<g.cols or t.rotated or t.confidence is not None:return
            if t.text.strip() and (t.box.left<g.xs[col]-1.2 or t.box.right>g.xs[col+1]+1.2):return
            parts[col].append(t)
        if not any(t.text.strip() for p in parts[1:] for t in p):continue
        if (not parts[0] or sum(any(t.text.strip() for t in p) for p in parts)<3
                or not any(t.text.isdecimal() for p in parts[1:] for t in p)):return
        for col,tokens in enumerate(parts):
            borders=dict(c.borders) if c.borders else {}
            if col:borders.pop('left',None)
            if col+1<g.cols:borders.pop('right',None)
            changes[c.row,col]=replace(c,col=col,across=1,tokens=tokens,borders=borders)
    if len(changes)<g.cols*max(5,g.rows*.5):return
    page.tables=[replace(g,cells={**g.cells,**changes})]
    page.regions.append(dict(type='row-tracks',rows=len(changes)//g.cols,columns=g.cols))


def predicted(page):
    from .writer import blocks
    y=1;conflicts=0
    for item in blocks(page):
        if isinstance(item,Grid):
            y=max(y,item.box.top)+item.box.h
            continue
        top=item[0].box.top;size=item[0].size
        pitch=(item[-1].box.top-top)/(len(item)-1) if len(item)>1 else 1.16*size
        pitch=max(pitch,1.06*size)
        target=top-.78*max(0,pitch-size*1.1)
        conflicts+=int(target<y-.65*size)
        y=max(y,target)+len(item)*pitch
    return y,conflicts


def candidate(page,pg):
    if (page.labels or page.fields or page.mode not in ('text','mixed') or page.rotation or pg.rotation
            or any(pg.cropbox[:2]) or max(page.width,page.height)>1300
            or not 350<=len(pg.chars)<=8500 or not 8<=len(page.lines)<=180 or len(page.tables)>7
            or any(r['type'] in ('native-zones','native-details','source-panel','section-fit','open-edges',
                      'editable-math','image-ocr','vision-frames','row-tracks','flow-fallback') for r in page.regions)
            or any(g.origin!='vector' or g.continued or any(c.nested for c in g.cells.values()) for g in page.tables)
            or any(p.kind not in ('image','header-rule','vector-background') for p in page.pictures)):
        return
    landscape=page.width>page.height
    vertical=sum(not c.get('upright',True) for c in pg.chars)
    column=any(r['type']=='reading-columns' for r in page.regions)
    bottom,collisions=predicted(page)
    graph=len(pg.curves)>=12 and (len(pg.lines)+len(pg.rects)>10 or len(pg.curves)>100)
    art=bool(pg.images or graph or len(pg.lines)>=10)
    near=bottom>page.height*.91
    facing=(landscape and page.width>1000 and collisions>=12 and bottom>page.height and
            len(pg.lines)>=65 and any(g.rows>=3 and g.cols>=4 and g.box.w<page.width*.44
                                     and g.box.h>page.height*.32 for g in page.tables))
    if column:
        if not (len(pg.images)>=25 or vertical>=8 and near and collisions>12
                or len(pg.chars)>=5100 and near and page.lines[-1].box.bottom>=.92*page.height
                or (near and len(pg.chars)>3200 and page.lines[-1].box.bottom>page.height*.945
                    and (bottom>=page.height or len(pg.curves)>=10))):return
    elif not (art and near and collisions>=4 or page.tables and collisions>=10 and near
              or vertical>=12 and (graph or len(pg.chars)>1800)
              or graph and collisions>=10 and len(pg.chars)>1200
              or (collisions>=3 and near and sum(i['width']>page.width*.5 for i in pg.images)>=2)
              or (len(page.tables)==1 and page.tables[0].box.h>=.99*page.height and pg.rects)):return
    if landscape and not facing and (not graph or not vertical):return
    kept=[]
    for g in page.tables:
        b=g.box
        if b.right>page.width+1 or b.bottom>page.height+1 or b.left<-.5:
            if b.w>page.width+1 and g.rows==1 and any(c.pictures for c in g.cells.values()):continue
            return
        occupied=[c for c in g.cells.values() if c.text.strip()]
        # A grid of photos can be mistaken for black-filled table cells.
        if (not any(c.pictures for c in g.cells.values()) and len(g.cells)>=4
                and sum(c.fill=='000000' for c in g.cells.values())>=.75*len(g.cells)
                and sum(b.contains((i['x0']+i['x1'])/2,(i['top']+i['bottom'])/2)
                        and i['height']>10 and i['width']>10 for i in pg.images)>=3
                and not any(any(c.isdigit() for c in item.text) for item in occupied)):
            continue
        if not occupied and (art or any(r.get('fill') and abs(r['width']-b.w)<1
                and abs(r['height']-b.h)<1 for r in pg.rects)):continue
        if (g.rows<=3 and g.cols<=3 and b.w<page.width*.25 and b.h<page.height*.1
                and len(pg.lines)>40 and len(pg.curves)>12 and
                any(t.font=='LCIRCLE10' for l in page.lines for t in l.tokens)
                and not any(ch.isdigit() for c in occupied for ch in c.text)):
            continue
        if (landscape and graph and vertical>12 and len(page.tables)>=2 and len(occupied)<.5*len(g.cells)
                and b.w<page.width*.48 and b.h>page.height*.22 and not any(
                    v.isdecimal() for c in occupied for v in c.text)
                and (sum(t.rotated for c in occupied for t in c.tokens)>=8 or
                     sum(2<=s['width']<=14 and 2<=s['height']<=14 and
                         b.contains(s['x0'],s['top']) for s in pg.curves)>=8)):
            continue
        if landscape and graph and len(occupied)<.5*len(g.cells) and b.w<page.width*.45 and (
                sum(ch.isdecimal() for c in occupied for ch in c.text)<30
                and any(c['width']>=b.w*.55 and c['height']>6 and len(c.get('pts',()))>=8
                        and b.contains((c['x0']+c['x1'])/2,(c['top']+c['bottom'])/2) for c in pg.curves)):
            continue
        kept.append(g)
    kept.sort(key=lambda g:g.box.top)
    if any(a.box.bottom>z.box.top+1 for a,z in zip(kept,kept[1:])):
        if not (facing and len(kept)==2 and min(k.box.right for k in kept)<page.width*.5
                and max(k.box.left for k in kept)>page.width*.5):return
    return kept


def recover(page,pg,raster,tokens,dpi,render,encode):
    import cv2
    import pypdfium2 as pdf
    from .series_panels import _apply
    kept=candidate(page,pg)
    if kept is None or any(t.field_fill or t.confidence is not None or t.inline_math for t in tokens):return
    if any(t.rotated for t in tokens) and any(not c.get('upright',True) and
            (not c.get('matrix') or abs(c['matrix'][0])+abs(c['matrix'][3])>.005
             or c['matrix'][1]*c['matrix'][2]>=0) for c in pg.chars):return
    damaged={t.font for t in tokens if t.font in ('CMEX10','DejaVuMathTeXGyre','DejaVuMathTeXGyre-Regular','LCIRCLE10')
             and (t.text.startswith('(cid:') or '\ufffd' in t.text)}
    legacy=[t for t in tokens if t.font in damaged]
    if (not legacy or len(legacy)>96 or len(legacy)>.08*len(tokens)
            or any(g.box.contains(t.box.x,t.box.y) for g in kept for t in legacy)):
        legacy=[]
    try:
        _apply(pg,raster,page,tokens,dpi,render,encode,('partition',[]),sheet=True,retained=kept,
               legacy=legacy)
        if (page.labels and len(kept)==2 and kept[0].box.bottom>kept[1].box.top+1):
            page.regions.append(dict(type='facing-tables'))
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        page.warnings.append('未能核对并排内容，保留原有排版。')
