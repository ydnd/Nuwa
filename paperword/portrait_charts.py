"""Distinguish plotted paths from genuine numeric grids in portrait reports."""
from .model import Box
from .slide_detail import is_quarter_turn


def identify(page,pg):
    if (page.width>page.height or page.rotation or page.labels or page.fields
            or pg.rotation or any(pg.cropbox[:2]) or page.mode not in ('text','mixed')
            or not 160<=len(pg.chars)<=5200 or not 0<=len(page.tables)<=8
            or max(page.width,page.height)>1300 or len(pg.lines)+len(pg.curves)+len(pg.rects)>3000
            or any(r['type'] in ('reading-columns','native-details','native-zones','source-panel','section-fit',
                   'open-edges','image-ocr','editable-math') for r in page.regions)
            or any(p.kind not in ('header-rule','image','vector-background') for p in page.pictures)
            or any(g.origin!='vector' or any(c.pictures or c.nested for c in g.cells.values())
                   for g in page.tables)):return
    lines=[l for l in pg.lines if l['width']>.1 and l['height']>.1]
    strokes=[Box(c['x0'],c['top'],c['x1'],c['bottom']) for c in pg.curves
             if c.get('stroke') and len(c.get('pts',()))>=7 and c['width']>=36 and c['height']>=4]
    def inside(b,x):
        return b.contains((x['x0']+x['x1'])/2,(x['top']+x['bottom'])/2,1)
    if not page.tables:
        if len(strokes)>=2 and len(pg.curves)>=40 and len(pg.images)<=2 and len(pg.chars)<2500:
            return []
        return
    keep=[]
    for g in page.tables:
        b=g.box
        cells=[c for c in g.cells.values() if c.text.strip()]
        numeric=sum(any(z.isdecimal() for z in c.text) for c in cells)
        # Preserve populated rows. An axis or legend is sparse even when the
        # document contains several plotted series inside the same grid.
        linked=sum(inside(b,l) for l in lines)
        sparse=(not cells or (len(cells)<=.24*len(g.cells) and numeric<=.20*len(g.cells))
                or (linked>=14 and len(cells)<=4 and len(cells)<.42*len(g.cells)
                    and all(len(c.text.strip())<=10 for c in cells)))
        if b.h<50 or b.w<80 or not sparse:
            keep.append(g)
            continue
        bars=[r for r in pg.rects if r.get('fill') and inside(b,r) and
              (3<r['width']<b.w*.9 and 2<r['height']<b.h*.25 or 1<r['width']<20 and r['height']>=4)]
        paths=sum(s.overlap(b)>.55 and s.w>=b.w*.36 for s in strokes)
        if not (linked>=12 or len(bars)>=6 or paths>=2 or (paths and not cells)
                or (linked>=7 and len(lines)>35 and len(cells)<=2)):
            keep.append(g)
    if len(keep)==len(page.tables):return
    if any(g.box.left<0 or g.box.right>page.width+1 or g.box.bottom>page.height for g in keep):return
    if len(keep)>1 and any(g.box.top<q.box.bottom for g,q in zip(sorted(keep,key=lambda g:g.box.top)[1:],
                               sorted(keep,key=lambda g:g.box.top))):return
    return keep


def recover(page,pg,raster,tokens,dpi,render,encode):
    import pypdfium2 as pdf
    import cv2
    from .series_panels import _apply
    kept=identify(page,pg)
    if kept is None or any(t.confidence is not None or t.inline_math or t.field_fill for t in tokens):return
    if any(t.rotated for t in tokens) and not is_quarter_turn(pg):return
    try:
        _apply(pg,raster,page,tokens,dpi,render,encode,('report-chart',[]),sheet=True,retained=kept)
    except (ValueError,RuntimeError,OverflowError,pdf.PdfiumError,cv2.error):
        page.warnings.append('报告图表未能与正文分离，已保留常规排版。')
