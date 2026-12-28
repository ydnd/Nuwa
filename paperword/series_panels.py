"""Bounded graph panels with dense legends and mixed native tables."""
from dataclasses import replace
from copy import deepcopy
import numpy as np
import cv2
import pypdfium2 as pdf
from .model import Box,Picture
from .geometry import as_lines
from .native_zones import _islands,_measure,_covered_title,_box
from .plot_layers import plot_labels
from .tables import color_hex


def _rect(c,x,y):
    b=_box(c)
    return Box(b.left-x,b.top-y,b.right-x,b.bottom-y)


def classify(pg,page):
    """Return only independently supported plot geometries, retaining data grids."""
    if (not page.tables or len(page.tables)>8 or len(pg.curves)>2500 or len(pg.rects)>2500
            or any(g.origin!='vector' or any(c.nested or c.pictures for c in g.cells.values()) for g in page.tables)):
        return
    dx,dy=pg.cropbox[:2]
    panels=[_rect(c,dx,dy) for c in pg.rects if c.get('fill') and c['width']>=page.width*.75
            and .22*page.height<c['height']<.72*page.height and
            color_hex(c.get('non_stroking_color')) not in ('FFFFFF','000000')]
    curves=[_rect(c,dx,dy) for c in pg.curves if len(c.get('pts',()))>=12
            and c['width']>=60 and c['height']>=7]
    bars=[_rect(c,dx,dy) for c in pg.rects if c.get('fill') and 1<=c['width']<=65 and c['height']>=3]
    kept=[]
    plots=0
    for g in page.tables:
        b=g.box
        drawn=[p for p in curves if p.w>b.w*.58 and p.overlap(b)>.5]
        inside=[x for x in bars if x.overlap(b)>.90]
        occupied=[c for c in g.cells.values() if c.text]
        count=sum(sum(ch.isdecimal() for ch in cell.text) for cell in occupied)
        sparse=(len(occupied)<=.18*len(g.cells) and count<=2)
        repeated=(len(inside)>=18 and len({round(r.x) for r in inside})>=5)
        if (b.h>65 and (not occupied and (repeated or len(drawn)>=2)
                or sparse and (len(drawn)>=2 or repeated and drawn)
                or len(occupied)==1 and not count and len(drawn)>=2 and panels)):
            plots+=1
        else:kept.append(g)
    if plots and not kept and curves:
        if (dx or dy) and not (page.width>page.height and plots>=2 and not any(
                c.text for g in page.tables for c in g.cells.values())):return
        return 'series',panels
    if (not dx and not dy and len(panels)==1 and len(kept)==1 and not plots
            and kept[0].box.w<.46*page.width and kept[0].box.overlap(panels[0])>.97
            and any(c.text for c in kept[0].cells.values())
            and len([t for l in page.lines+page.labels for t in l.tokens if t.box.x>kept[0].box.right
                     and kept[0].box.top<t.box.y<kept[0].box.bottom])>=100):
        return 'inset',panels


def _resolve(t,text,layer,full,page):
    """Do not invent text for a CID. Check the glyph or verify actual blank ink."""
    x,y=t.box.x,t.box.y
    idx=text.get_index(x,page.height-y,.5,.5)
    if idx is not None and pdf.raw.FPDFText_GetUnicode(text,idx)==0x2022:
        return '•'
    if t.box.w<=.34*t.size:
        h,w=layer.shape[:2]
        a=max(0,int(t.box.left*w/page.width)+1);b=min(w,int(t.box.right*w/page.width))
        c=max(0,int(t.box.top*h/page.height));d=min(h,int(t.box.bottom*h/page.height))
        if a<b and c<d and np.array_equal(layer[c:d,a:b],full[c:d,a:b]):
            return '\u00a0'
    raise ValueError('unknown glyph')


def _apply(pg,raster,page,tokens,dpi,render,encode,signal,*,sheet=False,retained=None,legacy=(),patches=()):
    route,panels=signal
    dx,dy=pg.cropbox[:2]
    covered=_covered_title(raster,page,tokens,render,extent=.18 if route=='rotated-panel' else .09) if page.width>page.height else set()
    if legacy:
        from ctypes import create_string_buffer
        from .extract import font_name
        matched=set()
        expected={t.font for t in legacy}
        def keep(obj):
            buf=create_string_buffer(256)
            if not 0<pdf.raw.FPDFFont_GetBaseFontName(pdf.raw.FPDFTextObj_GetFont(obj),buf,len(buf))<=len(buf):
                raise ValueError('missing font evidence')
            name=font_name(buf.value.decode('latin1'))
            if name not in expected:return False
            matched.add(name)
            return True
        layer=render(raster,min(dpi,216),hide_text=True,strict_hide=True,keep_text=keep)
        if matched!=expected:return
    else:
        layer=render(raster,min(dpi,216),hide_text=True,strict_hide=True)
    shadows=0
    if sheet:
        from .slide_detail import shadow_boxes,shadow_mask
        if shadow_boxes(pg,page):
            shadows=shadow_mask(pg,page,tokens,layer,render(raster,min(dpi,216)))
        if route=='text-slide' and not shadows:return
    h,w=layer.shape[:2]
    if patches:
        original=render(raster,min(dpi,216))
        for b in patches:
            x0,x1=round(b.left*w/page.width),round(b.right*w/page.width)
            y0,y1=round(b.top*h/page.height),round(b.bottom*h/page.height)
            if not (0<=x0<x1<=w and 0<=y0<y1<=h):return
            layer[y0:y1,x0:x1]=original[y0:y1,x0:x1]
    tone=layer.copy() if route=='partition' and panels else layer
    plates=[]
    foreground=[]
    kept=(page.tables if route=='inset' else []) if retained is None else retained
    if route=='paired-handout':
        # Photos may be printed on top of a filled table, partly outside
        # its right edge. Preserve just these photos, never cover live text.
        for pic in page.pictures:
            box=pic.box
            if (pic.kind=='image' and box.w<page.width*.30 and box.h<page.height*.20
                    and any(.2<box.overlap(g.box)<.97 and box.right>g.box.right for g in kept)
                    and not any(t.text.strip() and box.contains(t.box.x,t.box.y) for t in tokens)):
                foreground.append(replace(pic,kind='foreground-illustration'))
    for grid in kept:
        b=grid.box
        layer[max(0,round((b.top-1)*h/page.height)):round((b.bottom+1)*h/page.height),
              max(0,round((b.left-1)*w/page.width)):round((b.right+1)*w/page.width)]=255
    for box in panels:
        if box.w*box.h>(.65 if route=='axis' else .61)*page.width*page.height:return
        y0,y1=max(0,round(box.top*h/page.height)-2),min(h,round(box.bottom*h/page.height)+2)
        if route=='partition' and len(panels)==2 and panels[0].bottom==panels[1].top:
            # Do not paint a cleared two-pixel margin over the preceding strip.
            if box is panels[0]:y1=round(box.bottom*h/page.height)
            else:y0=round(box.top*h/page.height)
        x0,x1=max(0,round(box.left*w/page.width)-2),min(w,round(box.right*w/page.width)+2)
        if y0>=y1 or x0>=x1:return
        clip=layer[y0:y1,x0:x1]
        plates.append(Picture(Box(x0*page.width/w,y0*page.height/h,x1*page.width/w,y1*page.height/h),
                              encode(np.ascontiguousarray(clip)),'panel-background'))
        clip[:]=255
    pictures=_islands(layer,page,encode,handout=route=='handout',plots=True,area_limit=.74 if sheet else .34)
    if sheet and not pictures and route in ('chart-sheet','partition','image-mosaic','rotated-panel'):
        from .slide_detail import separate
        pictures=separate(layer,page,encode)
    if route=='partition' and plates and not kept:
        # Island bounds may surround a cut-out plot. Paint the original text-free
        # pixels at intersections so stacking order cannot erase chart lines.
        from .extract import crop_image
        for p in pictures:
            if any(p.box.overlap(q.box)>.002 for q in plates):
                pixels=crop_image(tone,p.box,page)
                if not pixels.size:return
                p.data=encode(pixels)
    if route=='series' and not pictures:return
    if not pictures and not plates and (route!='partition' or np.any(layer<235)):return
    occupied={id(t) for g in kept for c in g.cells.values() for t in c.tokens}
    occupied.update(map(id,legacy))
    if page.footer:occupied.update(map(id,page.footer.tokens))
    face_map={(round(c['x0']-dx,2),round(c['top']-dy,2)):c for c in pg.chars}
    live=[];recovered=0
    text=raster.get_textpage()
    full=None
    try:
        for t in tokens:
            if id(t) in occupied or id(t) in covered:continue
            if t.text.startswith('(cid:') or '\ufffd' in t.text:
                if full is None:full=render(raster,min(dpi,216))
                t=replace(t,text=_resolve(t,text,layer,full,page))
                recovered+=1
            c=face_map.get((round(t.box.left,2),round(t.box.top,2)),{})
            face=c.get('fontname','').split('+')[-1]
            if route=='partition' and face.startswith(('AGaramond','NimbusRom','CMR','CMTI')):
                t=replace(t,font='Times New Roman',italic=t.italic or 'Ital' in face or face.startswith('CMTI'))
            if route=='partition' and face.startswith(('Helvetica','Myriad')):
                t=replace(t,font='Arial')
            if route=='cover-art' and face.startswith('Neuzeit'):
                t=replace(t,font='Arial',bold=t.bold or 'Heavy' in face or 'Bold' in face)
            if route in ('paired-plots','sloped-lines') and face.startswith(('SourceSans','fbb-')):
                t=replace(t,font='Arial' if face.startswith('SourceSans') else 'Times New Roman',
                          bold=t.bold or 'Bold' in face,italic=t.italic or 'Ital' in face)
            if sheet and ('Arial' in face or face.startswith('SegoeUI')):
                t=replace(t,font='Arial' if 'Arial' in face else 'Segoe UI',
                          bold=t.bold or 'Bold' in face or 'Semibold' in face)
            if face.startswith('UniversLT') and any(r.get('type')=='physical-columns' for r in page.regions):
                t=replace(t,font='Arial',bold=t.bold or 'Bold' in face,italic='Oblique' in face)
            if face.startswith(('OpenSans','Open Sans','Bliss','Sonus')):
                t=replace(t,font='Calibri',bold=t.bold or 'Bold' in face,italic='Ital' in face)
            if (color_hex(c.get('non_stroking_color'))=='FFFFFF' and (route in ('partition','cover-art','paired-plots') or t.box.y<page.height*(.18 if route=='rotated-panel' else .10)) and
                tone[min(h-1,max(0,int(t.box.y*h/page.height))),min(w-1,max(0,int(t.box.x*w/page.width)))].mean()<173):
                t=replace(t,color='FFFFFF')
            live.append(t)
        if sheet:
            from .native_zones import _space,_boundaries
            reference=_boundaries(text.get_text_bounded())
    finally:text.close()
    if any(t.text=='@' for t in live):
        from .baseline_tracks import reconcile
        reconcile(live,face_map,page.height)
    technical=any(r.get('type')=='vertical-figure' for r in page.regions)
    labels=list(plot_labels(live,face_map,split_vertical=technical))
    if sheet:
        for line in labels:
            if not line.axis_rotation:
                line.tokens=_space(line.tokens,reference)
    limit=440 if route=='partition' else 295
    if any(r.get('type')=='physical-columns' for r in page.regions):limit=800
    if technical:limit=790
    if (route=='partition' and len(pg.curves)>350 and len(live)<4200
            and not kept and len(pg.images)==0):limit=740
    if not 2<=len(labels)<=limit:return
    if route in ('report-chart','partition','paired-plots','cover-art'):
        # Vertical captions are joined in a single run, including their
        # internal spaces. Compare the actual non-space glyph inventories.
        from collections import Counter
        def inventory(sequence):
            return Counter(c for t in sequence for c in t.text if not c.isspace())
        if inventory(live)!=inventory(t for line in labels for t in line.tokens):return
    elif sum(len(t.text.strip()) for t in live)!=sum(len(t.text.strip()) for l in labels for t in l.tokens):return
    for line in labels:
        for t in line.tokens:_measure(t)
    page.pictures=plates+pictures+foreground
    page.tables=kept
    page.lines=[]
    page.labels=labels
    page.regions=[r for r in page.regions if r['type'] not in ('parallel-table-text','image','reading-columns')]
    page.regions.append(dict(type='source-panel',route=route,labels=len(labels),grids=len(kept),
                 recovered=recovered,covered=len(covered),shadows=shadows))
    if legacy:
        page.warnings.append('部分公式符号的编码失效，已按原稿图形保留，请核对。')
        page.review.append(dict(reason='formula-verify',text='公式符号按图形保留',bbox=list(legacy[0].box)))
    page.warnings.append('图线与背景按图形保留，文字可定位编辑。修改后请检查标签与数据的对应位置。')


def restore(pg,raster,page,tokens,dpi,render,encode,*,axis=False):
    if (page.mode not in ('text','mixed') or page.fields or page.rotation
        or not 100<=len(tokens)<=9000 or max(page.width,page.height)>1600):return
    if not page.tables:
        _supplement(pg,raster,page,dpi,render,encode)
        return
    if pg.rotation:
        x,y,r,b=pg.cropbox
        if (pg.rotation!=raster.get_rotation() or page.width<=page.height
            or abs(page.width-(r-x))>.1 or abs(page.height-(b-y))>.1
            or any(c.text for g in page.tables for c in g.cells.values())):return
    if (any(r['type'] in ('image-ocr','native-zones','native-details','editable-math') for r in page.regions)
        or page.labels and not any(r['type']=='parallel-table-text' for r in page.regions)
        or any(p.kind not in ('image','header-rule') for p in page.pictures)
        or any(t.confidence is not None or t.inline_math or t.rotated or t.field_fill for t in tokens)):return
    try:
        signal=classify(pg,page)
        if axis:
            backgrounds=[_rect(r,0,0) for r in pg.rects if r.get('fill')
                         and r['width']>.7*page.width and r['height']>.4*page.height
                         and color_hex(r.get('non_stroking_color')) not in ('000000','FFFFFF')]
            if len(backgrounds)==1 and page.tables[0].box.overlap(backgrounds[0])>.99:
                signal=('axis',backgrounds)
            elif not backgrounds:
                signal=('series',[])
        if signal:_apply(pg,raster,page,tokens,dpi,render,encode,signal)
    except (RuntimeError,ValueError,OverflowError,pdf.PdfiumError,cv2.error):
        page.warnings.append('图形与表格未能安全分离，保留常规排版。')


def _supplement(pg,raster,page,dpi,render,encode):
    if pg.rotation or pg.cropbox!=pg.mediabox or any(pg.cropbox[:2]):return
    if (page.footer and not page.labels and all(p.kind=='vector-background' for p in page.pictures)
            and sum(l.text.count('•')>=2 for l in page.lines)>=3):
        from .local_details import restore as recover
        trial=deepcopy(page)
        trial.pictures=[]
        trial.regions=[r for r in trial.regions if r['type']!='vector-background']
        recover(pg,raster,trial,pg.chars,dpi,render,encode)
        if any(r.get('worksheet') for r in trial.regions):
            page.lines,page.labels,page.pictures=trial.lines,trial.labels,trial.pictures
            page.regions,page.footer,page.warnings=trial.regions,trial.footer,trial.warnings
            page.regions.append(dict(type='source-panel',route='sheet'))
    elif any(r.get('vertical') and r['type']=='native-details' for r in page.regions):
        changed=0
        for line in page.lines:
            for t in line.tokens:
                if t.font in ('Open Sans','OpenSans') and t.text.isascii() and t.confidence is None:
                    t.font='Calibri'
                    _measure(t)
                    changed+=1
        if changed:page.regions.append(dict(type='source-panel',route='font-substitution',characters=changed))
