"""Confirm vector chart sheets independently of the grid detector."""
from .model import Box


def classify(page,pg):
    if (page.fields or page.rotation or page.labels or pg.rotation or any(pg.cropbox[:2]) or
            page.mode not in ('text','mixed') or not 150<=len(pg.chars)<=3000 or
            max(page.width,page.height)>1300 or len(pg.curves)+len(pg.rects)>10000 or
            any(r.get('type') in ('native-details','native-zones','source-panel','section-fit',
                'image-ocr','reading-columns','editable-math','flow-fallback','open-edges') for r in page.regions)
            or any(p.kind not in ('image','header-rule','vector-background') for p in page.pictures)
            or any(g.origin!='vector' or g.continued or any(c.pictures or c.nested for c in g.cells.values())
                   for g in page.tables)):
        return
    landscape=page.width>1.17*page.height
    curves=[Box(c['x0'],c['top'],c['x1'],c['bottom']) for c in pg.curves
            if c.get('stroke') and len(c.get('pts',()))>=10 and c['width']>=65 and c['height']>=8]
    bars=[r for r in pg.rects if r.get('fill') and 1<=r['width']<=48 and r['height']>=4]
    if not landscape:
        if page.tables:return
        # Two stacked plots in a printed handout, or a small plot composed
        # of individually drawn, coloured line segments in a text column.
        handout=(len(curves)>=3 and max(c.y for c in curves)-min(c.y for c in curves)>.33*page.height
                 and len(pg.chars)<800 and not pg.images)
        strokes=[r for r in pg.lines if .1<r['width']<15 and .1<r['height']<32]
        inset=(len(strokes)>=65 and len({str(r.get('stroking_color')) for r in strokes})>=2
               and len(pg.images)<=2 and max(r['x1'] for r in strokes)-min(r['x0'] for r in strokes)<.47*page.width)
        if not handout and not inset:return
        return 'handout' if handout else 'chart-inset'
    if len(pg.chars)>1800 or len(page.tables)>8 or len(pg.images)>12:return
    # Rectangular data grids stay native even when their page has charts.
    if not curves and len(bars)<10:
        from .slide_detail import shadow_boxes
        if (not page.tables and not pg.lines and len(pg.rects)<=3 and len(pg.chars)>380
                and 2<=len(pg.images)<=8 and shadow_boxes(pg,page)
                and sum(l.size>=14 for l in page.lines)>=6):
            return 'text-slide'
        if (len(page.tables)==1 and page.tables[0].box.w>.68*page.width and
                page.tables[0].box.h>.3*page.height and len(pg.images)>=1 and
                sum(bool(c.text) for c in page.tables[0].cells.values())>=.8*len(page.tables[0].cells)):
            return 'inset'
        return
    for g in page.tables:
        from .slide_detail import chart_grid
        if chart_grid(pg,g,curves,page):continue
        occupied=[c for c in g.cells.values() if c.text.strip()]
        # A repeated family of curves crossing an apparent data grid supports
        # an axis classification even when legend keys fill some of its cells.
        if (len(curves)>=3 and len(pg.lines)>=90 and g.box.w<.41*page.width
                and len(g.cells)<35 and sum(len(c.text) for c in occupied)<200
                and sum(c.w>.45*g.box.w and c.h>6 and c.overlap(g.box)>.40 for c in curves)>=1
                and sum(any(k.isdigit() for k in cell.text) for cell in occupied)<.65*len(g.cells)):
            continue
        if len(occupied)<=.25*len(g.cells) and sum(len(c.text) for c in occupied)<=90:continue
        if (len(occupied)>.7*len(g.cells) or g.box.w>.52*page.width
                or not any(c.w>.48*g.box.w and c.h>.1*g.box.h and c.overlap(g.box)>.55 for c in curves)):
            return
    return 'chart-sheet'


def recover(pg,raster,page,tokens,dpi,render,encode):
    import pypdfium2 as pdf
    import cv2
    from .series_panels import _apply
    route=classify(page,pg)
    from .slide_detail import is_quarter_turn
    if not route or any(t.confidence is not None or t.inline_math or t.field_fill for t in tokens):return
    if any(t.rotated for t in tokens) and (route!='chart-sheet' or not is_quarter_turn(pg)):return
    try:
        _apply(pg,raster,page,tokens,dpi,render,encode,(route,[]),sheet=True)
    except (ValueError,RuntimeError,OverflowError,cv2.error,pdf.PdfiumError):
        page.warnings.append('无法独立核对图形与标签，保留原排版。')
