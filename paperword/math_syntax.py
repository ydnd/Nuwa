"""Second pass for isolated TeX expressions with nested indices and mixed families."""
from collections import Counter
from dataclasses import replace
from statistics import median
import re
from lxml import etree as ET
from docx.oxml.ns import qn
from .math15 import node,symbol
from .tex_display import _check
from .stacked_math import run

_MAPPED={'(cid:104)':'⟨','(cid:105)':'⟩','(cid:107)':'∥','(cid:48)':'′','(cid:62)':'⊤'}
_OPEN={'(':')','[':']','{':'}','⟨':'⟩'}


def enabled():
    """One narrowly scoped switch for paired, offline validation."""
    return True


def expanded():
    """Switch only the accent and bounded-sum extension during ablation."""
    return True


def extended_families():
    """Ablation for paired delimiters, bold italic variables and Roman operators."""
    return True


def wide_displays():
    """Isolate the long-form extension in paired ablations."""
    return True


def aligned(eq,pool,x,z,left,right):
    """An aligned derivation can be left-biased without a right-hand number."""
    from .math_limits import enabled as limits_enabled
    if enabled() and limits_enabled() and eq.text=='←' and eq.font.startswith('CMSY'):
        return (min(x-left,right-z)>.18*eq.size and
                any(t is not eq and t.text=='←' and t.font==eq.font and
                    abs(t.box.left-eq.box.left)<.32*eq.size and 1.45*eq.size<abs(t.baseline-eq.baseline)<2.5*eq.size
                    for t in pool))
    if not enabled() or eq.text!='=' or min(x-left,right-z)<.48*eq.size:return False
    if not any(t is not eq and t.text=='=' and t.font==eq.font and
               abs(t.box.left-eq.box.left)<.15*eq.size and abs(t.size-eq.size)<.1*eq.size
               and 1.35*eq.size<abs(t.baseline-eq.baseline)<2.8*eq.size for t in pool):return False
    return True


def decode(t):
    text=t.text
    from .math_limits import enabled as limits_enabled
    if limits_enabled():
        if text=='←' and re.fullmatch('CMSY[0-9]+',t.font):return t
        if re.fullmatch('CMTT[0-9]+',t.font) and len(text)==1 and text.isascii() and text.isalpha():
            return replace(t,font='CMR10')
    if text in ('⊆','⊂','∪','∩') and re.fullmatch(r'CMSY\d+',t.font):return t
    if (wide_displays() and text=='(cid:63)' and t.font in ('CMMI7','CMMI5')
            and .49*t.size<t.box.w<.8*t.size):
        return replace(t,text='⋆')
    if extended_families():
        if re.fullmatch('CMMIB[0-9]+',t.font) and len(text)==1 and text.isalpha():return t
        if re.fullmatch('CMMI[0-9]+',t.font) and text=='(cid:15)':return replace(t,text='ϵ')
        if re.fullmatch('CMR[0-9]+',t.font) and text=='˜':return t
        if (t.font=='NimbusRomNo9L' or re.fullmatch(r'SFRM\d+',t.font)) and len(text)==1 and text.isascii() and text.isalnum():
            return replace(t,font='CMR10')
    if expanded():
        if t.font=='CMEX10' and text=='(cid:88)':return replace(t,text='∑')
        if re.fullmatch(r'CMR\d+',t.font) and text in ('ˆ','¯',';'):return t
        if re.fullmatch(r'CMSY\d+',t.font) and text in ('∀','∼','∃'):return t
    if re.fullmatch('CMSY[0-9]+',t.font):text=_MAPPED.get(text,text)
    if re.fullmatch('CMMI[0-9]+',t.font) and text=='(cid:96)':text='ℓ'
    _check(len(text)==1 and re.fullmatch(r'(?:CMR|CMMI|CMSY|CMSS|CMBX|MSBM|dsrom)\d+',t.font))
    _check(text.isalnum() or text in '⟨⟩⋆−-+×=,.∗∇∆∥≤≥≠∈≈⊤′:<>/()[]{}|→∞±·')
    return replace(t,text=text)


def glyph(t,s):
    if t.font.startswith('CMMIB'):
        r=symbol(t.text,s)
        r.insert(0,node('rPr',node('sty',val='bi')))
        return r
    if t.text in '∀∼∃;⊆⊂∪∩':return symbol(t.text,s)
    if t.font.startswith('dsrom'):
        _check(t.text=='1')
        r=symbol('1',s)
        r.insert(0,node('rPr',node('scr',val='double-struck'),node('sty',val='p')))
        return r
    if t.text in '⟨⟩⋆<>/→←∞±·-':return symbol(t.text,s)
    if t.font.startswith('CMSY') and t.text.isascii() and t.text.isalpha():
        _check(t.text.isupper())
        r=symbol(t.text,s)
        r.insert(0,node('rPr',node('scr',val='script'),node('sty',val='p')))
        return r
    return run(t,s)


def sequence(group,size,depth=0,base=None,em=None):
    """Partition a script relative to its parent baseline, then recurse within it."""
    _check(group and depth<=2)
    if depth==2:
        from .math_bands import deep_index
        pair=deep_index(group,size,depth)
        if pair:return pair
    accents=[t for t in group if t.text in ('ˆ','¯','˜')]
    if accents:
        group=[t for t in group if t not in accents]
        _check(group and len(accents)<=5)
    if em is None:em=max(t.size for t in group)
    if base is None:base=median(t.baseline for t in group if t.size>.91*em)
    row=sorted([t for t in group if t.size>=.91*em and abs(t.baseline-base)<.11*em],key=lambda t:t.box.left)
    _check(row and all(.88*em<=t.size<=1.1*em for t in row))
    sub=[t for t in group if t not in row]
    owned={}
    for a in accents:
        _check(.91*em<a.size<1.1*em and -.55*em<a.baseline-base<.09*em)
        hosts=[t for t in row if t.text.isalpha() and t.box.left-.03*em<=a.box.x<=t.box.right+.03*em]
        _check(len(hosts)==1 and id(hosts[0]) not in owned)
        owned[id(hosts[0])]=a.text
    _check(all(t.size<=.89*em for t in sub))
    letters=''.join(t.text for t in row)
    checked=letters
    # A compact, upright name with an explicit function argument is
    # distinct from running prose. Preserve each original letter.
    for m in re.finditer(r'[A-Za-z]{5,10}(?=\()',letters):
        name=row[m.start():m.end()]
        if m.start() and letters[m.start()-1].isalpha():continue
        if all(t.font.startswith('CMR') for t in name) and all(
                -.15*em<z.box.left-a.box.right<.12*em for a,z in zip(name,name[1:])):
            checked=checked[:m.start()]+' '*len(name)+checked[m.end():]
    if extended_families():
        # Permit an inline Roman function before its explicit argument.
        # A displaced limit under the function requires a separate parser.
        for m in re.finditer(r'(?:min|max|inf|sup)(?=[({\[])',letters):
            word=row[m.start():m.end()]
            _check(all(t.font.startswith('CMR') for t in word))
            _check(not any(word[0].box.left<=u.box.x<word[-1].box.right for u in sub))
            checked=checked[:m.start()]+' '*len(word)+checked[m.end():]
    _check(not re.search('[A-Za-z]{5,}|max|min|arg|lim|sup|inf',checked))
    brackets=[]
    for v in letters:
        if v in _OPEN:brackets.append(_OPEN[v])
        elif v in _OPEN.values():_check(brackets and v==brackets.pop())
    _check(not brackets and letters.count('∥')%2==0)
    parts=[]
    for i,t in enumerate(row):
        stop=row[i+1].box.left if i+1<len(row) else t.box.right+4*em
        if i:_check(-.27*em<=t.box.left-row[i-1].box.right<4.5*em)
        pending=[u for u in sub if u.box.left>=t.box.right-.19*em and u.box.x<stop]
        r=glyph(t,size)
        if id(t) in owned:
            mark={'ˆ':'̂','¯':'̅','˜':'̃'}[owned[id(t)]]
            r=node('acc',node('accPr',node('chr',val=mark)),node('e',r))
        if pending:
            _check(t.text.isalnum() or t.text in ')]}⟩∥∆∇')
            _check(min(x.box.left for x in pending)<t.box.right+.62*em)
            largest=max(x.size for x in pending)
            roots=[x for x in pending if x.size>=.91*largest]
            _check(all(.095*em<abs(x.baseline-base)<.84*em for x in roots))
            lo=[x for x in roots if x.baseline>base];hi=[x for x in roots if x.baseline<base]
            # Ambiguous grandchild ownership is never resolved by guessing.
            if len(roots)<len(pending):
                _check(not (lo and hi))
                if lo:lo=pending
                else:hi=pending
            args=[node('e',r)]
            if lo:args.append(node('sub',*sequence(lo,size,depth+1)))
            if hi:args.append(node('sup',*sequence(hi,size,depth+1)))
            r=node('sSubSup' if lo and hi else 'sSub' if lo else 'sSup',*args)
            sub=[u for u in sub if u not in pending]
        parts.append(r)
    _check(not sub)
    return parts


def summation(tokens,base,size):
    """Parse one summand only if its limits are separately anchored."""
    operators=[t for t in tokens if t.text=='∑']
    _check(len(operators)==1)
    op=operators[0]
    _check(.65*size<base-op.baseline<1.35*size)
    a,b=op.box.left-.14*size,op.box.right+.14*size
    before=[t for t in tokens if t.box.x<a]
    after=[t for t in tokens if t.box.x>b]
    bounds=[t for t in tokens if t is not op and a<=t.box.x<=b]
    _check(before and after and bounds)
    _check(all(.7*size<abs(t.baseline-base)<1.6*size and t.size<=.88*size for t in bounds))
    low=[t for t in bounds if t.baseline>base]
    high=[t for t in bounds if t.baseline<base]
    _check(low and high)
    _check(any(t.text in '=≤≥' and abs(t.baseline-base)<.1*size for t in before))
    depth=0
    for t in sorted(after,key=lambda t:t.box.left):
        if t.size<.91*size:continue
        if t.text in _OPEN:depth+=1
        elif t.text in _OPEN.values():depth-=1
        elif not depth:_check(t.text not in '=≤≥+−-')
    punct=[]
    if after[-1].text in ',.;' and abs(after[-1].baseline-base)<.1*size:
        punct=[glyph(after.pop(),size)]
    pr=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
    body=node('nary',pr,node('sub',*sequence(low,size)),node('sup',*sequence(high,size)),
              node('e',*sequence(after,size,base=base,em=size)))
    return [*sequence(before,size,base=base,em=size),body,*punct]


def lower_limit(tokens,base,s):
    """Recover one upright min/max operator over a unique centered condition."""
    row=[t for t in tokens if abs(t.baseline-base)<s*.11 and t.size>=s*.91]
    from .math_limits import enabled as limits_enabled
    operators='argmin|argmax|min|max|sup|inf' if limits_enabled() else 'min|max|sup|inf'
    words=list(re.finditer(operators,''.join(t.text for t in row)))
    _check(len(words)==1)
    op=row[words[0].start():words[0].end()]
    _check(all(t.font.startswith('CMR')for t in op))
    center=(op[0].box.left+op[-1].box.right)*.5
    lower=[t for t in tokens if .46*s<t.baseline-base<s*.92 and abs(t.box.x-center)<2.6*s]
    _check(lower and all(t.size<.9*s for t in lower))
    _check(abs(center-(lower[0].box.left+lower[-1].box.right)*.5)<.28*s)
    _check(any(t.text in '∈⊆⊂=≤≥'for t in lower))
    first=min(op[0].box.left,lower[0].box.left)
    last=max(op[-1].box.right,lower[-1].box.right)
    before=[t for t in tokens if t.box.x<first]
    after=[t for t in tokens if t.box.x>last]
    _check(len(before)+len(after)+len(op)+len(lower)==len(tokens))
    _check(any(t.text in '=≤≥−+'for t in before))
    lim=node('limLow',node('e',*[glyph(t,s)for t in op]),node('lim',*sequence(lower,s)))
    start=sequence(before,s,base=base,em=s)
    tail=sequence(after,s,base=base,em=s) if after else []
    return [*start,lim,*tail]


def compound_sum(tokens,base,s):
    """Disjoint summation signs with complete limits and explicit boundaries."""
    operators=[t for t in tokens if t.text=='∑']
    _check(len(operators)==2)
    first,second=operators
    _check(first.box.right+s<second.box.left and abs(first.baseline-second.baseline)<.12*s)
    preceding=[t for t in tokens if t.box.x<first.box.left-.14*s]
    _check(preceding and preceding[-1].text in '=≤≥')
    parts=sequence(preceding,s,base=base,em=s)
    for j,op in enumerate(operators):
        a,b=op.box.left-.14*s,op.box.right+.14*s
        mark=[t for t in tokens if t is not op and a<=t.box.x<=b]
        _check(mark and all(.7*s<abs(t.baseline-base)<1.6*s and t.size<=.88*s for t in mark))
        low=[t for t in mark if t.baseline>base]
        high=[t for t in mark if t.baseline<base]
        _check(low and high and any(t.text=='='for t in low))
        right=[t for t in tokens if t.box.x>b and (j or t.box.x<second.box.left-.14*s)]
        _check(right)
        end=len(right)
        if not j:
            depth=0;split=[]
            for i,t in enumerate(right):
                if t.size<.91*s:continue
                if t.text in _OPEN:depth+=1
                elif t.text in _OPEN.values():depth-=1
                elif not depth and t.text in '=≤≥':split.append(i)
            _check(not depth and len(split)<=1)
            if split:end=split[0]
            else:
                where=[i for i,t in enumerate(right)if t.text in '−+' and abs(t.baseline-base)<.1*s]
                _check(len(where)==1)
                end=where[0]
        elif right[-1].text in '.,;':end-=1
        body=sequence(right[:end],s,base=base,em=s)
        pr=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
        parts.append(node('nary',pr,node('sub',*sequence(low,s)),node('sup',*sequence(high,s)),node('e',*body)))
        link=right[end:]
        if not j:
            if len(link)==1 and link[0].text in '=≤≥':parts.append(glyph(link[0],s))
            else:parts.extend(lower_limit(link,base,s))
        elif link:parts.append(glyph(link[0],s))
    return parts


def delimiters(group,base,size):
    """Replace a pair of rigid TeX display delimiters only on the same baseline."""
    codes={'(cid:0)':'(','(cid:1)':')','(cid:2)':'[','(cid:3)':']','(cid:8)':'{','(cid:9)':'}'}
    stack=[]
    result=[]
    for t in sorted(group,key=lambda token:token.box.left):
        if re.fullmatch(r'CMEX\d+',t.font) and t.text in codes:
            ch=codes[t.text]
            _check(.91*size<t.size<1.1*size and .53*size<base-t.baseline<1.25*size)
            if ch in _OPEN:stack.append((t,_OPEN[ch]))
            else:
                _check(stack)
                other,close=stack.pop()
                _check(close==ch and other.font==t.font and abs(t.baseline-other.baseline)<.06*size)
                _check(t.box.left>other.box.right+.15*size)
            t=replace(t,text=ch,font='CMR10',baseline=base)
        result.append(t)
    _check(not stack)
    return result


def fallback(group,base,size,rules):
    """Preserve the complete symbol inventory and every supported fraction."""
    from .math_columns import canonical
    _check(5<=len(group)<=100 and len(rules)<=3)
    _check(all(t.baseline is not None and not t.rotated and t.confidence is None for t in group))
    raw=canonical(group)
    if extended_families():raw=delimiters(raw,base,size)
    tokens=[decode(t) for t in raw]
    _check(any(t.font.startswith(('CMMI','CMSY')) for t in tokens))
    parts=[];pending=tokens
    if any(t.text=='∑'for t in tokens):
        _check(not rules)
        parts=(compound_sum if sum(t.text=='∑'for t in tokens)==2 else summation)(tokens,base,size)
        pending=[]
    elif not rules and re.search(r'min|max|sup|inf',''.join(t.text for t in tokens if abs(t.baseline-base)<.11*size)) and any(
            t.text in '⊆⊂∈'and t.baseline-base>.45*size for t in tokens):
        parts=lower_limit(tokens,base,size)
        pending=[]
    stop=-1
    for a,z,y in sorted(rules):
        _check(stop<a<z and .12*size<base-y<.5*size)
        before=[t for t in pending if t.box.x<a]
        span=[t for t in pending if a<=t.box.x<=z]
        _check(span and all(t.box.left>=a-.12*size and t.box.right<=z+.12*size for t in span))
        if before:parts.extend(sequence(before,size,base=base,em=size))
        top=[t for t in span if t.baseline<y]
        bottom=[t for t in span if t.baseline>y]
        _check(top and bottom and max(t.baseline for t in top)<y-.04*size and min(t.baseline for t in bottom)>y+.04*size)
        parts.append(node('f',node('num',*sequence(top,size)),node('den',*sequence(bottom,size))))
        pending=[t for t in pending if t.box.x>z]
        stop=z
    if pending:parts.extend(sequence(pending,size,base=base,em=size))
    tree=node('oMath',*parts)
    actual=Counter(c for r in tree.iter(qn('m:t')) for c in r.text)
    for op in tree.iter(qn('m:nary')):actual['∑']+=1
    for att in tree.iter(qn('m:accPr')):
        actual[{'̂':'ˆ','̅':'¯','̃':'˜'}[att[0].get(qn('m:val'))]]+=1
    _check(Counter(t.text for t in tokens)==actual)
    _check(any(t.tag in {qn('m:sSub'),qn('m:sSup'),qn('m:sSubSup'),qn('m:f'),qn('m:nary'),qn('m:acc'),qn('m:limLow')} for t in tree.iter()))
    return ET.tostring(tree)
