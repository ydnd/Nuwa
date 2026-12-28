"""Protect a dense two-column sheet from serial placement of parallel objects."""
from dataclasses import replace
from bisect import bisect_right
import cv2
import pypdfium2 as pdf
from .model import Box,Cell,Grid,Picture

def parallel_bands(grids):
    """Return a bounded image-table region only for repeated pairs of fragment rows."""
    if not 12<=len(grids)<=100 or len(grids)%2:return
    seq=sorted(grids,key=lambda t:(round(t.box.top),t.box.left))
    if any(t.rows>2 or t.cols<3 or t.continued or t.origin!='vector'
           or any(c.nested for c in t.cells.values()) for t in seq):return
    if sum(bool(c.pictures) for t in seq for c in t.cells.values())<len(seq)*2:return
    a,b=seq[:2]
    if a.box.right>=b.box.left:return
    prev=0
    for x,y in zip(seq[::2],seq[1::2]):
        if (abs(x.box.top-y.box.top)>1 or abs(x.box.bottom-y.box.bottom)>1
                or x.box.top<prev-1 or prev and x.box.top>prev+2*x.box.h
                or len(x.xs)!=len(a.xs) or len(y.xs)!=len(b.xs)
                or max(abs(u-v) for u,v in zip(x.xs+y.xs,a.xs+b.xs))>1):return
        prev=x.box.bottom
    return a.box.union(seq[-1].box)

def rebuild_bands(pg,raster,page,tokens,dpi,render,encode):
    """Reconstruct side-by-side tables from alternating fills and raster cells."""
    if page.fields or page.rotation or pg.rotation or any(pg.cropbox[:2]) or page.labels:return
    if len(pg.images)<80 or any(t.field_fill or t.inline_math or t.confidence is not None
                              or t.rotated for t in tokens):return
    area=parallel_bands(page.tables)
    if not area or area.h>=page.height*.52 or area.bottom>=page.height-22:return
    seq=sorted(page.tables,key=lambda t:(round(t.box.top),t.box.left))
    left,right=seq[:2]
    if left.rows!=2 or right.rows!=2 or any(g.rows!=1 for g in seq[2:]):return
    ys=left.ys[:]
    for g in seq[2::2]:ys.extend(g.ys)
    if any(not 8<=z-a<=24 for a,z in zip(ys,ys[1:])):return
    xs=left.xs+right.xs
    gap=left.cols
    if xs[gap+1]-xs[gap]<4:return
    # A final unshaded row has no rectangle. Require per-column image
    # evidence on both halves before extending the common grid.
    tail=[r for r in pg.images if area.bottom-.3<=r['top']<area.bottom+8
          and area.left<=r['x0']<area.right and 3<r['height']<16]
    if tail:
        columns={bisect_right(xs,r['x0'])-1 for r in tail}
        if len(columns)<.7*(len(xs)-2) or not min(columns)<gap<max(columns):return
        ys.append(max(r['bottom']for r in tail)+1.6)
        area=area._replace(bottom=ys[-1])
    if (area.bottom>page.height-20 or any(area.bottom<r['top']<page.height*.95
                                          for r in pg.images)):return
    if any(t.text.strip() and area.top<t.box.y<area.bottom and
           (t.box.x<area.left or t.box.x>area.right or xs[gap]<t.box.x<xs[gap+1]) for t in tokens):return
    cells={}
    g=Grid(xs,ys,cells)
    for i in range(g.rows):
        for j in range(g.cols):
            if not i and j not in (0,gap,gap+1):continue
            span=gap if not i and j==0 else right.cols if not i and j==gap+1 else 1
            cells[i,j]=Cell(i,j,across=span,borders={})
    outside=[]
    for t in tokens:
        if page.footer and any(t is u for u in page.footer.tokens):continue
        if not area.contains(t.box.x,t.box.y):
            outside.append(t)
            continue
        i=bisect_right(ys,t.box.y)-1
        j=bisect_right(xs,t.box.x)-1
        if not i and j!=gap:j=0 if j<gap else gap+1
        if (i,j) not in cells:return
        cells[i,j].tokens.append(t)
    from .plot_layers import plot_labels
    import numpy as np
    try:
        scaled=min(dpi,216)
        layer=render(raster,scaled,hide_text=True,strict_hide=True)
        h,w=layer.shape[:2]
        def clip(b):
            return layer[max(0,round(h*b.top/page.height)):round(h*b.bottom/page.height),
                         max(0,round(w*b.left/page.width)):round(w*b.right/page.width)]
        raster_cells=0
        for (i,j),c in cells.items():
            if j==gap:continue
            box=g.bounds(c)
            crop=clip(box)
            if crop.size==0:return
            rgb=np.median(crop.reshape(-1,3),axis=0).astype('uint8')
            c.fill=bytes(rgb[::-1]).hex().upper()
            if c.text:
                if rgb.mean()<184 or i<2 and max(rgb)-min(rgb)>100:
                    c.tokens=[replace(t,color='FFFFFF')for t in c.tokens]
                continue
            # Keep the actual cell if only a bitmap exists. Never infer
            # numbers from the row above or from its background colour.
            if np.any(np.max(np.abs(crop.astype('int16')-rgb),axis=2)>72):
                c.pictures=[Picture(box,encode(np.ascontiguousarray(crop)),'cell-image')]
                raster_cells+=1
        upper=Box(0,0,page.width,area.top)
        labels=list(plot_labels(outside,{}))
        if not labels:return
        # A hidden OCR layer can coincide with per-line images. Keep the
        # header art and only rebuild the underlying list when populated.
        if len(outside)>300:
            broad=[r for r in pg.images if r['width']>.7*page.width and r['height']>35 and r['top']<.12*page.height]
            if len(broad)!=1:return
            first=min((l.box.top for l in labels if l.box.top>page.height*.11),default=area.top)
            upper=upper._replace(bottom=min(broad[0]['bottom'],first-.5))
            for l in labels:
                if l.box.y<upper.bottom:
                    l.tokens=[replace(t,color='FFFFFF') for t in l.tokens]
        pics=[Picture(upper,encode(np.ascontiguousarray(clip(upper))),'panel-background')]
        if not any(l.box.y>area.bottom for l in labels) and not page.footer:
            below=Box(0,area.bottom,page.width,page.height)
            pics.append(Picture(below,encode(np.ascontiguousarray(clip(below))),'panel-background'))
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):return
    page.pictures=pics
    page.tables=[g]
    page.lines=[]
    page.labels=labels
    page.regions.append(dict(type='parallel-layout',reason='paired-bands',raster_cells=raster_cells))
    page.warnings.append('已按左右两组恢复表格。没有可靠文字层的单元格保留原图，请核对数字和列标题。')


def graph_evidence(page,pg):
    """Look for adjacent bars above a common zero, or traces over an axis.

    Require independent evidence for every grid we would dissolve.
    """
    if len(pg.curves)+len(pg.rects)>3500 or len(pg.lines)>450:return
    if page.tables:
        if not 2<=len(page.tables)<=8:return
        for g in page.tables:
            labels=[c.text for c in g.cells.values() if c.text]
            if (g.continued or g.origin!='vector' or g.box.w>.45*page.width
                    or any(c.nested or c.pictures or len(c.text)>15 for c in g.cells.values())
                    or len(labels)>len(g.cells)*.55 and not all(len(s)==1 and s.isdecimal() for s in labels)):return
            bars=[r for r in pg.rects if r.get('fill') and 4<r['width']<46 and r['height']>=8
                  and abs(r['bottom']-g.box.bottom)<1.4 and g.box.left-2<r['x0']<g.box.right
                  and r['x1']<=g.box.right+2]
            if len(bars)<3 or max(r['height']for r in bars)-min(r['height']for r in bars)<5:return
            if max(r['width']for r in bars)-min(r['width']for r in bars)>2:return
            if sum(r['width'] for r in bars)<.65*g.box.w:return
            bars.sort(key=lambda r:r['x0'])
            if any(x['x1']>z['x0']+.7 for x,z in zip(bars,bars[1:])):return
        return 'clustered-bars',[],[]
    if not (10<=len(pg.images)<=80 and len(page.lines)>25 and not page.labels):return
    for axis in pg.lines:
        if not (.26*page.width<axis['width']<.53*page.width and axis['height']<.4):continue
        axis_x=axis['x0']
        top=axis['top']
        traces=[c for c in pg.curves if c.get('stroke') and c['height']>7 and len(c['pts'])>=28
                and abs(c['x0']-axis_x)<6 and abs(c['x1']-axis['x1'])<8
                and 0<=top-c['bottom']<=page.height*.22]
        bars=[c for c in pg.curves if c.get('fill') and abs(c['bottom']-top)<1
              and c['x0']>=axis_x and c['x1']<=axis['x1'] and c['height']>12
              and 4<c['width']<axis['width']*.25]
        if (len(traces)>=2 or len(bars)>=3 and max(c['width']for c in bars)-min(c['width']for c in bars)<2):
            return 'inset-series',[],[]


def profile(page,pg):
    from .partition import predicted
    if (page.fields or page.rotation or pg.rotation or any(pg.cropbox[:2])
            or page.mode not in ('text','mixed') or max(page.width,page.height)>1300
            or page.width>=page.height or len(page.lines)>190 or len(pg.chars)>9000):return
    types={r['type'] for r in page.regions}
    if types & {'native-zones','source-panel','editable-math','vision-frames','row-tracks',
                'section-fit','flow-fallback'}:return
    if (not page.labels and 'image-ocr' not in types and 'diagonal-watermark' not in types
            and len(pg.chars)>350 and not any(not ch.get('upright',True) and
                 (not ch.get('matrix') or not axis_aligned(ch['matrix'])) for ch in pg.chars)):
        plan=graph_evidence(page,pg)
        if plan:return plan
    if len(pg.chars)<1200 or len(page.lines)<20 or len(page.tables)>5:return
    if page.labels and 'native-details' not in types:return
    bottom,conflicts=predicted(page)
    grids=page.tables
    if any(g.continued or any(c.nested for c in g.cells.values()) for g in grids):return
    if 'image-ocr' in types:
        if (bottom>page.height*1.06 and conflicts>=25 and len(grids)==1 and
                grids[0].origin=='raster' and grids[0].box.w<.48*page.width
                and grids[0].box.h<.42*page.height and len(pg.images)<6):
            return 'side-scan',grids,[]
        return
    if any(g.origin!='vector' or any(c.pictures for c in g.cells.values())for g in grids):return
    if 'diagonal-watermark' in types and bottom>page.height*.98 and conflicts>=10:
        return 'watermarked',grids,[]
    if not grids:
        if ('native-details' in types and len(page.labels)>=6 and len(page.lines)>42
                and any(l.axis_rotation for l in page.labels) and bottom>page.height*.93):
            return 'side-plot',[],[]
        if (len(pg.curves)>850 and bottom>.89*page.height and
              (len(pg.images)>12 or 'reading-columns' in types)):
            return 'dense-paths',[],[]
        if (bottom>page.height and conflicts>=12 and 'vector-background' in types or
                len(pg.images)>=8 and conflicts>=9 and bottom>.92*page.height and len(pg.chars)>2700):
            return 'column-art',[],[]
    if len(grids)==2 and conflicts>=20 and bottom>page.height and len(pg.curves)>40:
        left,right=sorted(grids,key=lambda g:g.box.left)
        if (left.box.right<right.box.left and left.box.bottom>right.box.top
                and right.box.w<page.width*.5 and right.rows<=3
                and sum(bool(c.text) for c in right.cells.values())<=4
                and any(c['width']>=right.box.w*.78 and len(c.get('pts',()))>=30
                        and c['height']>20 and right.box.contains((c['x0']+c['x1'])/2,
                        (c['top']+c['bottom'])/2,3)for c in pg.curves)):
            return 'grid-and-plot',[left],[]

def axis_aligned(matrix):
    # PDF generators may leave a minute residual rotation in horizontal labels.
    a,b,c,d=matrix[:4]
    return (a>0 and d>0 and abs(b)+abs(c)<.002*min(a,d)
            or b*c<0 and abs(a)+abs(d)<.005)


def recover(page,pg,raster,tokens,dpi,render,encode):
    from .series_panels import _apply
    plan=profile(page,pg)
    if not plan or any(t.field_fill or t.inline_math for t in tokens):return
    kind,kept,panels=plan
    if any(a.box.bottom>z.box.top+1 for a,z in zip(kept,kept[1:])):return
    if any(t.confidence is not None for t in tokens) and kind!='side-scan':return
    if kind=='side-scan':
        # Only the table's reliable OCR is retained. Sparse pseudo-grids on
        # maps must not erase the map, and body text stays editable.
        cells=[t for g in kept for c in g.cells.values()for t in c.tokens]
        if len(cells)<5:
            if any(t.confidence is not None and not any(Box(*r['bbox']).contains(t.box.x,t.box.y)
                    for r in page.regions if r['type']=='image-ocr') for t in tokens):return
            kept=[]
            tokens=[t for t in tokens if t.confidence is None]
        else:
            used=set(map(id,cells))
            if any(t.confidence is not None and id(t) not in used for t in tokens):return
    bad={t.font for t in tokens if t.text.startswith('(cid:') or '\ufffd' in t.text}
    legacy=[t for t in tokens if t.font in bad]
    if len(legacy)>min(100,.06*len(tokens)) or any(g.box.contains(t.box.x,t.box.y) for t in legacy for g in kept):return
    oblique=kind=='watermarked'
    def draw(*args,**kw):
        if not oblique or not kw.get('hide_text'):return render(*args,**kw)
        keep=kw.get('keep_text')
        seen=[]
        def mark(obj):
            m=obj.get_matrix()
            if .45<abs(m.b)/max(.00001,abs(m.a))<2.2:
                seen.append(1)
                return True
            return bool(keep and keep(obj))
        kw['keep_text']=mark
        result=render(*args,**kw)
        if not seen:raise ValueError('watermark not verified')
        return result
    trial=replace(page,pictures=[],labels=[],warnings=list(page.warnings),review=list(page.review),
                  regions=list(page.regions))
    try:
        _apply(pg,raster,trial,tokens,dpi,draw,encode,('partition',panels),sheet=True,retained=kept,legacy=legacy)
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        return
    if not trial.labels or not trial.pictures:return
    if kind=='side-scan' and not kept:
        trial.warnings.append('图内文字识别不足，已保留原图，请复核。')
    trial.regions.append(dict(type='parallel-layout',reason=kind))
    for key in ('tables','lines','labels','pictures','warnings','regions','review'):
        setattr(page,key,getattr(trial,key))
