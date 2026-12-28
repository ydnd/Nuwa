"""Look for large colored paths that the ordinary picture detector has missed."""
from dataclasses import replace
import cv2
import pypdfium2 as pdf
from .model import Box
from .tables import color_hex

def saturated(r):
    col=color_hex(r.get('non_stroking_color') if r.get('fill')else r.get('stroking_color'))
    if not col or len(col)!=6:return False
    rgb=bytes.fromhex(col)
    return max(rgb)-min(rgb)>=42

def graphic_shapes(page,pg,paths):
    """Require plotted marks in each grid, independently of PDF path type."""
    if not paths or page.labels:return
    if not page.tables and len(pg.curves)>150 and len(pg.chars)<140 and not pg.images:
        if len(paths)>40 and any(s['height']>page.height*.33 for s in paths):return 'cover-vector'
    if page.tables:
        kept=outside_grids(page,paths)
        if len(kept)==len(page.tables):return
        if kept:
            if any(c.pictures for g in kept for c in g.cells.values()):return
            if any(a.box.bottom>z.box.top for a,z in zip(kept,kept[1:])):return
            return 'mixed-chart-grid'
        if all(len(g.cells)>=20 and all(not c.text for c in g.cells.values())for g in page.tables
               ) and sum(2.5<=r['width']<=40 and r['height']>=7 and r.get('fill',False) for r in paths)>=8:
            return 'bar-labels'
        return 'axes-not-grids'
    if (len(pg.chars)>4400 or len(pg.images)>6 or
            any(i['height']>.15*page.height for i in pg.images)):return
    if any(p.kind!='header-rule' and p.box.h>.15*page.height for p in page.pictures):return
    if not pg.images and len(pg.chars)<1600 and len(paths)>=8:return 'native-figure'
    columns=[r for r in paths if r.get('fill') and r['height']>=14 and 6<=r['width']<90]
    for bar in columns[:100]:
        if len({round(v['x0']) for v in columns if abs(v['bottom']-bar['bottom'])<1.2 and
                abs(v['width']-bar['width'])<1})>=4:return 'common-base'
    if not pg.images and len(pg.lines)>=15 and len(paths)>=20 and sum(
            2<=r['width']<=8 and abs(r['height']-r['width'])<.8 for r in paths)>=20:
        return 'plotted-points'
    traces=[r for r in paths if r.get('stroke') and r['width']>.24*page.width
            and r['height']>8 and len(r.get('pts',()))>=6]
    if not pg.images and len(traces)>=2 and len(pg.lines)>=8:return 'series-curves'
    if not pg.images and 5<=len(paths)<=80:
        stacks=set()
        for r in paths:
            if not (r.get('fill') and 4<=r['width']<page.width*.32):continue
            stack=sorted((s for s in paths if s.get('fill') and
                         abs(s['x0']-r['x0'])<1 and abs(s['width']-r['width'])<1),key=lambda s:s['top'])
            if (len(stack)>=3 and len({color_hex(s.get('non_stroking_color'))for s in stack})>=2
                    and all(abs(a['bottom']-z['top'])<1 for a,z in zip(stack,stack[1:]))):
                stacks.add(round(r['x0']))
        if len(stacks)>=2:return 'stacked-fills'
    if not pg.images and len([c for c in paths if c.get('fill') and
            c['width']>12 and c['height']>10 and any(v[0]=='c' for v in c.get('path',()))])>=4:
        return 'curved-fills'

def outside_grids(page,paths):
    """A document may place a real populated data table above a chart."""
    keep=[]
    for grid in page.tables:
        b=grid.box
        marks=[s for s in paths if b.contains((s['x0']+s['x1'])/2,(s['top']+s['bottom'])/2,2)]
        if b.h>.52*page.height or any(c.nested or c.pictures for c in grid.cells.values()):
            keep.append(grid)
            continue
        if any(c.text for c in grid.cells.values()):
            traces=[s for s in marks if s.get('stroke') and s['width']>.7*b.w and s['height']>3]
            if len(traces)>=2 and len({color_hex(s['stroking_color']) for s in traces})>=2 and (
                    sum(bool(c.text) for c in grid.cells.values())<=len(grid.cells)*.5
                    and not any(c.text.replace('.','').isdecimal()for c in grid.cells.values())):continue
        else:
            if len(marks)>=3 and any(max(r['width'],r['height'])>12 for r in marks):continue
            if len(paths)>=5 and any(s.get('fill') and s['width']>=.75*b.w and s['height']>=2 for s in marks):continue
        keep.append(grid)
    return sorted(keep,key=lambda g:g.box.top)


def evidence(page,pg):
    if (page.fields or page.rotation or pg.rotation or any(pg.cropbox[:2])
            or page.mode not in ('text','mixed') or max(page.width,page.height)>1250
            or not 10<=len(pg.chars)<=5700 or len(page.tables)>5
            or any(s['type']in ('native-zones','image-ocr','vision-frames','editable-math','diagonal-watermark',
                                  'parallel-layout','pressure-repair')for s in page.regions)):return
    if any(g.continued or g.origin!='vector' or any(c.nested for c in g.cells.values()) for g in page.tables):return
    if not 3<=len(pg.curves)+len(pg.rects)<=12000:return
    paths=[r for r in pg.curves+pg.rects if r['width']>1.3 and r['height']>1.3 and saturated(r)]
    strong=graphic_shapes(page,pg,paths)
    if strong:return strong
    if len(pg.chars)<140:return
    if (not pg.images and not page.tables and not page.labels and len(pg.chars)<1600
            and not any(x.kind!='header-rule'for x in page.pictures)):
        traces=[r for r in pg.curves if r.get('stroke') and len(r.get('pts',()))>8 and
                r['width']>page.width*.32 and r['height']>page.height*.025]
        if len(traces)>=2 and any(saturated(r) for r in traces):return 'colored-traces'
        # The palest bar may be close to gray. Require an independently
        # verified baseline, widths and chroma on two other bars.
        wide=[v for v in pg.curves if v.get('fill') and 40<v['width']<page.width*.24
              and v['height']>20]
        if 3<=len(wide)<=10 and sum(saturated(r)for r in wide)>=2:
            wide.sort(key=lambda r:r['x0'])
            if (max(r['bottom']for r in wide)-min(r['bottom']for r in wide)<.75 and
                    max(r['width']for r in wide)-min(r['width']for r in wide)<1 and
                    all(a['x1']<=z['x0']+min(1.5,a['width']*.015)
                        for a,z in zip(wide,wide[1:]))):return 'wide-bars'
    if len(paths)<3:return
    bars=[t for t in paths if t.get('fill') and 2.5<=t['width']<=40 and t['height']>=7]
    if page.tables:
        def hits(g):
            return sum(g.box.contains((r['x0']+r['x1'])*.5,(r['top']+r['bottom'])*.5,2)for r in bars)
        def bar_grid(g):
            if g.box.h>=.31*page.height or len(g.cells)<20:return False
            count=sum(bool(c.text)for c in g.cells.values())
            if count>len(g.cells)*.22:return False
            if hits(g)>=6:return True
            return count==0 and g.cols>=20 and any(abs(s.box.left-g.box.left)<.1*page.width and
                   0<s.box.top-g.box.bottom<.04*page.height and hits(s)>=10 for s in page.tables)
        if len(bars)>=8 and all(bar_grid(g)for g in page.tables):
            return 'bar-labels'
        # A spurious page-height vertical table across both a top diagram
        # and a text column. Keep real matrices with multiple populated cells.
        if (len(pg.rects)>=45 and len(pg.curves)>=15 and len(pg.lines)>=24 and len(page.tables)>=3
                and len(pg.images)<=4 and not page.labels and len(paths)>6
                and any(g.box.h>.78*page.height and g.box.w<.22*page.width
                        and g.box.bottom>page.height*.98 and max(g.rows,g.cols)>=10 for g in page.tables)
                and sum(g.box.top<.23*page.height for g in page.tables)>=3):
            return 'diagram-in-column'
        return
    if page.labels:return
    if not pg.images and not any(i.kind!='header-rule'for i in page.pictures):
        if len(paths)>=15 and len(pg.curves)>90:return 'vector-map'
        if len(pg.chars)<1600 and (len(bars)>=3 or len(paths)>=8 or
                    sum(r['height']>10 and r['width']>10 and bool(r.get('fill'))for r in paths)>=3 or
                    len(pg.lines)>10 and any(len(r.get('pts',()))>=10 and r['width']>100 for r in paths)):
            return 'native-figure'
    if (len(pg.images)>=6 and len(bars)>=6 and len(pg.chars)<1400 and
              all(s.box.h<page.height*.17 for s in page.pictures)):
        return 'mixed-figure'

def ribbon(page,pg,raster,tokens,dpi,render,encode):
    """A page-number badge overlapping a colored footer strip is not a table."""
    if (page.labels or page.rotation or pg.rotation or page.footer or page.fields
            or any(pg.cropbox[:2]) or page.mode not in ('text','mixed')
            or any(r['type'] in ('reading-columns','image-ocr','editable-math','source-panel') for r in page.regions)):
        return
    W,H=page.width,page.height
    bands=[r for r in pg.rects if r.get('fill') and .9*H<r['top']<.98*H
           and .25*W<r['width']<.78*W and 9<r['height']<30 and saturated(r)]
    if len(bands)!=1:return
    bar=bands[0]
    tabs=[t for t in pg.rects if t.get('fill') and 12<t['width']<50 and 9<t['height']<32
          and 0<bar['top']-t['top']<14 and bar['top']<t['bottom']<bar['bottom']+2
          and (t['x0']<bar['x0']<t['x1'] or t['x0']<bar['x1']<t['x1'])
          and color_hex(t.get('non_stroking_color'))==color_hex(bar.get('non_stroking_color'))]
    if len(tabs)!=1:return
    top=tabs[0]['top']-2
    # The last body line can be level with the protruding badge while
    # remaining entirely outside it. Separate by paint, not the tab's top.
    cutoff=top
    if any(l.box.top<top<l.box.bottom for l in page.lines):
        safe=bar['top']-2
        if any(t.text.strip() and t.box.bottom>top and t.box.y<safe and
               t.box.left<tabs[0]['x1'] and t.box.right>tabs[0]['x0'] for t in tokens):return
        if any(g.box.top<top-1 and g.box.bottom>=top for g in page.tables):return
        cutoff=safe
    footer=[t for t in tokens if t.box.y>=cutoff and t.text.strip()]
    if not 5<=len(footer)<=170 or any(t.field_fill or t.inline_math or t.rotated or
            t.confidence is not None or not 5<=t.size<=15 for t in footer):return
    grids=[g for g in page.tables if g.box.bottom>=cutoff]
    if any(g.box.top<top-1 or len(g.cells)>12 or g.continued or g.origin!='vector'
           or any(c.nested or c.pictures for c in g.cells.values())for g in grids):return
    if any(l.box.top<cutoff<l.box.bottom for l in page.lines):return
    if any(p.box.bottom>cutoff and p.kind!='header-rule'for p in page.pictures):return
    from collections import Counter
    from .model import Picture
    from .plot_layers import plot_labels
    from .native_zones import _measure
    faces={(round(c['x0'],2),round(c['top'],2)):c for c in pg.chars if c['top']>cutoff-4}
    def live(t):
        c=faces.get((round(t.box.left,2),round(t.box.top,2)))
        if c is None:return replace(t)
        return replace(t,color=color_hex(c['non_stroking_color']) or t.color)
    band=[live(t)for t in tokens if t.box.y>=cutoff]
    if not any(t.color=='FFFFFF'and t.text.strip() for t in band):return
    groups=list(plot_labels(band,faces))
    if not 2<=len(groups)<=10:return
    def counts(ts):return Counter(x for t in ts for x in t.text if not x.isspace())
    bottom=[l for l in page.lines if l.box.y>=cutoff]
    before=[t for l in bottom for t in l.tokens]+[t for g in grids for c in g.cells.values()for t in c.tokens]
    if counts(before)!=counts(t for l in groups for t in l.tokens):return
    frame=Box(0,top,W,H)
    try:
        layer=render(raster,min(dpi,180),clip=frame,hide_text=True,strict_hide=True)
        if not layer.size:return
        picture=Picture(frame,encode(layer),'panel-background')
        for l in groups:
            for t in l.tokens:_measure(t)
    except (ValueError,RuntimeError,OverflowError,pdf.PdfiumError,cv2.error):return
    page.lines=[l for l in page.lines if l.box.y<cutoff]
    page.tables=[g for g in page.tables if g.box.bottom<cutoff]
    page.pictures=[p for p in page.pictures if p.box.bottom<=cutoff]+[picture]
    page.labels=groups
    page.regions.append(dict(type='footer-band',bbox=list(frame),labels=len(groups)))
    # A narrow text column beside a bitmap can expand over the footer
    # when a viewer substitutes fonts. Scope anchoring to this layout only.
    if (not page.tables and any(r.get('kind')=='captioned-inset'for r in page.regions)
            and 12<=len(page.lines)<=85 and all(not l.rtl and not l.equation and
                not any(t.inline_math or t.field_fill or t.rotated for t in l.tokens)for l in page.lines)):
        page.labels=page.lines+page.labels
        page.lines=[]
        page.regions.append(dict(type='inset-lines'))
        page.warnings.append('插图周围的正文已逐行定位，以免挤入页脚。')


def panel_signature(page,pg):
    """Require plotted geometry as well as evidence against a normal data grid."""
    if (not page.fields and not page.rotation and not pg.rotation and not any(pg.cropbox[:2])
            and page.width<page.height and not page.labels and not page.tables and max(page.width,page.height)<1200):
        if (page.mode=='mixed' and 30<len(pg.chars)<300 and len(pg.images)>=2 and
                any(c['size']>32 for c in pg.chars) and
                any(i['width']>.97*page.width and i['height']>.97*page.height for i in pg.images)
                and any(i['width']>.5*page.width and .3*page.height<i['height']<.8*page.height for i in pg.images)
                and all(p.kind=='image' for p in page.pictures)
                and not any(r['type']=='image-ocr'for r in page.regions)):
            return 'layered-cover'
        if (page.mode=='text' and not pg.images and 1800<len(pg.chars)<5600 and len(pg.rects)==1
                and not pg.curves and len(pg.lines)>=3
                and all(p.kind=='header-rule' for p in page.pictures)):
            shade=pg.rects[0]
            if (shade.get('fill') and shade['width']>.7*page.width and .28*page.height<shade['height']<.68*page.height
                    and shade['top']>.04*page.height and shade['bottom']<.84*page.height
                    and sum(c['top']>shade['bottom'] for c in pg.chars)>100
                    and any(abs(t['top']-shade['bottom'])<3 and abs(t['width']-shade['width'])<2 for t in pg.lines)
                    and any(0<t['top']-shade['top']<22 and abs(t['width']-shade['width'])<2 for t in pg.lines)):
                return 'shaded-columns'
    if (page.fields or page.rotation or pg.rotation or any(pg.cropbox[:2]) or pg.images
            or page.mode!='text' or not 10<=len(pg.chars)<=4200 or page.width>=page.height
            or len(pg.curves)+len(pg.rects)>4000 or len(page.tables)>5
            or any(g.continued or g.origin!='vector' or any(c.nested or c.pictures for c in g.cells.values())
                   for g in page.tables)):return
    paths=[t for t in pg.curves if t.get('stroke') and t['width']>.26*page.width and
           5<t['height']<.28*page.height and len(t.get('pts',()))>=8 and saturated(t)]
    colored=[r for r in pg.rects if r.get('fill') and r['height']>=5 and r['width']>4 and saturated(r)]
    if page.labels:
        if not any(r.get('type')=='source-panel' and r.get('route')=='partition'for r in page.regions):return
        if len(page.tables)!=1 or any(t.kind!='native-detail' for t in page.pictures):return
    if len(pg.chars)<140 and not page.tables and not page.labels and len(pg.curves)>180:
        if (sum(saturated(c)for c in pg.curves)>60 and
                any(r['width']>.93*page.width and r['height']>.93*page.height and r.get('fill') for r in pg.rects)):
            return 'illustrated-title'
    if not page.tables:
        if not page.labels and len(paths)>=2 and len(pg.lines)>=24 and len(pg.chars)>2100:
            return 'dense-lines'
        return
    if len(page.tables)==1:
        g=page.tables[0]
        if (len(g.cells)<=4 and g.box.h<25 and not any(c.text.strip() for c in g.cells.values())
                and len(paths)>=2 and len(pg.lines)>=15):
            return 'legend-lines'
        bars=[r for r in colored if 6<r['width']<.22*g.box.w and r['height']>=.2*g.box.h and
              g.box.contains((r['x0']+r['x1'])/2,r['bottom'],2)]
        if (len(bars)>=4 and max(r['bottom']for r in bars)-min(r['bottom']for r in bars)<1 and
            max(r['width']for r in bars)-min(r['width']for r in bars)<1.5 and
            len({round(t['x0'])for t in bars})==len(bars) and
            sum(bool(c.text.strip())for c in g.cells.values())<.3*len(g.cells)):
            return 'bars-in-grid'
    if page.labels:return
    if (len(pg.lines)>=12 and len(colored)>=8 and all(
            g.box.h<.33*page.height and g.box.w<.46*page.width and
            sum(len(c.text)for c in g.cells.values())<=210 and
            any(g.box.contains((r['x0']+r['x1'])/2,(r['top']+r['bottom'])/2,2) for r in colored)
            for g in page.tables) and (len(paths)>=2 or len(colored)>=16) and
            sum(r['height']>10 and r['width']>10 for r in colored)>=6):
        return 'paired-color-bars'
    if len(page.tables)>=2 and len(pg.lines)>30:
        for g in page.tables:
            if not (.3*page.width<g.box.w<.75*page.width and 90<g.box.h<.32*page.height and
                    sum(len(c.text)for c in g.cells.values())<=95):continue
            key=[r for r in pg.rects if r.get('fill') and abs(r['top']-g.box.bottom)<10
                 and 6<r['height']<24 and 15<r['width']<110]
            if (len(key)>=4 and len({color_hex(t.get('non_stroking_color'))for t in key})>=4
                    and max(t['width']for t in key)-min(t['width']for t in key)<1.2
                    and g.box.w<=sum(t['width'] for t in key)<1.6*g.box.w
                    and any(abs(t['height']-other.box.h)<3 and .55*other.box.w<t['width']<1.15*other.box.w
                            for t in pg.curves for other in page.tables if other is not g and other.box.h>50)):
                return 'matrix-key'


def visible_panel_text(page,raster,tokens,render):
    """Exclude only unique, spatially matched runs with zero visible paint."""
    import numpy as np
    from ctypes import c_int,byref
    dpi=144
    original=render(raster,dpi)
    empty=render(raster,dpi,hide_text=True,strict_hide=True)
    h,w=original.shape[:2]
    delta=np.any(original!=empty,axis=2)
    sequence=[t for t in tokens if t.text.strip()]
    if any(len(t.text)!=1 for t in sequence):return tokens
    body=''.join(t.text for t in sequence)
    text=raster.get_textpage()
    inactive=[]
    skipped=set()
    try:
        for obj in raster.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT],textpage=text):
            if obj.level:continue
            x,y,z,v=obj.get_bounds()
            rect=Box(x,page.height-v,z,page.height-y)
            if min(rect.h,rect.w)<2 or not (0<=x<z<=page.width and 0<=y<v<=page.height):continue
            if delta[int(rect.top*h/page.height):int(rect.bottom*h/page.height)+1,
                     int(x*w/page.width):int(z*w/page.width)+1].any():continue
            word=''.join(obj.extract().split())
            if not 4<=len(word)<=180:continue
            candidates=[]
            first=body.find(word)
            while first>=0:
                span=sequence[first:first+len(word)]
                if all(rect.contains(t.box.x,t.box.y,1.7) for t in span):
                    candidates.append(span)
                first=body.find(word,first+1)
            if len(candidates)!=1:continue
            span=candidates[0]
            state=c_int()
            if not pdf.raw.FPDFPageObj_GetIsActive(obj,byref(state)) or not state.value:continue
            if not pdf.raw.FPDFPageObj_SetIsActive(obj,False):continue
            inactive.append(obj)
            skipped.update(map(id,span))
        if not skipped or not np.array_equal(original,render(raster,dpi)):return tokens
    finally:
        for obj in inactive:pdf.raw.FPDFPageObj_SetIsActive(obj,True)
        text.close()
    return [t for t in tokens if id(t)not in skipped]


def recover(page,pg,raster,tokens,dpi,render,encode):
    from .series_panels import _apply
    panel=panel_signature(page,pg)
    route=panel or evidence(page,pg)
    if not route or any(t.confidence is not None or t.field_fill or t.inline_math or
                        t.text.startswith('(cid:') or ('\ufffd' in t.text and not panel) for t in tokens):return
    if panel=='matrix-key':
        try:probe=render(raster,72,hide_text=True,strict_hide=True)
        except (RuntimeError,ValueError,pdf.PdfiumError,cv2.error):return
        import numpy as np
        # Gradient-filled cells need an independent color-area check. A
        # flat legend next to an ordinary data table is insufficient.
        checked=False
        for grid in page.tables:
            b=grid.box
            if b.h<90 or b.w<.30*page.width:continue
            area=probe[max(0,round(b.top)):round(b.bottom),max(0,round(b.left)):round(b.right)]
            if area.size and np.mean(np.ptp(area,axis=2)>65)>.4 and len(np.unique(area[:,:,1]))>=100:
                checked=True
        if not checked:return
    trial=replace(page,labels=[],pictures=[],review=list(page.review),warnings=list(page.warnings),
                  regions=[s for s in page.regions if s['type']not in ('source-panel','reading-columns','section-fit')])
    kept=[]
    if route=='mixed-chart-grid':
        kept=outside_grids(page,[r for r in pg.curves+pg.rects if r['width']>1.3 and r['height']>1.3 and saturated(r)])
    try:
        plates=[]
        if panel in ('matrix-key','paired-color-bars','bars-in-grid','legend-lines','dense-lines'):
            boxes=[Box(t['x0'],t['top'],t['x1'],t['bottom']) for t in pg.curves+pg.rects
                   if t['width']>2 and t['height']>3 and saturated(t)]
            boxes.extend(g.box for g in page.tables)
            if boxes:
                combined=boxes[0]
                for box in boxes[1:]:combined=combined.union(box)
                if combined.w*combined.h<.59*page.width*page.height:
                    plates=[combined]
        if panel in ('illustrated-title','layered-cover','shaded-columns'):
            plates=[Box(0,0,page.width,page.height*.5),Box(0,page.height*.5,page.width,page.height)]
        if panel:
            original=tokens
            tokens=visible_panel_text(page,raster,tokens,render)
            if len(tokens)<len(original):
                trial.regions.append(dict(type='covered-art-text',glyphs=len(original)-len(tokens)))
        patch=[]
        if panel=='layered-cover':
            # Some covers interleave a raster title, individual painted
            # fragments and an invisible full title. Keep only the visible
            # band when glyphs occupy the same coordinates.
            upper=[t for t in tokens if t.box.top<.26*page.height and t.text.strip()]
            large=[t for t in upper if t.size>=22]
            if 4<=len(large)<180 and any(
                    a.box.overlap(z.box)>.38 for i,a in enumerate(large) for z in large[i+1:]):
                end=max(t.box.bottom for t in upper)+4
                if end>.29*page.height or any(t.text.strip() and t not in upper and t.box.top<end for t in tokens):return
                patch.append(Box(0,0,page.width,end))
                tokens=[t for t in tokens if t.box.top>=end]
                trial.regions.append(dict(type='layered-title',bbox=list(patch[0])))
                trial.warnings.append('封面标题由多层重叠字形组成，已按原图保留。')
        if panel and any('\ufffd' in t.text for t in tokens):
            bad=[t for t in tokens if '\ufffd' in t.text]
            if len(bad)>12 or any(t.text!='\ufffd' or max(t.box.w,t.box.h)>13 or
                                   min(t.box.w,t.box.h)<1 for t in bad):return
            patch.extend(t.box for t in bad)
            tokens=[replace(t,text='\u00a0') if t.text=='\ufffd' else t for t in tokens]
            trial.regions.append(dict(type='graphic-glyphs',boxes=[list(b) for b in patch]))
            trial.warnings.append('图表中有无法解码的字形，已按原图保留，请核对图例。')
        _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',plates),sheet=True,retained=kept,patches=patch)
        if not trial.labels and route in ('vector-map','cover-vector','axes-not-grids'):
            plates=[Box(0,0,page.width,page.height*.5),Box(0,page.height*.5,page.width,page.height)]
            _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',plates),sheet=True,retained=[])
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):return
    if not trial.labels or not trial.pictures:return
    trial.regions.append(dict(type='vector-review',route=route))
    for k in ('labels','tables','lines','pictures','regions','warnings','review'):
        setattr(page,k,getattr(trial,k))
