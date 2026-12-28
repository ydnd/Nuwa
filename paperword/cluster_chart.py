"""In-place OOXML charts for complete, directly labelled groups of vertical bars."""
from collections import defaultdict
from decimal import Decimal
from statistics import median
from math import isfinite
import re
from .model import Box
from .tables import color_hex

SUP=str.maketrans('0123456789,','⁰¹²³⁴⁵⁶⁷⁸⁹˒')
def x(w):return .5*(w['x0']+w['x1'])
def y(w):return .5*(w['top']+w['bottom'])
def require(ok):
    if not ok:raise ValueError('ambiguous chart')

def safe(s):
    require(0<len(s)<=60 and s[0].isalnum() and all(c.isalnum() or c in ' /–-.,()%+' for c in s))
    return s

def extract(pg):
    if pg.rotation or any(pg.cropbox[:2]) or not 10<=len(pg.rects)<=850:return
    rects=[r for r in pg.rects if r.get('fill') and 4<=r['width']<=48 and r['height']>3]
    words=pg.extract_words()
    if len(words)>3000:return
    found=[]
    for axis in pg.lines:
        if axis['width']<200 or axis['height']>.25:continue
        try:
            chart=region(pg,axis,rects,words)
            found.append(chart)
        except ValueError:continue
    if len(found)==1:return found[0]

def region(pg,axis,rects,words):
    zero=axis['top'];a,z=axis['x0'],axis['x1']
    vertical=[r for r in pg.lines if abs(r['x0']-a)<1 and r['width']<.3 and
              abs(r['bottom']-zero)<1 and r['height']>85]
    require(len(vertical)==1)
    top=vertical[0]['top']
    frames=[r for r in pg.rects if r['x0']<=a-10 and r['x1']>=z-1 and
            9<top-r['top']<54 and 10<r['bottom']-zero<40]
    require(bool(frames))
    fr=min(frames,key=lambda r:r['height']*r['width'])
    box=Box(fr['x0'],fr['top'],fr['x1'],fr['bottom'])
    require(265<box.w<620 and 145<box.h<460)
    require(not any(box.contains(x(r),y(r))for r in pg.images))
    require(not any(box.contains(x(r),y(r)) and (r['height']>3 or r['width']>3) for r in pg.curves))
    require(not any(a+1<x(r)<z-1 and top<y(r)<zero-1 and not
                    (abs(r['x0']-a)<.5 and r['width']<7 and r['height']<.4) for r in pg.lines))
    bars=sorted([r for r in rects if a<=x(r)<=z and abs(r['bottom']-zero)<.85],key=x)
    require(6<=len(bars)<=80)
    width=median(t['width']for t in bars)
    require(all(abs(t['width']-width)<.7 for t in bars))
    require(not any(t not in bars and a<=x(t)<=z and top<y(t)<zero for t in rects))
    groups=[[]]
    for r in bars:
        if groups[-1]:
            gap=r['x0']-groups[-1][-1]['x1']
            require(-.7<=gap<=.7 or gap>.42*width)
            if gap>.42*width:groups.append([])
        groups[-1].append(r)
    n=len(groups);k=len(groups[0])
    require(3<=n<=16 and 2<=k<=6 and all(len(g)==k for g in groups))
    palette=lambda seq:[color_hex(s.get('non_stroking_color'))for s in seq]
    colors=palette(groups[0])
    require(len(set(colors))==k and all(re.fullmatch('[A-F0-9]{6}',s or '')for s in colors))
    require(all(palette(g)==colors for g in groups))
    swatches=sorted([r for r in rects if box.contains(x(r),y(r)) and r['bottom']<=top and
                     color_hex(r.get('non_stroking_color'))in colors],key=x)
    require(palette(swatches)==colors)
    vals=[w for w in words if box.contains(x(w),y(w))]
    legends=[]
    for j,s in enumerate(swatches):
        right=swatches[j+1]['x0'] if j+1<k else box.right
        nearby=sorted([w for w in vals if s['x1']<=x(w)<right and abs(y(w)-y(s))<5],key=x)
        legends.append(safe(' '.join(t['text'] for t in nearby)))
    require(len(set(legends))==k)
    ticks=[w for w in vals if x(w)<a and w['text'].isdigit()and abs(y(w)-top)<4]
    require(len(ticks)==1 and any(x(w)<a and w['text']=='0'and abs(y(w)-zero)<4 for w in vals))
    maximum=int(ticks[0]['text'])
    require(1<=maximum<=100 and any(w['text'].lower()in ('percent','tnecrep','%')for w in vals))
    pitch=(z-a)/n
    require(0<=pitch/width-k<5)
    items=[t for t in pg.chars if box.contains(x(t),y(t)) and t['text'].strip()]
    categories=[];matrix=[];marks=[]
    for i,g in enumerate(groups):
        center=a+pitch*(i+.5)
        require(abs(center-(g[0]['x0']+g[-1]['x1'])/2)<.11*width)
        row=sorted([t for t in items if t['top']>=zero+1 and abs(x(t)-center)<.48*pitch],key=x)
        require(bool(row))
        base=max(t['size'] for t in row)
        categories.append(safe(''.join(t['text'].translate(SUP) if t['size']<.8*base else t['text'] for t in row)))
        numbers=[];foot=[]
        for r in g:
            labels=[w for w in vals if abs(x(w)-x(r))<width*.41 and
                    abs(w['bottom']-r['top'])<2.5 and re.fullmatch(r'[0-9,]+\.\d',w['text'])]
            require(len(labels)==1)
            word=labels[0]
            cells=sorted([t for t in items if word['x0']<=x(t)<=word['x1']
                          and word['top']<=y(t)<=word['bottom']],key=x)
            require(''.join(t['text']for t in cells)==word['text'])
            require(bool(cells))
            em=max(t['size'] for t in cells)
            data=''.join(t['text'] for t in cells if t['size']>=em*.84)
            notes=''.join(t['text'] for t in cells if t['size']<em*.84)
            require(re.fullmatch(r'\d{1,3}\.\d',data) and re.fullmatch(r'(?:\d(?:,\d)*)?',notes))
            require(all(t['size']>=.84*em for t in cells[len(notes):]))
            expected=maximum*r['height']/(zero-top)
            require(0<float(data)<=maximum and abs(float(data)-expected)<.16)
            numbers.append(data);foot.append(notes.translate(SUP))
        matrix.append(numbers);marks.append(foot)
    require(len(set(categories))==n)
    return dict(bbox=list(box),names=legends,colors=colors,categories=categories,values=matrix,
                footnotes=marks,maximum=maximum,gap=round(100*(pitch/width-k)))

def prepare(pg,page,encode,*,info=None):
    """Remove chart artwork only after the full region and value inventory validate."""
    import cv2
    import numpy as np
    from dataclasses import replace
    if page.fields or page.rotation or page.tables or not page.labels:return
    if info is None:info=extract(pg)
    if not info:return
    box=Box(*info['bbox'])
    remaining=[]
    for l in page.labels:
        inside=[box.contains(t.box.x,t.box.y) for t in l.tokens if t.text.strip()]
        if not any(inside):remaining.append(l)
        elif not all(inside):return
    pictures=[];hits=0
    for pic in page.pictures:
        b=pic.box
        if not b.overlap(box):
            pictures.append(pic);continue
        if pic.kind not in ('native-detail','panel-background'):return
        im=cv2.imdecode(np.frombuffer(pic.data,'uint8'),cv2.IMREAD_COLOR)
        if im is None:return
        h,w=im.shape[:2]
        im[max(0,int((box.top-b.top)*h/b.h)-1):max(0,round((box.bottom-b.top)*h/b.h)+2),
           max(0,int((box.left-b.left)*w/b.w)-1):max(0,round((box.right-b.left)*w/b.w)+2)]=255
        hits+=1
        if im.min()<248:pictures.append(replace(pic,data=encode(im)))
    if not hits or len(remaining)==len(page.labels):return
    page.pictures=pictures;page.labels=remaining
    page.regions.append(dict(type='editable-cluster',**info))
    page.warnings.append('已在原位置生成可编辑图表，数据单位为百分点。请复核图例、脚注和标注值。')
