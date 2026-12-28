"""Opt-in TeX displays. Recover complete, isolated fraction/sum chains only."""
from collections import Counter
from copy import deepcopy
from statistics import median
from lxml import etree as ET
from docx.oxml.ns import qn

from .model import Box,Line
from .math15 import node,symbol
from .tex_display import _check


def value(t):
    if t.font=='CMEX10':
        return {'(cid:88)':'∑','(cid:98)':'̂'}.get(t.text,t.text)
    if t.font=='CMMI10' and t.text=='(cid:96)':return 'ℓ'
    return t.text


def run(t,size):
    s=value(t)
    _check(len(s)==1 and (s.isalnum() or s in '(){}[]|−+×=,.∗∇∆∥≤≥≠∈≈⊤′:'))
    _check(t.font.startswith(('CMR','CMMI','CMSY','CMSS','CMBX','MSBM','NimbusRom')))
    if t.font.startswith('MSBM'):
        _check('A'<=s<='Z')
        r=symbol(s,size)
        r.insert(0,node('rPr',node('scr',val='double-struck'),node('sty',val='p')))
        return r
    if t.font.startswith('CMBX'):
        r=symbol(s,size)
        r.insert(0,node('rPr',node('sty',val='b')))
        return r
    return symbol(s,size,s=='∥' or t.font.startswith(('CMR','CMSS','NimbusRom')) and s.isalpha())


def row(group,size):
    _check(group and max(t.baseline for t in group)-min(t.baseline for t in group)<.1*size)
    return [run(t,size) for t in sorted(group,key=lambda t:t.box.x)]


def atoms(group,base,s):
    """Associate accents and side scripts before forming a sum's operand."""
    main=sorted([t for t in group if t.size>=.91*s and abs(t.baseline-base)<.12*s and value(t)!='̂'],
                key=lambda t:t.box.left)
    other=[t for t in group if t not in main]
    _check(main and all(t.font.startswith(('CM','MSBM')) for t in main))
    out=[]
    for i,t in enumerate(main):
        el=run(t,s)
        accents=[u for u in other if value(u)=='̂' and t.box.left<=u.box.x<=t.box.right]
        if accents:
            _check(len(accents)==1 and value(t).isalpha() and -.5*s<=accents[0].baseline-base<=.08*s)
            other.remove(accents[0])
            el=node('acc',node('accPr',node('chr',val='̂')),node('e',el))
        stop=main[i+1].box.left if i+1<len(main) else t.box.right+2*s
        right=[u for u in other if u.box.left>=t.box.right-.16*s and u.box.x<stop]
        if right:
            closing_norm=(value(t)=='∥' and sum(value(k)=='∥' for k in main[:i+1])%2==0
                          and all(u.baseline<base for u in right))
            _check(value(t).isalnum() or value(t) in ')]}∆' or closing_norm)
            _check(min(u.box.left for u in right)<t.box.right+.5*s and
                   all(u.size<=.88*s and .1*s<abs(u.baseline-base)<.88*s for u in right))
            lo=[u for u in right if u.baseline>base]
            hi=[u for u in right if u.baseline<base]
            args=[node('e',el)]
            if lo:args.append(node('sub',*row(lo,s)))
            if hi:args.append(node('sup',*row(hi,s)))
            el=node('sSubSup' if lo and hi else 'sSub' if lo else 'sSup',*args)
            other=[u for u in other if u not in right]
        out.append(el)
    _check(not other)
    return out


def parse(chars,base,size,bars):
    ordered=sorted(chars,key=lambda t:t.box.x)
    sums=[t for t in ordered if value(t)=='∑']
    _check(1<=len(sums)==len(bars)<=4)
    _check(all(t.baseline is not None and not t.rotated and t.confidence is None for t in chars))
    parts=[]
    pending=ordered
    for bar,op in zip(sorted(bars,key=lambda b:b['x0']),sums):
        l,r,y=bar['x0'],bar['x1'],bar['top']
        _check(0<op.box.left-r<.75*size and .1*size<base-y<.45*size and
               .6*size<base-op.baseline<1.35*size)
        before=[t for t in pending if t.box.x<l]
        _check(before and value(before[-1])=='=')
        parts.extend(atoms(before,base,size))
        frac=[t for t in pending if l<=t.box.x<r]
        _check(all(t.box.left>=l-.12*size and t.box.right<=r+.12*size for t in frac))
        num=[t for t in frac if t.baseline<y]
        den=[t for t in frac if t.baseline>y]
        _check(num and den and den[0].baseline>base+.35*size)
        parts.append(node('f',node('num',*row(num,size)),node('den',*row(den,size))))
        limits=[t for t in pending if r<=t.box.x<=op.box.right+.06*size and t is not op]
        under=[t for t in limits if t.baseline>base+.75*size]
        over=[t for t in limits if t.baseline<base-.75*size]
        _check(under and over and len(under)+len(over)==len(limits)
               and all(t.size<.9*size for t in limits))
        rest=[t for t in pending if t.box.x>op.box.right+.06*size]
        depth=0
        split=len(rest)
        for j,t in enumerate(rest):
            ch=value(t)
            if ch in ('(','[','{'):depth+=1
            if ch in (')',']','}'):depth-=1
            _check(depth>=0)
            if not depth and ch in ('=',',','.','+','−') and abs(t.baseline-base)<.12*size:
                split=j
                break
        _check(not depth and split)
        operand=atoms(rest[:split],base,size)
        prop=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
        parts.append(node('nary',prop,node('sub',*row(under,size)),node('sup',*row(over,size)),node('e',*operand)))
        pending=rest[split:]
    if pending:parts.extend(atoms(pending,base,size))
    tree=node('oMath',*parts)
    out=Counter(c for el in tree.iter(qn('m:t')) for c in el.text)
    out['∑']+=len(list(tree.iter(qn('m:nary'))))
    out['̂']+=len(list(tree.iter(qn('m:acc'))))
    _check(out==Counter(value(t) for t in chars))
    return ET.tostring(tree)


def find(page,pg):
    chars=[t for l in page.lines for t in l.tokens if t.text.strip()]
    if (page.tables or page.labels or page.rotation or pg.rotation or any(pg.cropbox[:2])
            or len(chars)>8500 or any(t.baseline is None for t in chars)):return []
    found=[]
    for op in chars:
        if value(op)!='∑' or op.font!='CMEX10':continue
        s=op.size
        if not 8<=s<=15 or any(op in line.tokens for line in found):continue
        anchors=[t.baseline for t in chars if t.text=='=' and t.font.startswith('CMR') and
                 t.size>.93*s and .6*s<t.baseline-op.baseline<1.35*s]
        if not anchors:continue
        base=median(anchors)
        group=[t for t in chars if abs(t.baseline-base)<1.62*s]
        if not 10<=len(group)<=124 or min(t.box.left for t in group)<.12*page.width:continue
        if any(1.62*s<=abs(t.baseline-base)<2.15*s for t in chars):continue
        bars=[r for r in pg.lines+pg.rects if r['height']<=.8 and
              r['width']>.32*s and abs(r['top']-base)<.55*s]
        try:xml=parse(group,base,s,bars)
        except (ValueError,IndexError):continue
        box=Box(min(t.box.left for t in group),base-s*1.76,max(t.box.right for t in group),base+1.60*s)
        if any(box.overlap(l.box)>0 for l in found):continue
        found.append(Line(box,group,equation=xml))
    return found


def hybrid(page,pg,raster,chars,dpi,render,encode):
    """Keep opaque parts of a damaged TeX map as art, excluding recovered displays."""
    from .local_details import _math_faces,_restore
    import pypdfium2 as pdf
    import cv2
    if (page.mode!='text' or page.fields or page.tables or page.labels or
            any(pic.kind!='header-rule' for pic in page.pictures) or
            'CMEX10' not in _math_faces(page) or len(chars)>10000):return False
    found=find(page,pg)
    if not found:return False
    remove={id(t) for l in found for t in l.tokens}
    keep=[]
    for l in page.lines:
        remain=[t for t in l.tokens if t.text.strip() and id(t) not in remove]
        if remain and any(id(t) in remove for t in l.tokens):return False
        if remain:keep.append(l)
    trial=deepcopy(page)
    trial.lines=deepcopy(keep)
    try:_restore(pg,raster,trial,chars,dpi,render,encode,displays=found)
    except (ValueError,OverflowError,RuntimeError,pdf.PdfiumError,cv2.error):return False
    if not any(r['type']=='native-details' and r['symbols'] for r in trial.regions):return False
    for line in found:
        trial.regions.append(dict(type='editable-math',method='stacked-limits',bbox=list(line.box),
                                  sums=sum(value(t)=='∑' for t in line.tokens)))
    trial.lines=sorted(trial.lines+found,key=lambda l:l.box.top)
    trial.warnings.append('已恢复分式、上下限和求和项，请核对算子及脚标。')
    page.lines,page.labels,page.pictures=trial.lines,trial.labels,trial.pictures
    page.regions,page.warnings,page.review=trial.regions,trial.warnings,trial.review
    return True
