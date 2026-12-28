"""Recognize isolated mathematical displays within a confirmed newspaper column."""
from collections import Counter
from dataclasses import replace
import re
from lxml import etree as ET
from docx.oxml.ns import qn
from .math15 import node,linear
from .model import Box,Line
from .tex_display import _check,_expression
from . import math_syntax


def segment(tokens,base,size):
    # A constraint printed beneath min or max is a single limit. Sorting
    # only by x would create bogus subscripts on the m and the i.
    body=''.join(t.text for t in tokens if abs(t.baseline-base)<.12*size)
    if 'min' in body or 'max' in body:
        expr=_expression(tokens,base,size)
        _check(any(e.tag==qn('m:limLow') for e in expr))
        return expr
    return linear(tokens,base,size,[])


def structure(tokens,base,size,bars):
    ordered=sorted(tokens,key=lambda t:t.box.left)
    _check(5<=len(ordered)<=105)
    _check(all(len(t.text)==1 and (t.text.isalnum() or t.text in '−-+=,.:()[]{}|∗/×≤≥∈∇∥⟨⟩→∞±⋅·≔')
               and t.font.startswith(('CMR','CMMI','CMSY')) and t.baseline is not None
               and not t.rotated and t.confidence is None for t in ordered))
    _check(any(t.font.startswith(('CMMI','CMSY')) for t in ordered))
    _check(not re.search('[A-Za-z]{5,}',''.join(t.text for t in ordered)))
    rules=sorted(bars)
    _check(len(rules)<=3 and all(x[1]<y[0] for x,y in zip(rules,rules[1:])))
    items=[]
    pending=ordered
    for left,right,y in rules:
        _check(.10*size<base-y<.50*size)
        before=[t for t in pending if t.box.x<left]
        inside=[t for t in pending if left<=t.box.x<=right]
        _check(inside and all(t.box.left>=left-.1*size and t.box.right<=right+.1*size for t in inside))
        _check(any(t.baseline<y-.15*size for t in inside) and any(t.baseline>base+.25*size for t in inside))
        if before:items.extend(segment(before,base,size))
        items.extend(linear(inside,base,size,[(left,right,y)]))
        pending=[t for t in pending if t.box.x>right]
    if pending:items.extend(segment(pending,base,size))
    tree=node('oMath',*items)
    source=Counter(t.text for t in ordered)
    result=Counter(c for r in tree.iter(qn('m:t')) for c in r.text)
    _check(source==result)
    _check(any(next(tree.iter(qn('m:'+s)),None) is not None for s in ('sSub','sSup','sSubSup','f','limLow')))
    return ET.tostring(tree)


def bounded(group,base,s,bars):
    """A normalized sum followed by a relation and a second fraction."""
    from .stacked_math import atoms,row,value
    _check(len(bars)==2 and all(.1*s<base-y<.45*s for _,_,y in bars))
    first,last=sorted(bars)
    ops=[t for t in group if value(t)=='∑']
    _check(len(ops)==1)
    op=ops[0]
    _check(0<op.box.left-first[1]<s and .65*s<base-op.baseline<1.35*s)
    relations=[t for t in group if t.text in ('≤','≥','=') and abs(t.baseline-base)<.1*s]
    _check(len(relations)==1)
    rel=relations[0]
    _check(op.box.right+s<rel.box.left and 0<last[0]-rel.box.right<s)
    def fraction(rule):
        a,z,y=rule
        inside=[t for t in group if a<=t.box.x<=z]
        _check(inside and all(a-.12*s<t.box.left and t.box.right<z+.12*s for t in inside))
        def sequence(part):
            anchors=[t.baseline for t in part if t.size>=s*.9]
            _check(anchors and max(anchors)-min(anchors)<s*.1)
            return atoms(part,anchors[0],s)
        num=sequence([t for t in inside if t.baseline<y])
        den=sequence([t for t in inside if t.baseline>y])
        return node('f',node('num',*num),node('den',*den))
    limits=[t for t in group if first[1]<t.box.x<=op.box.right+.06*s and t is not op]
    _check(all(t.size<.9*s and .74*s<abs(t.baseline-base)<1.5*s for t in limits))
    lo=row([t for t in limits if t.baseline>base],s)
    hi=row([t for t in limits if t.baseline<base],s)
    expr=atoms([t for t in group if op.box.right+.06*s<t.box.x<rel.box.left],base,s)
    pr=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
    total=node('nary',pr,node('sub',*lo),node('sup',*hi),node('e',*expr))
    tree=node('oMath',fraction(first),total,*row([rel],s),fraction(last))
    out=Counter(c for el in tree.iter(qn('m:t')) for c in el.text)
    out['∑']+=1
    _check(out==Counter(value(t) for t in group))
    return ET.tostring(tree)


def canonical(group):
    """Resolve only font-specific TeX codes. A slash must visibly overprint its relation."""
    values={'(cid:107)':'∥','(cid:62)':'⊤','(cid:48)':'′'}
    output=[];removed=set()
    for t in group:
        if id(t) in removed:continue
        if t.font.startswith('CMSY') and t.text=='(cid:54)':
            candidates=[u for u in group if u.text=='=' and abs(u.baseline-t.baseline)<.11*t.size
                        and (abs(u.box.x-t.box.x)<.3*t.size or
                             (math_syntax.enabled() and 0<=t.box.w<.03*t.size and
                              u.font.startswith('CMR') and abs(u.size-t.size)<.1*t.size and
                              abs(u.box.left-t.box.left)<.05*t.size))]
            _check(len(candidates)==1)
            u=candidates[0]
            removed.add(id(u))
            output=[v for v in output if v is not u]
            t=replace(t,text='≠',box=u.box if math_syntax.enabled() and t.box.w<.03*t.size else t.box)
        if t.font.startswith('CMSY') and t.text in values:
            t=replace(t,text=values[t.text])
        output.append(t)
    return output


def styled_tree(group,base,s,bars):
    from .stacked_math import atoms,value,row
    main=sorted(group,key=lambda t:t.box.left)
    _check(not bars and 5<=len(main)<=100 and all(t.font.startswith(
        ('CMMI','CMSS','CMR','CMSY','CMBX','MSBM','CMEX')) for t in main))
    body=''.join(value(t) for t in main if abs(t.baseline-base)<.11*s)
    _check(not re.search('[A-Za-z]{5,}',body) and not any(k in body for k in ('max','min','sup','inf')))
    ops=[t for t in main if value(t)=='∑']
    if not ops:
        parts=atoms(main,base,s)
    else:
        _check(len(ops)==1)
        op=ops[0]
        _check(.65*s<base-op.baseline<1.35*s)
        limits=[v for v in main if v is not op and op.box.left-.15*s<=v.box.x<=op.box.right+.15*s]
        _check(all(v.size<.9*s and .7*s<abs(v.baseline-base)<1.6*s for v in limits))
        lower=row([v for v in limits if v.baseline>base],s)
        upper=row([v for v in limits if v.baseline<base],s)
        before=[v for v in main if v.box.x<op.box.left-.15*s]
        after=[v for v in main if v.box.x>op.box.right+.15*s]
        _check(before and value(before[-1]) in ('=','≤','≥') and after)
        _check(not any(value(t) in '=+−≤≥' and abs(t.baseline-base)<.11*s for t in after))
        parts=atoms(before,base,s)
        pr=node('naryPr',node('chr',val='∑'),node('limLoc',val='undOvr'),node('grow',val=0))
        parts.append(node('nary',pr,node('sub',*lower),node('sup',*upper),node('e',*atoms(after,base,s))))
    tree=node('oMath',*parts)
    result=Counter(c for r in tree.iter(qn('m:t')) for c in r.text)
    result['∑']+=len(ops)
    result['̂']+=len(list(tree.iter(qn('m:acc'))))
    _check(Counter(value(t) for t in group)==result)
    _check(any(el.tag in {qn('m:'+k) for k in ('sSub','sSup','sSubSup','nary','acc')} for el in tree.iter())
           or '≠' in result)
    return ET.tostring(tree)


def recover(lines,pg):
    pool=[t for l in lines for t in l.tokens if t.text.strip()]
    if (len(pool)<40 or any(t.baseline is None or t.inline_math or t.field_fill or t.confidence is not None
                            for t in pool)):return lines,[]
    from . import math_limits
    anchors=[t for t in pool if (t.text in ('=','≤','≥','≈','∈') or
             math_limits.enabled() and t.text=='←') and 7<=t.size<=14 and
             (t.font.startswith(('CMR','CMSY','LMRoman','LMMathSymbols')) or
              math_limits.enabled() and t.font.startswith('MnSymbol') and t.size>8)]
    if not anchors or len(anchors)>80:return lines,[]
    left=min(t.box.left for t in pool);right=max(t.box.right for t in pool)
    rules=[(l['x0'],l['x1'],l['top']) for l in pg.lines+pg.rects if l['height']<.85
           and l['width']>3 and left-2<=l['x0']<l['x1']<=right+2]
    found=[]
    consumed=set()
    for eq in anchors:
        if id(eq) in consumed:continue
        s,b=eq.size,eq.baseline
        bars=[r for r in rules if abs(r[2]-(b-.25*s))<s*.17]
        has_sum=any(t.font=='CMEX10' and t.text=='(cid:88)' and .65*s<b-t.baseline<1.35*s
                    for t in pool)
        lm=eq.font.startswith('LM')
        mn=eq.font.startswith('MnSymbol')
        if mn and not bars:continue
        extent=1.54 if has_sum else 1.21 if bars else .95 if lm or math_limits.has_limit(pool,b,s) else .82
        line=sorted([t for t in pool if abs(t.baseline-b)<s*extent],key=lambda t:t.box.left)
        if len(line)<5 or any(id(t) in consumed for t in line):continue
        tail=re.search(r'\(\d{1,3}\)$',''.join(t.text for t in line))
        marker=''
        main=line
        if tail:
            cut=len(line)-len(tail[0])
            if cut>3 and line[cut].box.left-line[cut-1].box.right>s:
                marker=tail[0];main=line[:cut]
        if len(main)<5:continue
        x=min(t.box.left for t in main);z=max(t.box.right for t in main)
        asymmetric=(min(x-left,right-z)<.68*s or abs((x+z)-(left+right))>4*s
                    or not marker and min(x-left,right-z)<1.25*s)
        if asymmetric and not math_syntax.aligned(eq,pool,x,z,left,right):continue
        if any(extent*s<=abs(t.baseline-b)<s*(1.33 if bars else 1.06)
               and x<=t.box.x<=z for t in pool):continue
        if lm and (not marker or bars or has_sum or asymmetric):continue
        if mn and asymmetric:continue
        try:
            if asymmetric or lm or mn:raise ValueError('specialized display needs stricter parsing')
            parsed=canonical(main)
            if has_sum and bars:
                xml=bounded(parsed,b,s,bars)
            elif has_sum or any(t.font.startswith(('CMBX','CMSS','MSBM')) or t.text=='≠' for t in parsed):
                xml=styled_tree(parsed,b,s,bars)
            else:xml=structure(parsed,b,s,bars)
        except (ValueError,IndexError,ZeroDivisionError):
            if not math_syntax.enabled():continue
            from .math_bands import norm_display
            try:
                if mn:xml=math_limits.scaled_sum(main,b,s,bars)
                elif lm:xml=norm_display(main,b,s)
                else:xml=math_syntax.fallback(main,b,s,bars)
            except (ValueError,IndexError,ZeroDivisionError):continue
        box=Box(x,min(t.box.top for t in main),z,max(t.box.bottom for t in main))
        if any(box.overlap(l.box)>0 for l in found):continue
        members=set(map(id,line))
        if any(any(id(t) in members for t in l.tokens) and any(t.text.strip() and id(t) not in members
                for t in l.tokens) for l in lines):continue
        # Use a separate display in the column, never consume the opposite column.
        found.append(Line(box,main,equation=xml,label=marker,label_right=line[-1].box.right))
        consumed.update(map(id,line))
    if not found:return lines,[]
    rest=[l for l in lines if not any(id(t) in consumed for t in l.tokens)]
    return sorted(rest+found,key=lambda l:l.box.top),found


def readable_symbols(lines):
    """Keep supported TeX delimiters readable in adjacent non-OMML rows."""
    for line in lines:
        if line.equation:continue
        for index,t in enumerate(line.tokens):
            if (not t.text.startswith('(cid:') or t.inline_math or t.field_fill or t.rotated
                    or t.confidence is not None or t.baseline is None):continue
            try:resolved=math_syntax.decode(t)
            except ValueError:continue
            if resolved.text in '∥⟨⟩ℓ′⊤⋆':
                line.tokens[index]=replace(resolved,font='Cambria Math',measured_advance=t.box.w)


def wide(page,pg):
    """Apply the bounded column grammar to remaining centered single-column rows.

    The first-pass equations and their numbering cannot be consumed again.
    A new tree must have space for its full source extent, with no overlap
    against a neighboring paragraph or a previously recognized expression.
    """
    if (not math_syntax.wide_displays() or page.tables or page.labels or page.fields or
            page.rotation or pg.rotation or any(pg.cropbox[:2]) or page.mode!='text'
            or len(page.lines)>190 or any(l.rtl for l in page.lines)):return
    lines=[l for l in page.lines if not l.equation]
    prior=[l for l in page.lines if l.equation]
    if not any(t.font.startswith('CMMI')for l in lines for t in l.tokens):return
    candidates,found=recover(lines,pg)
    if not found:return
    others=[l for l in candidates+prior if not any(l is hit for hit in found)]
    for hit in found:
        if (hit.box.left<page.width*.14 or hit.box.right>page.width*.9 or
                any(hit.box.overlap(o.box)>.04 for o in others) or
                any(t.font.startswith('Nimbus') and t.text.isalpha() for t in hit.tokens)):
            return
    for line in found:
        page.regions.append(dict(type='editable-math',method='wide-baseline',
                                 bbox=list(line.box),label=line.label))
    page.lines=sorted(candidates+prior,key=lambda l:l.box.top)
    page.warnings.append('已重建独立公式，建议核对上下标和数学符号。')


def detect(page,pg,layout):
    from .columns import column_groups
    if (page.tables or page.labels or page.rotation or pg.rotation or any(pg.cropbox[:2])
            or layout.get('art') or layout.get('scan') or layout['columns']!=2):return
    groups=column_groups(page,layout)
    found=[]
    output=[]
    for col in groups:
        from .math_bands import linked
        remaining,linked_rows=linked(col)
        rows,hits=recover(remaining,pg)
        if linked_rows:
            rows=sorted(rows+linked_rows,key=lambda l:l.box.top)
            hits.extend(linked_rows)
        output.append(rows)
        found.extend(hits)
    if not found:return
    from .native14 import space_latin
    from types import SimpleNamespace
    for rows in output:
        readable_symbols(rows)
        space_latin(SimpleNamespace(lines=rows))
    page.equation_columns=output
    if layout.get('lower_band'):
        from .math_bands import header_math
        header_math(page,pg,layout)
    for l in found:
        page.regions.append(dict(type='editable-math',method='column-baseline',bbox=list(l.box),label=l.label))
    page.warnings.append('已按栏恢复独立公式，请核对上下标及公式编号。')


def fit_display(paragraph,line,offset):
    """Spend spare horizontal space within a column before reducing the font."""
    from docx.shared import Pt
    from .writer import tag
    root=ET.fromstring(line.equation)
    text=''.join(t.text or '' for t in root.iter(qn('m:t')))
    if (not line.label or len(text)<17 or not any(s in text for s in '∥∀∼∃')
            or line.label_right-line.box.right>line.size*10):return root,0
    fmt=paragraph.paragraph_format
    cell=paragraph._parent
    spare=max(0,cell.width.pt-line.label_right+offset-3) if getattr(cell,'width',None) else 0
    if fmt.left_indent:
        fmt.left_indent=Pt(max(0,fmt.left_indent.pt-min(fmt.left_indent.pt*.42,2.8*line.size)))
    props=paragraph._p.get_or_add_pPr()
    rpr=tag('rPr')
    rpr.append(tag('sz',val=max(16,round(line.size*1.8))))
    props.append(rpr)
    for el in root.iter(qn('w:sz')):
        n=int(el.get(qn('w:val')))
        if n>=18:el.set(qn('w:val'),str(n-1))
    return root,min(1.7*line.size,spare)


def emit(paragraph,line,offset):
    from docx.shared import Pt
    from docx.enum.text import WD_TAB_ALIGNMENT
    from .writer import spacer
    # Word may move a standalone oMath down by the paragraph's leading
    # space a second time. Account for that distance once in a spacer.
    fmt=paragraph.paragraph_format
    gap=fmt.space_before.pt if fmt.space_before else 0
    if gap>=1:
        spacer(paragraph.insert_paragraph_before(),gap)
        fmt.space_before=Pt(0)
    if (b'undOvr' in line.equation or b'eqArr' in line.equation) and not line.label:
        from docx.enum.text import WD_LINE_SPACING
        fmt.line_spacing_rule=WD_LINE_SPACING.AT_LEAST
        paragraph._p.append(node('oMathPara',node('oMathParaPr',node('jc',val='left')),
                                 ET.fromstring(line.equation)))
        return
    paragraph.add_run('\u200b').font.size=Pt(2)
    equation,adjust=fit_display(paragraph,line,offset)
    paragraph._p.append(equation)
    if line.label:
        fmt=paragraph.paragraph_format
        fmt.tab_stops.add_tab_stop(Pt(line.label_right-offset+adjust),WD_TAB_ALIGNMENT.RIGHT)
        paragraph.add_run('\t'+line.label).font.size=Pt(line.size)
