"""Match printed percentage labels to vector geometry on a single linear axis."""
from dataclasses import replace
import re
from .cluster_chart import safe,require,x,y
from .tables import color_hex
from .model import Box

def parse_chart(pg):
    if (pg.rotation or any(pg.cropbox[:2]) or len(pg.chars)>4800 or
            len(pg.rects)+len(pg.lines)+len(pg.curves)>3300):return
    boxes=set()
    for r in pg.rects:
        if not (r.get('stroke') and r['width']>=245 and r['height']>=140):continue
        box=Box(r['x0'],r['top'],r['x1'],r['bottom'])
        if box.w*box.h<=pg.width*pg.height*.55:boxes.add(box)
    if not 1<=len(boxes)<=8:return
    words=pg.extract_words()
    ready=[]
    for box in boxes:
        try:ready.append(parse_box(pg,words,box))
        except ValueError:continue
    if len(ready)==1:return ready[0]

def parse_box(pg,words,box):
    inside=lambda o:box.contains(x(o),y(o))
    require(not any(box.overlap(Box(i['x0'],i['top'],i['x1'],i['bottom'])) for i in pg.images))
    lines=[l for l in pg.lines if inside(l)]
    h=[l for l in lines if l['width']>box.w*.63 and l['height']<.3]
    v=[l for l in lines if l['height']>box.h*.44 and l['width']<.3]
    require(h and len(v)==1)
    vert=v[0];zero=vert['bottom'];top=vert['top']
    axes=[l for l in h if abs(y(l)-zero)<.6 and abs(l['x0']-vert['x0'])<.6]
    require(len(axes)==1)
    a,z=axes[0]['x0'],axes[0]['x1']
    require(box.left+12<a<z<=box.right and box.top+14<top<zero<box.bottom-6)
    ws=[w for w in words if inside(w)]
    require(all(w.get('upright',True) for w in ws))
    ticks=[w for w in ws if x(w)<a and top-6<y(w)<zero+6]
    require(len(ticks)>=3 and all(re.fullmatch(r'\d{1,3}%',t['text'])for t in ticks))
    maximum=max(int(t['text'][:-1])for t in ticks)
    require(1<=maximum<=100 and min(int(t['text'][:-1])for t in ticks)==0)
    unit=(zero-top)/maximum
    require(all(abs(y(t)-(zero-int(t['text'][:-1])*unit))<=3 for t in ticks))
    rects=[r for r in pg.rects if inside(r) and r.get('fill') and min(r['width'],r['height'])>=2]
    swatches=sorted([r for r in rects if r['bottom']<top and r['width']<50 and r['height']<18],key=x)
    require(2<=len(swatches)<=6 and max(y(s) for s in swatches)-min(y(s) for s in swatches)<3)
    colors=[color_hex(r.get('non_stroking_color'))for r in swatches]
    require(len(set(colors))==len(colors) and 'FFFFFF'not in colors)
    used=set(map(id,ticks))
    names=[]
    for j,m in enumerate(swatches):
        right=swatches[j+1]['x0']if j+1<len(swatches)else box.right
        group=sorted([w for w in ws if m['x1']<x(w)<right and abs(y(w)-y(m))<5],key=x)
        names.append(safe(' '.join(w['text']for w in group)))
        used.update(map(id,group))
    require(len(set(names))==len(names))
    categories=sorted([w for w in ws if y(w)>zero+3 and x(w)>a],key=x)
    cats=[safe(w['text'])for w in categories]
    require(3<=len(cats)<=16 and len(cats)==len(set(cats)))
    used.update(map(id,categories))
    pitch=(z-a)/len(cats)
    require(all(abs(x(w)-(a+(i+.5)*pitch))<min(5,pitch*.14)for i,w in enumerate(categories)))
    labels=[w for w in ws if id(w)not in used]
    require(len(labels)==len(cats)*len(names))
    require(all(re.fullmatch(r'\d{1,3}(?:\.\d)?%?',w['text']) for w in labels))
    bars=[r for r in rects if r not in swatches and r['width']<box.w*.8]
    require(len(bars)+len(swatches)==len(rects))
    paths={}
    for curve in pg.curves:
        if not inside(curve):continue
        require(curve['stroke'] and not curve.get('fill') and
                all(op[0]in ('m','l') for op in curve.get('path',[])))
        col=color_hex(curve.get('stroking_color'))
        pts=curve['pts']
        require(col in colors and col not in paths and len(pts)==len(cats))
        require(all(abs(pt[0]-x(w))<3 and top<=pt[1]<=zero for pt,w in zip(pts,categories)))
        paths[col]=pts
    for line in lines:
        require(line is vert or (line['height']<.3 and abs(line['x0']-a)<.8 and
             (line['width']<7 or abs(line['x1']-z)<.8)))
    line_ids=[j for j,col in enumerate(colors) if col in paths]
    bar_ids=[j for j in range(len(colors)) if j not in line_ids]
    require(len(bars)==len(cats)*len(bar_ids))
    # A combo uses a common scale. Stacked columns carry no implicit totals.
    if not bars:kind='lines'
    elif not paths:kind='stacked'
    else:
        require(len(bar_ids)==1 and bar_ids==[0])
        kind='combo'
    matrix=[];widths=[]
    for i,cat in enumerate(categories):
        group=sorted([b for b in bars if abs(x(b)-x(cat))<3],key=lambda b:-b['bottom'])
        require(len(group)==len(bar_ids))
        row=[None]*len(colors);base=zero
        def read_at(coord,expected,center):
            eligible=[l for l in labels if abs(x(l)-x(cat))<min(6,pitch*.17) and
                    (abs(y(l)-coord)<4 if center else -1.5<coord-l['bottom']<14)]
            require(len(eligible)==1)
            which=eligible[0]
            raw=which['text'].removesuffix('%')
            require(0<float(raw)<=maximum and abs(float(raw)-expected)<.16)
            labels.remove(which)
            return raw if '.'in raw else raw+'.0'
        for j,r in zip(bar_ids,group):
            require(color_hex(r['non_stroking_color'])==colors[j] and abs(base-r['bottom'])<.8)
            require(r['top']>=top-.2 and pitch*.17<r['width']<pitch*.9)
            widths.append(r['width']);base=r['top']
            row[j]=read_at(y(r)if kind=='stacked'else r['top'],r['height']/unit,kind=='stacked')
        for j in line_ids:
            yval=paths[colors[j]][i][1]
            row[j]=read_at(yval,(zero-yval)/unit,False)
        require(all(row));matrix.append(row)
    require(not labels and (not widths or max(widths)-min(widths)<.7))
    return dict(bbox=list(box),names=names,colors=colors,categories=cats,values=matrix,
                footnotes=[['']*len(names)for _ in cats],maximum=maximum,
                gap=round(100*(pitch/widths[0]-1))if widths else 75,
                kind=kind,line_ids=line_ids)

def restore(pg,raster,page,tokens,dpi,render,encode):
    """Commit a native replacement only after the original panel can be isolated."""
    from .cluster_chart import prepare
    from .series_panels import _apply
    import cv2
    import pypdfium2 as pdf
    if page.fields or any(t.inline_math or t.field_fill or t.confidence is not None for t in tokens):return
    try:
        chart=parse_chart(pg)
        if not chart:
            from .share_plot import extract as share_plot
            chart=share_plot(pg)
        if not chart:return
        frame=Box(*chart['bbox'])
        if any(g.box.overlap(frame)<.99 or g.continued or g.origin!='vector' for g in page.tables):return
        trial=replace(page,pictures=[],labels=[],warnings=list(page.warnings),review=list(page.review),
            regions=[r for r in page.regions if r['type'] not in ('source-panel','reading-columns','section-fit')])
        _apply(pg,raster,trial,tokens,dpi,render,encode,('partition',[frame]),sheet=True,retained=[])
        if not trial.labels:return
        prepare(pg,trial,encode,info=chart)
        if not any(r['type']=='editable-cluster' for r in trial.regions):return
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):return
    for k in ('tables','labels','lines','pictures','warnings','review','regions'):
        setattr(page,k,getattr(trial,k))
