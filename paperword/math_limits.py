"""Conservative recognition of centered operator limits and scaled sums."""
from dataclasses import replace
from collections import Counter
from docx.oxml.ns import qn
from lxml import etree as ET
from .math15 import node
from .tex_display import _check
import re


def enabled():
    return True


def has_limit(pool,base,s):
    if not enabled():return False
    if not any(t.text in ('∈','⊆','⊂') and .46*s<t.baseline-base<s*.94 for t in pool):return False
    row=sorted((t for t in pool if abs(t.baseline-base)<.11*s and t.size>=.91*s),key=lambda t:t.box.left)
    return bool(re.search('arg(?:min|max)',''.join(t.text for t in row)))


def normalize(token):
    name=token.font
    c=token.text
    if re.fullmatch('MnSymbol[0-9]+',name):
        _check(len(c)==1 and c in '=≤≥∑+−(),[]̂E')
        if c=='̂':return replace(token,font='CMR10',text='ˆ')
        return replace(token,font='CMSY10')
    if re.fullmatch('BBOLD[0-9]+',name):
        _check(c=='1')
        return replace(token,font='dsrom10')
    _check(not c.startswith('(cid:'))
    from .math_syntax import decode
    return decode(token)


def scaled_sum(group,base,s,bars):
    """Require one isolated horizontal fraction preceding a two-limit sum."""
    from .math_syntax import sequence
    _check(enabled() and len(bars)==1 and 12<=len(group)<=90)
    _check(all(t.baseline is not None and not t.rotated and t.confidence is None for t in group))
    raw=[normalize(t)for t in group]
    signs=[t for t in raw if t.text=='∑']
    _check(len(signs)==1)
    op=signs[0]
    a,z,y=bars[0]
    _check(.1*s<base-y<.45*s and .2*s<op.box.left-z<.9*s)
    left=[t for t in raw if t.box.x<a]
    above=[t for t in raw if a<=t.box.x<=z and t.baseline<y]
    below=[t for t in raw if a<=t.box.x<=z and t.baseline>y]
    _check(left and left[-1].text in ('=','≤','≥')and above and below)
    _check(all(t.box.left>=a-.1*s and t.box.right<z+.1*s for t in above+below))
    _check(all(abs(t.baseline-base)>.42*s for t in above+below))
    tail=[t for t in raw if t.box.x>z and t is not op]
    start=next((t for t in tail if t.box.x>op.box.right and abs(t.baseline-base)<.15*s),None)
    _check(start is not None)
    limits=[t for t in tail if t.box.x<start.box.left]
    body=[t for t in tail if t.box.x>=start.box.left]
    high=[t for t in limits if t.baseline<base-.55*s]
    low=[t for t in limits if t.baseline>base+.55*s]
    _check(len(limits)==len(high)+len(low) and high and low and body)
    for part in (high,low):
        _check(abs((part[0].box.left+part[-1].box.right)/2-op.box.x)<s*.26)
        _check(all(t.size<=.85*s and abs(t.baseline-base)<1.44*s for t in part))
    _check(any(t.text in '=∈≤≥'for t in low))
    _check(not any(t.text in ('=','+','−') and abs(t.baseline-base)<.1*s for t in body))
    lhs=sequence(left,s,base=base,em=s)
    frac=node('f',node('num',*sequence(above,s)),node('den',*sequence(below,s)))
    opts=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
    total=node('nary',opts,node('sub',*sequence(low,s)),node('sup',*sequence(high,s)),
               node('e',*sequence(body,s,base=base,em=s)))
    root=node('oMath',*lhs,frac,total)
    actual=Counter(c for r in root.iter(qn('m:t')) for c in r.text)
    actual['∑']+=1
    for t in root.iter(qn('m:accPr')):
        _check(t[0].get(qn('m:val'))=='̂')
        actual['ˆ']+=1
    _check(Counter(t.text for t in raw)==actual)
    return ET.tostring(root)
