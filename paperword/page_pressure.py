"""Target collision-prone page geometry, keeping recoverable text in live runs."""
from dataclasses import replace
from statistics import median
from .model import Box,Line
import cv2
import pypdfium2 as pdf

def column_risk(page,pg):
    from .partition import predicted
    if (page.fields or page.rotation or pg.rotation or page.mode not in ('text','mixed')
            or page.width>=page.height or max(page.width,page.height)>1300
            or not 300<=len(pg.chars)<=8600):return
    features={r['type']for r in page.regions}
    if features&{'image-ocr','diagonal-watermark','editable-math','native-zones','vision-frames','vector-review'}:return
    grids=page.tables
    if any(t.continued or t.origin!='vector' or any(c.nested for c in t.cells.values()) for t in grids):return
    y,hits=predicted(page)
    if (len(grids)==1 and grids[0].box.w<page.width*.45 and grids[0].box.h>page.height*.72
            and grids[0].cols<=3 and grids[0].rows>=18 and len(pg.images)>=6
            and any(c.pictures for c in grids[0].cells.values())
            and sum(len(c.text)>28 for c in grids[0].cells.values())>=8):return 'sidebar'
    if page.labels:
        if ('section-fit'in features and 'reading-columns'in features and not grids and y>page.height*.96
                and hits>=16 and len(pg.lines)>=18):return 'multi-band'
        return
    if not grids:
        if ('section-fit'in features and 'reading-columns'in features and hits>=22
                and len(pg.lines)>=18 and y>page.height):return 'multi-band'
        if 'reading-columns'in features and hits>=19 and y>page.height*1.07 and len(pg.images)>=1:
            return 'narrow-columns'
        if hits>=20 and len(pg.curves)>700 and pg.images and len(pg.lines)>=50:return 'map-flow'
    if (len(grids)>=6 and len(pg.rects)>=25 and hits>=6
           and all(g.box.h<=24 and g.box.w<.57*page.width and
                   not any(c.text or c.pictures for c in g.cells.values()) for g in grids)):
        return 'horizontal-bars'
    if (len(grids)>=2 and hits>=10 and len(pg.images)>0 and y>page.height*.96
            and all(g.box.bottom<.38*page.height and g.box.w<page.width*.49 for g in grids)
            and sum(len(c.text)>1 for g in grids for c in g.cells.values())<=8
            and any(a.box.left<b.box.left and a.box.right<=b.box.left and a.box.bottom>b.box.top+8
                    for a in grids for b in grids)):
        return 'facing-art'
    if len(grids)==1:
        g=grids[0]
        if (len(pg.images)>=4 and hits>=15 and not any(c.text for c in g.cells.values())
                and g.box.right>page.width and g.box.h>.25*page.height):return 'image-layout'
        if (abs(pg.cropbox[1])>1 and len(pg.images)>=2 and len(pg.rects)>8 and
                (g.box.w>page.width or g.box.h>page.height*.69 or
                 (g.box.w<.13*page.width and not any(c.text for c in g.cells.values()) and y>.95*page.height))):
            return 'bleed-art'

def precision_prose(page):
    if page.labels or page.tables or page.fields or len(page.lines)<20:return
    if any(r['type'] in ('editable-math','reading-columns','native-zones')for r in page.regions):return
    long=[l for l in page.lines if l.box.w>.65*page.width]
    if not long or max(l.box.bottom for l in page.lines)<.82*page.height:return
    mono=any(t.font=='Utopia'for l in long for t in l.tokens)
    near=max(l.box.bottom for l in page.lines)>.963*page.height
    if not (mono or near and len(long)>20):return
    from .native_zones import _measure
    count=0
    for l in page.lines:
        if l.equation or l.rtl:continue
        for t in l.tokens:
            if (t.rotated or t.font not in ('Utopia','Times New Roman') or t.field_fill or
                    t.inline_math or t.confidence is not None or len(t.text)!=1):continue
            t.font='Times New Roman'
            _measure(t)
            count+=1
    if count:page.regions.append(dict(type='prose-metrics',count=count))
    if mono and count and not page.pictures and not any(l.equation or l.rtl for l in page.lines):
        page.labels=page.lines
        page.lines=[]
        page.regions.append(dict(type='pressure-repair',route='measured-lines'))

def recover(page,pg,raster,tokens,dpi,render,encode):
    from .series_panels import _apply
    reason=column_risk(page,pg)
    if not reason:
        precision_prose(page)
        return
    if any(t.field_fill or t.confidence is not None or t.inline_math for t in tokens):return
    trial=replace(page,labels=[],pictures=[],warnings=list(page.warnings),review=list(page.review),
          regions=[r for r in page.regions if r['type'] not in ('source-panel','section-fit','reading-columns')])
    try:
        plates=[]
        if reason in ('map-flow','bleed-art'):
            # Recover only the non-text layer in bounded regions. Live
            # glyphs are removed by PDFium and checked separately below.
            plates=[Box(0,0,page.width,page.height*.5),Box(0,page.height*.5,page.width,page.height)]
        _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',plates),sheet=True,retained=[])
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        return
    if not trial.labels or not trial.pictures:return
    trial.regions.append(dict(type='pressure-repair',route=reason))
    for name in ('labels','lines','pictures','tables','warnings','review','regions'):
        setattr(page,name,getattr(trial,name))

def scan_rails(page):
    """Use measured OCR baselines for dense poster scans with discontinuous blocks."""
    if page.labels or page.fields or page.mode!='scan' or len(page.tables)>1:return
    if not 25<=len(page.lines)<=85 or len(page.pictures)<6:return
    if max(l.box.bottom for l in page.lines)<page.height*.94:return
    if any(l.rtl or l.equation for l in page.lines):return
    if any(t.rotated or t.field_fill or t.inline_math for l in page.lines for t in l.tokens):return
    if page.tables:
        grid=page.tables[0]
        if not (grid.origin=='raster' and grid.rows<=4 and grid.cols>=8 and grid.box.w<page.width*.42
                and sum(bool(c.text)for c in grid.cells.values())<len(grid.cells)*.16
                and all(not c.nested and not c.pictures for c in grid.cells.values())):return
        from .geometry import as_lines
        page.lines.extend(as_lines([t for c in grid.cells.values()for t in c.tokens]))
        page.tables=[]
    page.labels=page.lines
    page.lines=[]
    page.regions.append(dict(type='pressure-repair',route='separate-scan'))
    page.warnings.append('扫描页分区定位，请核对行末、数字和图例。')
