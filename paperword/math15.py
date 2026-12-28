"""Narrow, geometry-verified digital equations. Keep the source lines if structure is ambiguous."""
from statistics import median
from dataclasses import replace
from collections import Counter
import re
from lxml import etree as ET
from docx.oxml.ns import qn
from .model import Line,Box
from .geometry import as_lines

def node(key,*children,**attrs):
    el=ET.Element(qn('m:'+key))
    for k,v in attrs.items():el.set(qn('m:'+k),str(v))
    el.extend(children)
    return el

def symbol(text,size,normal=False):
    from .writer import tag
    r=node('r')
    if normal:r.append(node('rPr',node('nor')))
    props=tag('rPr')
    props.extend([tag('rFonts',ascii='Cambria Math',hAnsi='Cambria Math'),tag('sz',val=round(size*2))])
    r.append(props)
    t=node('t')
    t.text=text
    r.append(t)
    return r

def seq(chars,base,size,*,allow_root=False):
    # Script position is measured on the PDF baseline, not the glyph bounding box.
    chars=sorted(chars,key=lambda t:t.box.left)
    out=[]
    i=0
    while i<len(chars):
        c=chars[i]
        if i and c.box.left-chars[i-1].box.right>size*1.6:
            out.append(symbol('\u2003',size,True))
        if c.text=='√' and allow_root and not i and len(chars)>1:
            return [node('rad',node('radPr',node('degHide',val=1)),node('deg'),
                         node('e',*seq(chars[1:],base,size)))]
        if not re.fullmatch(r'[a-zA-Z0-9\u0370-\u03ff+\-−=*/×:;⊤∈^·,→⇒≤≥≈∞%.()\[\]∥|!∗′∇⊙±]',c.text):
            raise ValueError('unsupported glyph')
        delta=c.baseline-base
        if abs(delta)>size*.1 and c.size<size*.91:
            if not out or abs(delta)>.88*size:raise ValueError('unattached script')
            end=i+1
            while end<len(chars) and chars[end].size<size*.91 and abs(chars[end].baseline-base)>size*.1:end+=1
            if out[-1].tag!=qn('m:r'):raise ValueError('ambiguous combined scripts')
            subs=[t for t in chars[i:end] if t.baseline>base]
            sups=[t for t in chars[i:end] if t.baseline<base]
            children=[node('e',out.pop())]
            if subs:children.append(node('sub',*seq(subs,subs[0].baseline,subs[0].size)))
            if sups:
                sup=seq([t for t in sups if t.text!='⊤'],sups[0].baseline,sups[0].size) if sups[0].text!='⊤' else []
                if any(t.text=='⊤' for t in sups):
                    if sups[-1].text!='⊤' or sum(t.text=='⊤' for t in sups)!=1:raise ValueError('transpose')
                    sup.append(symbol('⊤',sups[-1].size))
                children.append(node('sup',*sup))
            out.append(node('sSubSup' if subs and sups else 'sSub' if subs else 'sSup',*children))
            i=end
            continue
        if abs(delta)>size*.19:raise ValueError('unparsed vertical arrangement')
        j=i+1
        if c.text.isascii() and c.text.isalpha() and not c.font.startswith(('CMMI','EUR')):
            while j<len(chars) and chars[j].text.isascii() and chars[j].text.isalpha() and chars[j].font==c.font and abs(chars[j].baseline-base)<.09*size:j+=1
        out.append(symbol(''.join(t.text for t in chars[i:j]),size,j-i>1))
        i=j
    if not out:raise ValueError('empty operand')
    return out

def linear(chars,base,size,rules):
    # Real PDF fraction bars must have a numerator and a denominator contained inside their span.
    if not rules:return seq(chars,base,size)
    if len(rules)!=1:raise ValueError('nested fractions')
    x1,x2,y=rules[0]
    members=[c for c in chars if x1-.6<c.box.x<x2+.6]
    up=[c for c in members if c.baseline<y]
    down=[c for c in members if c.baseline>=y]
    if not up or not down:raise ValueError('incomplete fraction')
    top=median(t.baseline for t in up if t.size>=max(x.size for x in up)*.95)
    bottom=median(t.baseline for t in down if t.size>=max(x.size for x in down)*.95 and t.text!='√')
    frac=node('f',node('num',*seq(up,top,size)),node('den',*seq(down,bottom,size,allow_root=True)))
    left=[t for t in chars if t.box.x<=x1-.6]
    right=[t for t in chars if t.box.x>=x2+.6]
    return (seq(left,base,size) if left else [])+[frac]+(seq(right,base,size) if right else [])

def matrix(chars,size):
    rows=[]
    for t in sorted(chars,key=lambda c:c.baseline):
        if not rows or abs(rows[-1][0].baseline-t.baseline)>.16*size:rows.append([])
        rows[-1].append(t)
    if not 2<=len(rows)<=6:raise ValueError('matrix shape')
    body=node('m')
    widths=[]
    centers=[]
    for row in rows:
        fields=[]
        for t in sorted(row,key=lambda c:c.box.left):
            if not fields or t.box.left-fields[-1][-1].box.right>.42*size:fields.append([])
            fields[-1].append(t)
        cols=[]
        mr=node('mr')
        for field in fields:
            v=''.join(t.text for t in field)
            if not re.fullmatch(r'[−-]?(?:\d+(?:\.\d+)?|[a-zA-Z])',v):raise ValueError('matrix value')
            cols.append((field[0].box.left+field[-1].box.right)/2)
            mr.append(node('e',symbol(v,size)))
        body.append(mr)
        centers.append(cols)
        widths.append(len(fields))
    if len(set(widths))!=1 or not 1<=widths[0]<=8:raise ValueError('matrix width')
    if any(max(col)-min(col)>.72*size for col in zip(*centers)):raise ValueError('unaligned')
    return node('d',node('dPr',node('begChr',val='['),node('endChr',val=']')),node('e',body))

def matrices(chars,base,size):
    left=sorted([c for c in chars if c.text=='\uf8ee'],key=lambda t:t.box.x)
    right=sorted([c for c in chars if c.text=='\uf8f9'],key=lambda t:t.box.x)
    if not left or len(left)!=len(right):raise ValueError('unclosed bracket')
    result=[]
    rest=chars[:]
    for a,b in zip(left,right):
        if a.box.x>=b.box.x:raise ValueError('bracket order')
        prior=[c for c in rest if c.box.x<a.box.x-1]
        if prior:result.extend(seq(prior,base,size))
        group=[c for c in rest if a.box.x-1<=c.box.x<=b.box.x+1]
        if any(sum(t.text==ch for t in group)!=1 for ch in '\uf8ee\uf8f9\uf8f0\uf8fb'):
            raise ValueError('invalid extenders')
        result.append(matrix([t for t in group if t.text not in '\uf8ee\uf8ef\uf8f0\uf8f9\uf8fa\uf8fb'],size))
        rest=[c for c in rest if c.box.x>b.box.x+1]
    if rest:result.extend(seq(rest,base,size))
    return result

def discover(page,pg):
    if page.rotation or page.mode not in ('text','mixed') or pg.rotation or any(pg.cropbox[:2]):return
    tokens=[t for l in page.lines for t in l.tokens]
    equals=[t for t in tokens if t.text in ('=','≈','≤','≥') and t.baseline is not None]
    if not equals or len(equals)>65:return
    done=set()
    found=[]
    for sign in equals:
        if id(sign) in done:continue
        base=sign.baseline
        size=sign.size
        if not 6<=size<=34:continue
        nearby=[t for t in tokens if t.baseline is not None and id(t) not in done and abs(t.baseline-base)<3.05*size]
        mat=any(t.text=='\uf8ee' and 1.7*size<base-t.baseline<3.05*size for t in nearby)
        group=[t for t in nearby if (mat and (-2.05*size<t.baseline-base<2.05*size or
                     (t.font.startswith('CMEX') and -.2*size<base-t.baseline<3.04*size))) or abs(t.baseline-base)<1.08*size]
        chars=sorted([t for t in group if t.text.strip()],key=lambda t:t.box.x)
        if (not 3<=len(chars)<=135 or min(t.box.left for t in chars)<.15*page.width or
            not any(t.font.startswith(('CM','EU','MS','Cambria Math','STIX','Math')) or t.text in ('√','∇') for t in chars)):
            continue
        text=''.join(t.text for t in chars)
        if re.search(r'[\u3400-\u9fff]',text):continue
        if sum(t.text.isalpha() and not t.font.startswith(('CM','EU','MS','STIX','Math','Cambria Math')) for t in chars)>2:continue
        if re.search(r'[a-zA-Z]{13}',text):continue
        chars=[replace(t,text='⊤') if t.font.startswith('CMSY') and t.text=='(cid:62)' else t for t in chars]
        label=''
        tail=re.search(r'\(\d{1,3}\)$',text)
        if tail and len(chars)>len(tail[0]) and chars[-len(tail[0])].box.left-chars[-len(tail[0])-1].box.right>size*2:
            label=tail[0]
            chars=chars[:-len(label)]
        if len(chars)<3 or max(t.box.right for t in chars)>.89*page.width:continue
        if not mat and (any(t.font.startswith('CMEX') and abs(t.baseline-base)<1.55*size for t in nearby)
                or sum(t.text=='=' for t in chars)>1 and (any(t.text=='⇒' for t in chars) or any(b.box.left-a.box.right>size*4 for a,b in zip(chars,chars[1:])))):
            continue
        lines=pg.lines+pg.rects
        rules=[(r['x0'],r['x1'],r['top']) for r in lines if r['width']>size*.47 and r['height']<1.2
               and abs(r['top']-(base-.25*size))<.1*size and chars[0].box.left-2<=r['x0']<r['x1']<=chars[-1].box.right+2]
        try:
            if mat and rules:continue
            items=matrices(chars,base,size) if mat else linear(chars,base,size,rules)
            math=node('oMath',*items)
            original=Counter(t.text for t in chars if t.text.isalnum())
            rebuilt=Counter(ch for t in math.iter(qn('m:t')) for ch in t.text if ch.isalnum())
            if original!=rebuilt:continue
        except (ValueError,IndexError):
            continue
        box=Box(min(t.box.left for t in chars),min(t.box.top for t in chars if not t.font.startswith('CMEX')),
                max(t.box.right for t in chars),max(t.box.bottom for t in chars))
        if not mat and any(t.text in ('[',']') and box.left<t.box.x<box.right and abs(t.baseline-base)<1.65*size and t not in chars for t in nearby):continue
        found.append(Line(box,chars,equation=ET.tostring(math),label=label))
        page.regions.append(dict(type='editable-math',bbox=list(box),label=label,
             matrices=sum(1 for _ in math.iter(qn('m:m'))),fractions=sum(1 for _ in math.iter(qn('m:f')))))
        done.update(map(id,group))
    if found:
        page.lines=sorted(as_lines([t for t in tokens if id(t) not in done])+found,key=lambda l:l.box.top)
        page.warnings.append(f'{len(found)} 处独立公式已转成 Word 公式，请核对符号、上下标与编号。其余区域仍按常规排版。')
    elif any(t.font.startswith(('CM','EU','STIX')) for t in tokens):
        page.warnings.append('未找到结构明确的独立公式，已保留普通文字排版，请对照原件。')

def inline(page,pg):
    """Map inline TeX roots and short fractions using their actual horizontal rules."""
    from .model import Token
    if page.mode not in ('text','mixed') or pg.rotation or page.rotation or any(pg.cropbox[:2]):return
    lines=[l for l in page.lines if not l.equation]
    tokens=[t for l in lines for t in l.tokens]
    if not any(t.text=='√' and t.baseline for t in tokens):return
    rules=[r for r in pg.lines if 3<r['width']<55 and r['height']<.7]
    if len(rules)>80:return
    used=set()
    replacements=[]
    for root in tokens:
        if root.text!='√' or not root.baseline or id(root) in used:continue
        s=root.size
        nearby=[r for r in rules if abs(r['x0']-root.box.right)<1.4 and abs(r['top']-root.baseline)<2]
        if len(nearby)!=1:continue
        bar=nearby[0]
        right=bar['x1']
        y=bar['top']
        operands=[t for t in tokens if t.baseline and t.text.strip() and bar['x0']-.4<=t.box.x<=right+.3 and .2*s<t.baseline-y<1.25*s]
        if not 1<=len(operands)<=5:continue
        if any(t.font.startswith('CMEX') or not t.font.startswith(('CM','EU','STIX','Math','Cambria Math')) for t in operands):continue
        frac=[r for r in rules if abs(r['x0']-root.box.left)<1.0 and 0<y-r['top']<s*.4 and abs(r['x1']-right)<1.2]
        top=[]
        parts=[root,*operands]
        try:
            arg=seq(operands,min(t.baseline for t in operands),s)
            value=node('rad',node('radPr',node('degHide',val=1)),node('deg'),node('e',*arg))
            if frac:
                top=[t for t in tokens if t.baseline and t.text.strip() and root.box.left<=t.box.x<=right and 0<frac[0]['top']-t.baseline<.8*s]
                if len(top)!=1 or not top[0].text.isalnum():continue
                parts.extend(top)
                value=node('f',node('num',symbol(top[0].text,s)),node('den',value))
        except ValueError:continue
        if any(id(t) in used for t in parts):continue
        peers=[t for t in tokens if t.baseline and t.text.strip() and abs(t.box.x-root.box.x)<70
               and not root.box.left-2<=t.box.x<=right+1 and abs(t.baseline-(y if frac else y+.75*s))<.67*s]
        if len(peers)<3:continue
        ref=min(peers,key=lambda t:abs(t.box.x-root.box.x))
        box=Box(root.box.left,ref.box.top,right,ref.box.bottom)
        replacements.append(Token(box,''.join(t.text for t in parts),ref.size,inline_math=ET.tostring(node('oMath',value))))
        used.update(map(id,parts))
        page.regions.append(dict(type='inline-math',bbox=list(box),fractions=int(bool(frac))))
    if replacements:
        found=[l for l in page.lines if l.equation]
        page.lines=sorted(as_lines([t for t in tokens if id(t) not in used]+replacements)+found,key=lambda l:l.box.top)
        page.warnings.append(f'{len(replacements)} 处行内数学结构已转为 Word 公式，注意检查上下边缘。')

def write(doc,line,cursor,width):
    from docx.shared import Pt
    from docx.enum.text import WD_TAB_ALIGNMENT
    p=doc.add_paragraph()
    fmt=p.paragraph_format
    fmt.left_indent=Pt(max(0,line.box.left))
    fmt.space_before=Pt(max(0,line.box.top-cursor-1))
    fmt.line_spacing=Pt(max(line.size*1.42,line.box.h+5))
    if not line.label and b'undOvr' in line.equation:
        # A display paragraph allows Word to keep the bounds above and below
        # the sum. An adjacent ordinary run forces the smaller inline form.
        from docx.enum.text import WD_LINE_SPACING
        from .writer import spacer
        gap=fmt.space_before.pt
        if gap>=1:
            spacer(p.insert_paragraph_before(),gap)
            fmt.space_before=Pt(0)
        fmt.line_spacing=Pt(max(line.size*1.4,line.box.h-2))
        fmt.line_spacing_rule=WD_LINE_SPACING.AT_LEAST
        p._p.append(node('oMathPara',node('oMathParaPr',node('jc',val='left')),
                         ET.fromstring(line.equation)))
        return max(cursor,line.box.top-1)+fmt.line_spacing.pt
    if b':nary' in line.equation:
        from docx.enum.text import WD_LINE_SPACING
        fmt.line_spacing_rule=WD_LINE_SPACING.AT_LEAST
        p.add_run().font.size=Pt(max(6,line.size*.90))
        fmt.left_indent=Pt(max(0,line.box.left-line.size*1.5))
    p.add_run('\u200b').font.size=Pt(2)
    p._p.append(ET.fromstring(line.equation))
    if line.label:
        fmt.tab_stops.add_tab_stop(Pt(line.label_right or width*.82),WD_TAB_ALIGNMENT.RIGHT)
        r=p.add_run('\t'+line.label)
        r.font.size=Pt(line.size)
    return max(cursor,line.box.top-1)+max(line.box.h+5,line.size*1.42)
