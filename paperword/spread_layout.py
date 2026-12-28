"""High fidelity routing for two-up spreads and repeated unruled numeric columns."""
from collections import Counter
from dataclasses import replace
import cv2
import pypdfium2 as pdf
from .model import Box,Picture
from .tables import color_hex
from .vector_gaps import saturated


def enabled():
    return True


def region(page,pg,tokens):
    if (not enabled() or page.rotation or pg.rotation or page.fields or page.footer or
        page.mode not in ('text','mixed') or not 100<=len(tokens)<=12000 or
        max(page.width,page.height)>1400 or any(pg.cropbox[:2]) or
        any(t.field_fill or t.inline_math or t.confidence is not None or t.text.startswith('(cid:')
            or '\ufffd' in t.text for t in tokens) or
        any(r['type'] in ('editable-math','image-ocr','source-panel','footer-band','plot-review')
            for r in page.regions)):return
    W,H=page.width,page.height
    if W>900 and 1.32<W/H<1.57 and not pg.images:
        left=sum(t.box.right<W*.48 and bool(t.text.strip())for t in tokens)
        right=sum(t.box.left>W*.52 and bool(t.text.strip())for t in tokens)
        if left+right!=sum(bool(t.text.strip())for t in tokens):return
        if 0<min(left,right)<100:
            sparse=[t for t in tokens if t.text.strip() and (t.box.x<W*.5)==(left<right)]
            if any(.11*H<t.box.y<.89*H for t in sparse):return
        if not any(t.box.top<.18*H for t in tokens):return
        if any(g.box.left<W/2<g.box.right or g.origin!='vector' or g.continued or
               any(c.nested or c.pictures for c in g.cells.values())for g in page.tables):return
        return 'reading-spread'
    if W>=H:return
    if (page.number==1 and len(pg.images)>=2 and len(tokens)<600 and
            sum(x['width']>=W*.88 and x['height']>=H*.30 for x in pg.images)>=2 and
            any(r['height']>.35*H and r['width']>.25*W and r.get('fill') and saturated(r) for r in pg.rects) and
            any(t.size>=26 for t in tokens) and any(g.box.left<0 or g.box.right>W for g in page.tables)):
        return 'bleed-title'
    if pg.images or pg.curves or page.tables or page.labels or pg.lines or not 500<len(tokens)<4500:return
    rules=[t for t in pg.rects if t['height']<1.2 and 3<t['width']<.3*W]
    if len(rules)<7:return
    rows=Counter()
    axes={}
    for t in tokens:
        if t.text.isdecimal():
            y=round(t.box.y/3)
            rows[y]+=1
            axes.setdefault(round(t.box.left/3),set()).add(y)
    if sum(z>=4 for z in rows.values())>=9 and sum(len(z)>=5 for z in axes.values())>=4:
        return 'aligned-statistics'


def restore(page,pg,raster,tokens,dpi,render,encode):
    route=region(page,pg,tokens)
    if not route:return
    from .series_panels import _apply
    trial=replace(page,lines=[],pictures=[],labels=[],tables=[],warnings=list(page.warnings),
            review=list(page.review),regions=[r for r in page.regions if r['type']not in
            ('reading-columns','native-details','open-rules','section-fit','image')])
    trial.regions.append(dict(type='physical-columns',route=route,original_grids=len(page.tables)))
    W,H=page.width,page.height
    art=route!='aligned-statistics'
    plates=[Box(0,0,W,H/2),Box(0,H/2,W,H)]if art else []
    try:
        patches=[]
        if route=='bleed-title':
            from .vector_gaps import visible_panel_text
            tokens=visible_panel_text(page,raster,tokens,render)
            prominent=[t for t in tokens if t.size>30 and t.text.strip()]
            if len(prominent)>10 and max(t.size for t in prominent)>48:
                band=Box(max(0,min(t.box.left for t in prominent)-10),max(0,min(t.box.top for t in prominent)-6),
                         min(W,max(t.box.right for t in prominent)+10),min(H,max(t.box.bottom for t in prominent)+1))
                if band.w*band.h<.38*W*H:
                    patches.append(band)
                    tokens=[t for t in tokens if not band.contains(t.box.x,t.box.y)]
                    trial.warnings.append('带阴影的大号封面标题按原稿图像保留。')
                    trial.regions.append(dict(type='layered-title',bbox=list(band)))
        _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',plates),sheet=True,retained=[],patches=patches)
    except (ValueError,RuntimeError,OverflowError,pdf.PdfiumError,cv2.error):
        return
    if not trial.labels:return
    def count(seq):return Counter(c for t in seq for c in t.text if not c.isspace())
    if count(t for l in trial.labels for t in l.tokens)!=count(tokens):return
    if route=='reading-spread':
        if any(l.box.left<W*.49 and l.box.right>W*.51 for l in trial.labels):return
        trial.labels.sort(key=lambda l:(l.box.x>W/2,l.box.top,l.box.left))
    # The generic Latin estimate underestimates wide uppercase display
    # glyphs. Share true advances with the existing Word width fitter.
    from .native_zones import _em
    for line in trial.labels:
        for t in line.tokens:
            if t.font not in ('Arial','Verdana'):continue
            face=('arialbd.ttf' if t.bold else 'arial.ttf')if t.font=='Arial' else (
                'verdanab.ttf' if t.bold else 'verdana.ttf')
            unit=_em(face,t.text)
            if unit:t.measured_advance=unit*round(t.size*2)*.5
            elif t.size>18 and t.text.isupper():t.measured_advance=.72*t.size*len(t.text)
    if page.tables:
        trial.warnings.append('复杂版面已按原位置保留文字和表格线，单元格不能整列编辑。')
    for key in ('tables','labels','lines','pictures','regions','warnings','review'):setattr(page,key,getattr(trial,key))
    return route


def outlined_back(page,pg,original,bounds,encode):
    if (not enabled() or pg.chars or pg.images or len(pg.curves)<40 or page.rotation
            or not any(t.get('fill') and t['width']>.96*page.width and t['height']>.96*page.height
                        and saturated(t)for t in pg.rects)):return
    if page.tables or len(page.lines)>4:return
    page.mode='image-only'
    page.pictures=[Picture(bounds,encode(original),'outlined-art')]
    page.lines=[]
    page.warnings.append('矢量轮廓封底按原图保留，文字不可直接编辑。')
    page.regions.append(dict(type='outlined-art',bbox=list(bounds)))
