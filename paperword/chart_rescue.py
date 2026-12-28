"""Recognize chart-only monochrome paths and image mosaics missed by the flow engine."""
from .model import Box
from .series_panels import _apply
import cv2
import pypdfium2 as pdf


def classify(page,pg):
    if (page.fields or page.labels or page.rotation or any(pg.cropbox[:2]) or
            not 250<=len(pg.chars)<=7000 or max(page.width,page.height)>1300 or
            page.mode not in ('text','mixed') or len(pg.curves)+len(pg.rects)>5200 or
            any(r['type'] in ('source-panel','native-details','native-zones','image-ocr','editable-math',
                               'open-edges','section-fit','row-tracks') for r in page.regions)):return
    if page.tables:
        if any(g.origin!='vector' or g.continued or any(c.nested for c in g.cells.values()) for g in page.tables):return
        if any(c.text.strip() for g in page.tables for c in g.cells.values()):return
        if (len(pg.images)>=24 and len(pg.rects)>=20 and len(pg.curves)<10 and not pg.rotation
                and sum(c.fill=='000000' for g in page.tables for c in g.cells.values())>=
                    sum(len(g.cells) for g in page.tables)*.70
                and sum(10<i['width']<.28*page.width and 8<i['height']<.24*page.height for i in pg.images)>=20):
            return 'image-mosaic'
        if (pg.rotation==90 and page.width>page.height and len(pg.lines)>=20 and
                len(pg.rects)+len(pg.curves)>20 and not pg.images
                and all(not c.pictures for g in page.tables for c in g.cells.values())):
            return 'rotated-panel'
        return
    if pg.rotation or page.width>=page.height or len(pg.chars)>3000:return
    traces=[r for r in pg.curves if r.get('stroke') and r['width']>.35*page.width and
            6<r['height']<.4*page.height and len(r.get('pts',()))>=6]
    dots=[i for i in pg.images if 3<=i['width']<=26 and 3<=i['height']<=26]
    if ((traces and len(pg.lines)>=20 and len(pg.images)<=4) or
            (len(traces)>=2 and len(pg.lines)>=12 and not pg.images) or
            (len(dots)>=18 and len(pg.lines)>=100 and len(pg.curves)>=8
             and any(r.get('stroke') and r['height']>=30 and r['width']>=60 for r in pg.curves))):
        return 'line-series'


def recover(pg,raster,page,tokens,dpi,render,encode):
    route=classify(page,pg)
    if not route or any(t.confidence is not None or t.inline_math or t.rotated or t.field_fill for t in tokens):return
    if pg.rotation and raster.get_rotation()!=pg.rotation:return
    try:
        _apply(pg,raster,page,tokens,dpi,render,encode,(route,[]),sheet=True)
    except (ValueError,RuntimeError,OverflowError,pdf.PdfiumError,cv2.error):
        page.warnings.append('图形区域未能安全分离，请核对图表。')
