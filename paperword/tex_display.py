"""Reconstruct a restricted family of TeX displays from glyph baselines and rule topology."""
from collections import Counter
from dataclasses import replace
from statistics import median
import re
from lxml import etree as ET
from docx.oxml.ns import qn

from .model import Box,Line
from .math15 import node,symbol

def _check(test):
    if not test:
        raise ValueError('ambiguous display')

def _value(t):
    if t.font=='CMEX10':
        return {'(cid:80)':'∑','(cid:113)':'√'}.get(t.text,t.text)
    return t.text

def _run(t,size):
    s=_value(t)
    _check(len(s)==1 and (s.isalnum() or s in '×∈∀∃≈≤≥∞∥+−-*/=.,:;()[]|'))
    if t.font.startswith('MSBM'):
        _check('A'<=s<='Z')
        run=symbol(s,size)
        run.insert(0,node('rPr',node('scr',val='double-struck'),node('sty',val='p')))
        return run
    return symbol(s,size,t.font.startswith('CMR') and s.isalpha())

def _horizontal(tokens,size):
    ordered=sorted(tokens,key=lambda v:v.box.left)
    _check(ordered and max(t.baseline for t in ordered)-min(t.baseline for t in ordered)<size*.13)
    return [_run(t,size) for t in ordered]

def _expression(tokens,base,size):
    major=sorted([t for t in tokens if abs(t.baseline-base)<.12*size],key=lambda t:t.box.left)
    _check(major)
    pending=[t for t in tokens if abs(t.baseline-base)>=.12*size]
    _check(all(t.size<.92*size and abs(t.baseline-base)<.9*size for t in pending))
    result=[]
    i=0
    while i<len(major):
        t=major[i]
        fn=''.join(v.text for v in major[i:i+3])
        if fn in ('max','min') and all(v.font.startswith('CMR') for v in major[i:i+3]):
            right=major[i+2].box.right
            lim=[v for v in pending if v.baseline>base and t.box.left<=v.box.x<=right]
            if lim:
                result.append(node('limLow',node('e',symbol(fn,size,True)),
                                   node('lim',*_horizontal(lim,size))))
                pending=[v for v in pending if v not in lim]
                i+=3
                continue
        expr=_run(t,size)
        edge=major[i+1].box.left if i+1<len(major) else t.box.right+size*1.65
        scripts=[s for s in pending if t.box.right-.16*size<=s.box.left and s.box.x<edge]
        if scripts:
            _check(min(s.box.left for s in scripts)-t.box.right<.55*size)
            upper=[s for s in scripts if s.baseline<base]
            lower=[s for s in scripts if s.baseline>base]
            parts=[node('e',expr)]
            if lower:parts.append(node('sub',*_horizontal(lower,size)))
            if upper:parts.append(node('sup',*_horizontal(upper,size)))
            expr=node('sSubSup' if upper and lower else 'sSup' if upper else 'sSub',*parts)
            pending=[v for v in pending if v not in scripts]
        result.append(expr)
        i+=1
    _check(not pending)
    return result

def _sum(tokens,size):
    ordered=sorted(tokens,key=lambda t:t.box.left)
    _check(len(ordered)>=4 and _value(ordered[0])=='∑')
    op=ordered[0]
    terms=[v for v in ordered[1:] if v.size>=.9*size]
    _check(terms)
    x=terms[0].box.left
    base=median(v.baseline for v in terms)
    limits=[v for v in ordered[1:] if v.box.x<x]
    _check(all(v.box.left>=op.box.right-.15*size for v in limits))
    lower=[v for v in limits if v.baseline>base]
    upper=[v for v in limits if v.baseline<base]
    _check(len(lower)+len(upper)==len(limits))
    body=_expression([v for v in ordered[1:] if v.box.x>=x],base,size)
    pr=node('naryPr',node('chr',val='∑'),node('limLoc',val='subSup'),node('grow',val=0))
    return node('nary',pr,node('sub',*_horizontal(lower,size)),node('sup',*_horizontal(upper,size)),node('e',*body))

def _parse(chars,base,size,rules):
    if not rules:
        return _expression(chars,base,size)
    bar=max(rules,key=lambda r:r['width'])
    left,right,y=bar['x0'],bar['x1'],bar['top']
    _check(abs(base-y)<size*.5 and left<right and max(t.box.x for t in chars)<right+.1)
    numerator=[v for v in chars if left<=v.box.x and v.baseline<y]
    denominator=[v for v in chars if left<=v.box.x and v.baseline>=y]
    radicals=sorted((t for t in denominator if _value(t)=='√'),key=lambda t:t.box.left)
    rails=sorted((l for l in rules if l is not bar),key=lambda l:l['x0'])
    _check(1<=len(rails)==len(radicals)<=4)
    pieces=[]
    for radical,rail in zip(radicals,rails):
        _check(abs(rail['x0']-radical.box.right)<.15*size and 0<rail['top']-y<.65*size
               and rail['x1']<=right+1 and abs(rail['top']-radical.baseline)<.35*size)
        body=[t for t in denominator if rail['x0']<=t.box.x<rail['x1']]
        pieces.append(node('rad',node('radPr',node('degHide',val=1)),node('deg'),node('e',_sum(body,size))))
    fraction=node('f',node('num',_sum(numerator,size)),node('den',*pieces))
    return _expression([v for v in chars if v.box.x<left],base,size)+[fraction]

def recover(page,pg):
    """Leave unsupported regions untouched for the normal math parser."""
    if page.tables or page.labels or page.rotation or pg.rotation or any(pg.cropbox[:2]):
        return []
    rows=page.lines
    if not any(t.font.startswith(('CMEX','MSBM')) for l in rows for t in l.tokens):
        return []
    tokens=[t for l in rows for t in l.tokens if t.text.strip()]
    if not tokens or any(t.baseline is None or t.rotated or t.confidence is not None for t in tokens):
        return []
    displays=[]
    removed=set()
    for eq in (t for t in tokens if t.text=='=' and t.font.startswith('CMR')):
        if id(eq) in removed:continue
        size=eq.size
        base=eq.baseline
        if not 7<=size<=20:continue
        near=[t for t in tokens if abs(t.baseline-base)<1.9*size]
        extent=1.9*size if any(t.font=='CMEX10' for t in near) else .9*size
        line=sorted((v for v in near if abs(v.baseline-base)<extent),key=lambda t:t.box.left)
        if not 5<=len(line)<=180 or any(id(v) in removed for v in line):continue
        tail=re.search(r'\(\d{1,3}\)$',''.join(t.text for t in line))
        if not tail:continue
        chars=line[:-len(tail[0])]
        if (not chars or chars[0].box.left<.14*page.width or line[-len(tail[0])].box.left-chars[-1].box.right<1.35*size
            or not all(t.font.startswith(('CM','MSBM')) for t in chars)
            or not any(t.font.startswith(('MSBM','CMEX')) for t in chars)):continue
        rules=[r for r in pg.lines if r['height']<.8 and r['width']>size and abs(r['top']-base)<.65*size]
        try:
            tree=node('oMath',*_parse(chars,base,size,rules))
            before=Counter(_value(t) for t in chars)
            after=Counter(c for el in tree.iter(qn('m:t')) for c in el.text)
            after['∑']+=sum(1 for el in tree.iter(qn('m:nary')))
            after['√']+=sum(1 for el in tree.iter(qn('m:rad')))
            _check(before==after)
        except (ValueError,IndexError):
            continue
        group={id(t) for t in line}
        # Do not remove part of a line or overlap neighbouring ordinary text.
        hit=[l for l in rows if any(id(t) in group for t in l.tokens)]
        if any(id(t) not in group and t.text.strip() for l in hit for t in l.tokens):continue
        box=Box(chars[0].box.left,min(t.box.top for t in chars),max(t.box.right for t in chars),max(t.box.bottom for t in chars))
        if rules:
            # A complex fraction needs a full denominator descent in Writer.
            box=box._replace(top=max(0,box.top-.95*size),bottom=box.bottom+.25*size)
        displays.append(Line(box,chars,equation=ET.tostring(tree),label=tail[0],label_right=line[-1].box.right))
        removed.update(group)
        page.regions.append(dict(type='editable-math',method='tex-rules',bbox=list(box),label=tail[0],
                                  fractions=int(bool(rules)),roots=before['√'],sums=before['∑']))
    if displays:
        page.lines=[l for l in rows if not any(id(t) in removed for t in l.tokens)]
    return displays
