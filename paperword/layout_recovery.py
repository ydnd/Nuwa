"""Local evidence for recovered word boundaries, parallel flow and painted panels.

No renderer, OCR call, network request or document-wide search. The previous
layout survives unless repeated independent observations support a change.
"""
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import median
from bisect import bisect_left
import re

from .model import Box

HAN = re.compile(r'[\u3400-\u9fff]')
LATIN = re.compile(r'[A-Za-z]')
PUNCT = re.compile(r'[0-9０-９.,:;!?%()/\[\]+—–\-，。；、：∶？！“”‘’（）《》％￥]')


def align_marks(chars):
    """Estimate the visual centre from CJK anchors on the same writing baseline."""
    if not 150<=len(chars)<=16000:
        return chars,0
    bands=defaultdict(list)
    candidates=[]
    for i,c in enumerate(chars):
        value=c.get('text','')
        if len(value)!=1 or not c.get('matrix') or not c.get('upright',True):
            continue
        a,b,d,e,_,baseline=c['matrix']
        s=c['size']
        if not 5<=s<=30 or abs(b)+abs(d)>.001 or min(a,e)<=0:
            continue
        if HAN.fullmatch(value):
            bands[round(baseline,1)].append(c)
        elif PUNCT.fullmatch(value):
            candidates.append((i,c,baseline))
    levels=sorted(k for k,cs in bands.items() if len(cs)>=5)
    if len(levels)<5 or len(candidates)<6:return chars,0
    anchors={}
    for k in levels:
        cs=bands[k]
        size=median(c['size'] for c in cs)
        top=median(c['top'] for c in cs)
        if max(abs(c['top']-top) for c in cs)>.16*size:continue
        anchors[k]=(size,top,min(c['x0'] for c in cs),max(c['x1'] for c in cs))
    proposals=defaultdict(list)
    for i,c,y in candidates:
        s=c['size']
        at=bisect_left(levels,y)
        number=c['text'].isdecimal() or c['text'] in ('％','%')
        near=[k for k in levels[max(0,at-1):at+1] if abs(k-y)<=(.17 if number else .06)*s and k in anchors]
        if len(near)!=1:continue
        k=near[0]
        size,top,x0,x1=anchors[k]
        delta=top-c['top']
        if (.94*size<=s<=1.06*size and .45*s<abs(delta)<.92*s
                and x0-4*s<=c['x0']<=x1+4*s):
            proposals[c.get('fontname'),round(s,1),number].append((i,k,delta))
    adjusted={}
    for group in proposals.values():
        if len(group)<6 or len({k for _,k,_ in group})<4:continue
        offset=median(d for _,_,d in group)
        for i,k,delta in group:
            c=chars[i]
            if abs(delta-offset)<.07*c['size']:
                adjusted[i]=dict(c,top=c['top']+delta,bottom=c['bottom']+delta)
    return ([adjusted.get(i,c) for i,c in enumerate(chars)],len(adjusted)) if adjusted else (chars,0)


def recover_column_words(page,layout,raster,pg):
    """Restore only boundaries supported by unique, aligned PDFium line strings."""
    from .columns import column_groups
    from .native_zones import _boundaries, _measure
    if layout.get('art') or layout.get('tracks') or page.labels or page.tables:
        return
    tokens=[t for l in page.lines[layout['first']:layout['end']] for t in l.tokens]
    if (not 400<=len(tokens)<=12000 or sum(t.text.isspace() for t in tokens)>.015*len(tokens)
        or sum(bool(LATIN.fullmatch(t.text)) for t in tokens)<.55*len(tokens)
        or any(t.confidence is not None or t.inline_math or t.field_fill for t in tokens)):
        return
    layer=raster.get_textpage()
    try:
        ref,breaks=_boundaries(layer.get_text_bounded())
    finally:
        layer.close()
    if len(breaks)<18:return
    add={}
    good=0
    for col in column_groups(page,layout):
        for line in col:
            if (len(line.text)<12 or len(LATIN.findall(line.text))<10
                    or re.search(r'://|www\.|\S+@\S+',line.text)
                    or any(t.rotated or '(cid:' in t.text for t in line.tokens)):
                continue
            parts=[_boundaries(t.text)[0] for t in line.tokens]
            key=''.join(parts)
            start=ref.find(key)
            unique=start>=0 and ref.find(key,start+1)<0
            pos=0
            changed=False
            for i,(t,part) in enumerate(zip(line.tokens,parts)):
                if i and part:
                    prev=line.tokens[i-1]
                    gap=t.box.left-prev.box.right
                    s=min(t.size,prev.size)
                    if (prev.text.strip() and t.text.strip() and .09*s<=gap<=1.12*s
                            and _boundary(key,pos,start if unique else -1,ref,breaks)
                            and abs(t.box.y-prev.box.y)<.32*s
                            and (prev.text[-1].isalpha() or t.text[0].isalpha()
                                 or prev.text[-1] in ',:;.)')
                            and prev.text[-1] not in '/@' and t.text[0] not in '/@'):
                        add[id(t)]=replace(t,box=Box(prev.box.right,t.box.top,t.box.left,t.box.bottom),text=' ')
                        changed=True
                pos+=len(part)
            good+=int(changed)
    if good<6 or len(add)<16:return
    faces={(round(c['x0'],2),round(c['top'],2)):c.get('fontname','') for c in pg.chars}
    for l in page.lines[layout['first']:layout['end']]:
        out=[]
        for token in l.tokens:
            face=faces.get((round(token.box.left,2),round(token.box.top,2)),'')
            for t in ([add[id(token)],token] if id(token) in add else [token]):
                if t.font.startswith('NimbusRom'):
                    t=replace(t,font='Times New Roman',bold=t.bold or 'NimbusRomNo9L-Medi' in face,italic='Ital' in face)
                if t.font in ('Times New Roman','Calibri','Consolas'):_measure(t)
                out.append(t)
        l.tokens=out
    page.regions.append(dict(type='column-word-recovery',insertions=len(add),lines=good))


def _boundary(line,pos,offset,source,breaks):
    """An accent or a ligature outside the local window need not veto a word."""
    if offset>=0:return offset+pos in breaks
    left=max(0,pos-7)
    window=line[left:pos+7]
    if len(window)<9:return False
    first=source.find(window)
    return first>=0 and first+pos-left in breaks and source.find(window,first+1)<0


def reserve_side(page,*,edge=1):
    """Use the union of side-by-side vertical spans, keeping the grid in body flow."""
    if (len(page.tables)!=1 or page.labels or page.fields or page.pictures or not page.lines):
        return
    g=page.tables[0];b=g.box
    if (g.origin!='vector' or g.rows<4 or g.cols<2 or b.h<.15*page.height
            or not .25*page.width<b.w<.64*page.width or b.bottom>page.height-4
            or any(c.pictures or c.nested for c in g.cells.values())):
        return
    side=[]
    for l in page.lines:
        if not b.top<=l.box.y<=b.bottom:continue
        if (l.equation or l.box.top<b.top-edge or l.box.bottom>b.bottom+edge
            or any(t.confidence is not None or t.field_fill or t.inline_math or t.rotated for t in l.tokens)):
            return
        if min(l.box.right-b.left,b.right-l.box.left)>-max(2,.25*l.size):return
        side.append(l)
    if not 5<=len(side)<=48 or len(side)==len(page.lines):return
    if len({l.box.x<b.left for l in side})!=1:return
    if sum(len(l.text) for l in side)<70 or side[-1].box.bottom-side[0].box.top<b.h*.3:return
    if sum(l.box.w>=5*l.size for l in side)<len(side)*.6:return
    starts=Counter(round(l.box.left/4) for l in side)
    if max(starts.values())<len(side)*.6:return
    if any(z.box.top-a.box.top<.88*min(a.size,z.size) for a,z in zip(side,side[1:])):return
    ids={id(l) for l in side}
    page.lines=[l for l in page.lines if id(l) not in ids]
    page.labels.extend(side)
    page.regions.append(dict(type='parallel-table-text',bbox=list(b),lines=len(side)))
    page.warnings.append('并排说明保留为定位文字，表格仍可编辑。大幅增删后请核对相邻内容。')


def panel_plan(pg,page):
    """Evidence from independent paint types. Never consume a populated data grid."""
    from .native_zones import _box
    if not page.tables or len(page.tables)>16:return None
    if page.width>page.height:
        panels=[_box(o) for o in pg.rects if o.get('fill') and .18*page.width<o['width']<.44*page.width
                and .32*page.height<o['height']<.86*page.height]
        row=sorted(panels,key=lambda b:b.left)
        if (3<=len(row)<=4 and max(b.top for b in row)-min(b.top for b in row)<3
                and max(b.bottom for b in row)-min(b.bottom for b in row)<3
                and all(a.right<=b.left for a,b in zip(row,row[1:]))
                and all(g.box.bottom<row[0].top for g in page.tables)
                and all(sum(b.contains(t.box.x,t.box.y) for l in page.lines for t in l.tokens)>=20 for b in row)):
            return 'cards',list(page.tables)
    if len(page.tables)<3:return None
    bars=[_box(r) for r in pg.rects if r.get('fill') and 1<r['width']<26 and r['height']>4]
    series=[_box(c) for c in pg.curves if c.get('stroke') and len(c.get('pts',()))>=6
            and c['width']>=55 and c['height']>6]
    plots=[];kept=[]
    for g in page.tables:
        b=g.box
        labels=''.join(c.text for c in g.cells.values())
        hits=[r for r in bars if r.overlap(b)>.85]
        drawn=sum(s.overlap(b)>.60 and s.w>.52*b.w for s in series)
        repeated=(len(hits)>=8 and len({round(r.x) for r in hits})>=5)
        backed=any(o.get('fill') and _box(o).w<.55*page.width and b.overlap(_box(o))>.93
                   for o in (*pg.rects,*pg.curves))
        if (b.w<page.width*.49 and b.h>page.height*.09 and g.cols>=3 and g.rows>=2
                and backed and ((not labels and (drawn or g.cols>=10))
                  or (repeated and re.fullmatch(r'[\d.,+%％−\s-]{0,50}',labels)))):
            plots.append(g)
        else:kept.append(g)
    if (len(plots)>=2 and all(g.box.h<.15*page.height or any(c.text for c in g.cells.values()) for g in kept)
            and all(a.box.bottom<=b.box.top+1 for a,b in zip(kept,kept[1:]))):
        return 'multipanel',kept
    return None
