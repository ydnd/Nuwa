"""Resolve a partial-width formula zone or a verified two-line TeX display."""
from collections import Counter
from dataclasses import replace
from statistics import median
from lxml import etree as ET
from docx.oxml.ns import qn
from .math15 import node,symbol
from .model import Line
from . import math_syntax as syntax

def enabled():
    return True

def lower_columns(page):
    """Recover a sustained lower gutter beneath a full-width heading or table."""
    from .columns import detect
    lines=page.lines
    if (not enabled() or page.rotation or page.tables or page.labels or len(lines)<36
            or page.mode not in ('text','mixed') or page.fields):return
    if not any(t.text=='(cid:88)' and t.font=='CMEX10' for l in lines for t in l.tokens):return
    gaps=[]
    for i in range(1,len(lines)-23):
        line=lines[i]
        space=line.box.top-max(l.box.bottom for l in lines[:i])
        if (.10*page.height<line.box.top<.55*page.height and space>max(4,.65*line.size)
                and any(l.box.w>.66*page.width for l in lines[:i])):
            gaps.append((space,i))
    for _,start in sorted(gaps,reverse=True)[:5]:
        r=detect(replace(page,lines=lines[start:]))
        if not r or r['first']!=0 or r['columns']!=2 or abs(r['cuts'][0]-.5*page.width)>.06*page.width:continue
        if len(lines)-start-r['end']>4:continue
        if not any(t.text=='(cid:88)' and t.font=='CMEX10'for l in lines[start:start+r['end']] for t in l.tokens):continue
        return dict(r,first=start,end=start+r['end'],lower_band=True)

def norm_display(group,base,size):
    """Match paired Latin Modern extensible norm fences in a numbered display."""
    import re
    from .tex_display import _check
    families={'LMRoman':'CMR','LMMathSymbols':'CMSY','LMMathItalic':'CMMI'}
    bars=[t for t in group if t.font=='LMMathExtension10' and t.text=='(cid:13)']
    _check(len(bars)==4 and enabled() and all(not t.rotated for t in group))
    pieces=sorted(bars,key=lambda t:(t.box.left,t.baseline))
    output=[]
    for start in (0,2):
        a,b=sorted(pieces[start:start+2],key=lambda t:t.baseline)
        _check(abs(a.box.left-b.box.left)<.025*size and .49*size<a.box.w<.62*size)
        _check(abs(a.box.w-b.box.w)<.025*size and max(abs(x.size-size)for x in [a,b])<.04*size)
        _check(.55*size<b.baseline-a.baseline<.65*size and .2*size<base-b.baseline<.30*size)
        output.append(replace(a,box=a.box.union(b.box),baseline=base,text='∥',font='CMSY10'))
    x,z=[t.box.x for t in output]
    _check(z-x>1.5*size and not any(x<t.box.x<z and t.text in ('=','≤','≥') for t in group))
    for t in group:
        if t in bars:continue
        m=re.fullmatch(r'(LMRoman|LMMathSymbols|LMMathItalic)([0-9]+)',t.font)
        _check(m and len(t.text)==1 and t.text!='∥')
        output.append(replace(t,font=families[m[1]]+m[2]))
    return syntax.fallback(sorted(output,key=lambda t:t.box.left),base,size,[])


def deep_index(group,size,depth):
    """TeX stops reducing the font at scriptscript size. Require a distinct shift."""
    if not enabled() or depth!=2 or len(group)!=2:return
    a,b=sorted(group,key=lambda t:t.box.left)
    if (not all(t.text.isalnum() and t.font.startswith(('CMMI','CMR'))for t in group)
         or abs(a.size-b.size)>.025*a.size or not .35*size<=a.size<=.6*size
         or not -.12*a.size<b.box.left-a.box.right<.2*a.size
         or not .22*a.size<abs(b.baseline-a.baseline)<.52*a.size):return
    lower=b.baseline>a.baseline
    return [node('sSub'if lower else 'sSup',node('e',syntax.glyph(a,size)),
                 node('sub'if lower else 'sup',syntax.glyph(b,size)))]


def header_math(page,pg,layout):
    """Run the existing inline recovery on the full-width prefix only."""
    if not layout.get('lower_band') or not page.equation_columns:return
    from .math15 import inline
    from .native14 import space_latin
    n=layout['first']
    header=replace(page,lines=page.lines[:n],regions=[],warnings=[],equation_columns=None)
    inline(header,pg)
    space_latin(header)
    page.lines=header.lines+page.lines[n:]
    layout['first']=len(header.lines)
    layout['end']+=len(header.lines)-n
    page.regions.extend(header.regions)
    page.warnings.extend(header.warnings)
    # Inline roots may also occur in either column. Exclude the recovered
    # display and its opposite column when matching radical rules.
    for i,lines in enumerate(page.equation_columns):
        part=replace(page,lines=lines,regions=[],warnings=[],equation_columns=None)
        inline(part,pg)
        if part.regions:
            space_latin(part)
            page.equation_columns[i]=part.lines
            page.regions.extend(part.regions)
            page.warnings.extend(part.warnings)

def linked(lines):
    """Match open and close extensible braces across two well separated baselines."""
    if not enabled():return lines,[]
    pool=[t for l in lines if not l.equation for t in l.tokens if t.text.strip()]
    if any(t.baseline is None or t.confidence is not None or t.inline_math or t.rotated for t in pool):return lines,[]
    opens=[t for t in pool if t.text=='(cid:8)' and t.font.startswith('CMEX')]
    closes=[t for t in pool if t.text=='(cid:9)' and t.font.startswith('CMEX')]
    if len(opens)!=1 or len(closes)!=1:return lines,[]
    op=opens[0];cl=closes[0];s=op.size
    if op.font!=cl.font or not (7<s<15 and 1.48*s<cl.baseline-op.baseline<2.5*s and cl.box.left-op.box.right>6*s):return lines,[]
    eq=[t for t in pool if t.text=='='and t.font.startswith('CMR') and t.box.right<op.box.left
        and .68*s<t.baseline-op.baseline<1.01*s]
    if len(eq)!=1:return lines,[]
    top=eq[0].baseline;bottom=top+(cl.baseline-op.baseline)
    first=sorted([t for t in pool if abs(t.baseline-top)<.72*s and t is not op and t is not cl],key=lambda t:t.box.left)
    last=sorted([t for t in pool if abs(t.baseline-bottom)<.72*s and t is not cl and t is not op],key=lambda t:t.box.left)
    if not 6<=len(first)<95 or not 6<=len(last)<95 or first[-1].text!=':':return lines,[]
    if min(t.box.left for t in last)<op.box.left-s*.35:return lines,[]
    members={id(t)for t in first+last+[op,cl]}
    hits=[l for l in lines if any(id(t) in members for t in l.tokens)]
    if any(t.text.strip() and id(t)not in members for l in hits for t in l.tokens):return lines,[]
    if any(id(t)not in members and top-.52*s<t.baseline<bottom+.6*s for t in pool):return lines,[]
    if not any(t.text=='∈'for t in last):return lines,[]
    rows=[];source=[]
    try:
        for group,mark,b,sign in [(first,op,top,'{'),(last,cl,bottom,'}')]:
            prior=[syntax.decode(t)for t in group if t.box.x<mark.box.x]
            after=[syntax.decode(t)for t in group if t.box.x>=mark.box.x]
            left=syntax.sequence(prior,s,base=b,em=s)
            right=syntax.sequence(after,s,base=b,em=s)if after else []
            source.extend(t.text for t in prior+after);source.append(sign)
            rows.append(node('e',*left,symbol(sign,s),*right))
    except (ValueError,IndexError,ZeroDivisionError):return lines,[]
    tree=node('oMath',node('eqArr',node('eqArrPr',node('baseJc',val='center')),*rows))
    actual=Counter(ch for t in tree.iter(qn('m:t'))for ch in t.text)
    for att in tree.iter(qn('m:accPr')):
        actual[{'̂':'ˆ','̅':'¯','̃':'˜'}[att[0].get(qn('m:val'))]]+=1
    if actual!=Counter(source):return lines,[]
    bounds=hits[0].box
    for l in hits:bounds=bounds.union(l.box)
    if any(l not in hits and bounds.overlap(l.box)>.03 for l in lines):return lines,[]
    display=Line(bounds,[*first,op,*last,cl],equation=ET.tostring(tree))
    return [l for l in lines if l not in hits],[display]
