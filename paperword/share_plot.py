"""Complete 100-percent columns with external data labels and an independent legend."""
from collections import defaultdict
from statistics import median
import re
from .cluster_chart import x,y,require,safe
from .model import Box
from .tables import color_hex


def check_stacks(columns,colors,words,top,bottom,pitch):
    """Validate every segment against a printed number; never infer a missing value."""
    require(3<=len(columns)<=16 and 2<=len(colors)<=6 and bottom>top+100)
    require(len(words)==len(columns)*len(colors))
    rows=[];used=set()
    for column in columns:
        require(len(column)==len(colors))
        require(abs(column[0]['bottom']-bottom)<.8 and abs(column[-1]['top']-top)<.8)
        values=[]
        for j,bar in enumerate(column):
            require(color_hex(bar['non_stroking_color'])==colors[j])
            require(not j or abs(bar['bottom']-column[j-1]['top'])<.8)
            matches=[w for w in words if id(w)not in used and abs(x(w)-x(bar))<.44*pitch and
                     abs(y(w)-y(bar))<max(2.3,min(4.,bar['height']*.35))]
            require(len(matches)==1)
            word=matches[0]
            used.add(id(word))
            s=word['text'].removesuffix('%')
            require(re.fullmatch(r'[0-9]{1,3}\.[0-9]',s) and 0<float(s)<=100)
            require(abs(100*bar['height']/(bottom-top)-float(s))<=.16)
            values.append(s)
        require(abs(sum(float(s)for s in values)-100)<=.051*len(colors))
        rows.append(values)
    require(len(used)==len(words))
    return rows


def extract(pg):
    if pg.rotation or any(pg.cropbox[:2]) or not 12<=len(pg.rects)<=850:return
    color=lambda r:color_hex(r.get('non_stroking_color'))
    fills=[r for r in pg.rects if r.get('fill')and color(r)not in ('000000','FFFFFF')]
    bars=defaultdict(list)
    for r in fills:
        if 10<=r['width']<=75 and r['height']>=3:bars[round(x(r))].append(r)
    cols=[sorted(v,key=lambda r:-r['bottom'])for _,v in sorted(bars.items())if len(v)>=2]
    if not 3<=len(cols)<=16:return
    try:
        palette=list(map(color,cols[0]))
        require(2<=len(set(palette))==len(palette)<=6)
        require(all(list(map(color,c))==palette for c in cols))
        centers=[x(c[0])for c in cols]
        pitch=median(b-a for a,b in zip(centers,centers[1:]))
        width=cols[0][0]['width']
        require(1.1*width<pitch<5*width)
        require(all(abs(b-a-pitch)<.8 for a,b in zip(centers,centers[1:])))
        require(all(abs(r['width']-width)<.6 for c in cols for r in c))
        top=cols[0][-1]['top'];bottom=cols[0][0]['bottom']
        left=centers[0]-pitch*.5;right=centers[-1]+pitch*.5
        require(100<bottom-top and 200<right-left<pg.width and left>=20)
        require(any(abs(r['x0']-left)<1.5 and abs(r['top']-top)<1.5 and
                    abs(r['bottom']-bottom)<1.5 and abs(r['x1']-right)<1.5 for r in pg.rects))
        swatches={}
        for col in palette:
            candidates=[r for r in fills if color(r)==col and 3<=r['width']<min(width,20)
                     and 3<=r['height']<12 and bottom+18<y(r)<bottom+180]
            require(len(candidates)==1)
            swatches[col]=candidates[0]
        words=pg.extract_words()
        names=[]
        for col in palette:
            icon=swatches[col]
            stop=min((r['x0']for r in swatches.values()if r['x0']>icon['x1'] and
                      abs(y(r)-y(icon))<6),default=right+14)
            label=sorted([w for w in words if icon['x1']<x(w)<stop and
                          abs(y(icon)-y(w))<4 and w['height']>=icon['height']*.98],key=x)
            require(label)
            # Preserve the full printed bilingual key outside the chart.
            text=' '.join(w['text']for w in label).replace('，',',').strip()
            names.append(safe(text))
        require(len(set(names))==len(palette))
        axes=[w for w in words if left-38<x(w)<left and top-5<y(w)<bottom+5]
        require(len(axes)>=3 and all(re.fullmatch(r'\d+(?:\.\d)?%?',w['text'])for w in axes))
        values=[float(w['text'].removesuffix('%'))for w in axes]
        require(min(values)==0 and max(values)==100)
        require(all(abs(y(w)-(bottom-(bottom-top)*v/100))<3 for w,v in zip(axes,values)))
        labels=[w for w in words if left<=x(w)<=right and top-3<=y(w)<=bottom+1]
        matrix=check_stacks(cols,palette,labels,top,bottom,pitch)
        cats=[];low=bottom
        for mid in centers:
            items=[w for w in words if abs(x(w)-mid)<pitch*.22 and bottom+1<y(w)<bottom+17]
            require(len(items)==1)
            cats.append(safe(items[0]['text']))
            low=max(low,items[0]['bottom'])
        require(len(set(cats))==len(cats))
        frame=Box(min(w['x0']for w in axes)-1, min(w['top']for w in axes)-.7, right+1,low+.7)
        require(0<frame.left and frame.right<pg.width and frame.w*frame.h<.54*pg.width*pg.height)
        require(not any(frame.contains(x(r),y(r))for r in pg.images))
        require(not any(frame.contains(x(r),y(r)) and r.get('stroke') and
                        (len(r.get('pts',()))>8 or len(r.get('pts',()))<=3 and r['height']>4 and r['width']>4)
                        for r in pg.curves))
        require(sum(frame.contains(x(w),y(w))for w in words)==len(labels)+len(cats)+len(axes))
        return dict(kind='share',bbox=list(frame),colors=palette,values=matrix,names=names,
                    categories=cats,footnotes=[['']*len(palette)for c in cols],
                    maximum=100,gap=round(100*(pitch/width-1)),line_ids=[])
    except ValueError:
        return
