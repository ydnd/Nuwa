"""Conservative checks for figure ink hidden by table reconstruction."""
from collections import Counter
from dataclasses import replace
import cv2
import pypdfium2 as pdf
from .model import Box
from .tables import color_hex
from .vector_gaps import saturated


def enabled():
    return True


def classify(page,pg):
    if (page.fields or page.rotation or any(pg.cropbox[:2]) or pg.images or
            page.mode!='text' or not 100<=len(pg.chars)<=7200 or
            len(pg.rects)+len(pg.curves)>6000 or len(page.tables)>7 or
            any(g.origin!='vector' or g.continued or any(c.nested or c.pictures
                for c in g.cells.values())for g in page.tables)):
        return
    W,H=page.width,page.height
    if pg.rotation:
        if (pg.rotation==90 and W>H and page.tables and len(pg.lines)>=10 and
                len(pg.curves)>90 and len(pg.chars)<2000 and
                sum(bool(c.get('stroke')) and c['width']>65 and c['height']>10
                    for c in pg.curves)>=8 and
                all(g.box.h<.2*H and sum(len(c.text)for c in g.cells.values())<=20 for g in page.tables)):
            return 'diagram-paths',[]
        return
    if not page.tables or W>=H:return
    boxes=[c for c in pg.rects if c.get('fill') and min(c['width'],c['height'])>1 and saturated(c)]
    def inside(c,g):
        return g.box.contains(.5*(c['x0']+c['x1']),.5*(c['top']+c['bottom']),2)
    def short(g):
        return sum(len(c.text)for c in g.cells.values())<=250
    if len(page.tables)==1:
        grid=page.tables[0]
        if short(grid) and len(grid.cells)<=12 and sum(
                c.get('stroke',False) and 1<=c['width']<=8 and 1<=c['height']<=8 and inside(c,grid)
                for c in pg.curves)>=45:
            return 'plotted-points',[]
        thin=[c for c in boxes if c['width']<=5 and c['height']>=3 and inside(c,grid)]
        if len(thin)>=25 and len({round(c['x0']) for c in thin})>=16 and short(grid) and any(
                t['width']>.55*grid.box.w and t['height']>6 and len(t.get('pts',()))>10
                and inside(t,grid) for t in pg.curves):
            return 'dense-bars',[]
    if len(pg.lines)>24 and all(short(g) and g.box.w>.2*W and g.box.h>.09*H and any(
            t['width']>.55*g.box.w and len(t.get('pts',()))>=22 and t['height']>=8 and inside(t,g)
            for t in pg.curves) for g in page.tables):
        return 'framed-traces',[]
    # Preserve external native tables only when the plot is fully disjoint.
    if any(g.box.top<.36*H for g in page.tables):return
    limit=min(g.box.top for g in page.tables)-3
    bars=[c for c in boxes if c['bottom']<limit and 5<c['width']<.10*W and c['height']>3]
    aligned=Counter((round(c['width']),round(c['bottom']))for c in bars)
    if len(bars)>=8 and max(aligned.values())>=4 and len({int(c['x0'])for c in bars})>=5:
        return 'plot-before-grid',page.tables
    banners=[c for c in boxes if c['bottom']<limit and c['width']>.72*W and c['height']>12]
    if (len(banners)==1 and all(g.box.h<.035*H for g in page.tables) and
            any(c['top']<=banners[0]['bottom'] and c['bottom']>=banners[0]['top'] and
                color_hex(c.get('non_stroking_color'))=='FFFFFF' for c in pg.chars)):
        return 'color-heading',page.tables


def recover(page,pg,raster,tokens,dpi,render,encode):
    if not enabled():return
    chosen=classify(page,pg)
    if not chosen:return
    route,keep=chosen
    from .series_panels import _apply
    def reject():
        if not any(r.get('reason')=='graphics-review' for r in page.review):
            page.review.append(dict(reason='graphics-review',text='请核对图表内的数据或线条。'))
        page.regions.append(dict(type='plot-review',route=route))
    if raster.get_rotation()!=pg.rotation or any(t.inline_math or t.confidence is not None or t.field_fill for t in tokens):
        reject()
        return
    trial=replace(page,pictures=[],labels=[],review=list(page.review),warnings=list(page.warnings),
            regions=[s for s in page.regions if s.get('type')not in
            ('source-panel','open-rules','reading-columns','section-fit','vector-review')])
    W,H=page.width,page.height
    plates=[Box(0,0,W,.5*H),Box(0,.5*H,W,H)]
    if keep:plates=[Box(0,0,W,min(g.box.top for g in keep)-2)]
    try:
        _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',plates),sheet=True,retained=keep)
    except (ValueError,RuntimeError,OverflowError,cv2.error,pdf.PdfiumError):
        reject()
        return
    def letters(items):
        return Counter(c for t in items for c in t.text if not c.isspace())
    out=[t for line in trial.labels for t in line.tokens]
    out.extend(t for g in keep for c in g.cells.values() for t in c.tokens)
    if page.footer:out.extend(page.footer.tokens)
    if not trial.labels or not trial.pictures or letters(out)!=letters(tokens):
        reject()
        return
    trial.regions.append(dict(type='plot-layer',route=route,retained=len(keep)))
    for k in ('labels','tables','lines','pictures','regions','warnings','review'):
        setattr(page,k,getattr(trial,k))
