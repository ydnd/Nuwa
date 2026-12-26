"""Editable, page-sized OOXML sections with flowing tables and anchored artwork."""
from __future__ import annotations

from io import BytesIO
from copy import deepcopy
from functools import lru_cache
from dataclasses import replace
from itertools import groupby
from statistics import median
import re
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align, WD_LINE_SPACING, WD_UNDERLINE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from docx.table import _Cell

from .geometry import as_lines
from .model import Grid, Line


def tag(name, **attrs):
    return OxmlElement("w:"+name,attrs={qn("w:"+k):str(v) for k,v in attrs.items()})


def twips(pt):
    return round(pt*20)


def floating(p,pic,*,relative=False):
    b=pic.box
    shape=p.add_run().add_picture(BytesIO(pic.data),Pt(b.w),Pt(b.h))
    a=shape._inline
    if pic.kind in ('math-block','diagonal-watermark'):
        a.docPr.set('descr','独立公式原图' if pic.kind=='math-block' else '斜向水印')
    a.tag=qn("wp:anchor")
    if pic.kind=='signature-appearance':
        a.docPr.set('descr','PDF 签名的可见外观，数字签名请在原 PDF 中验证')
    for k,v in dict(simplePos=0,relativeHeight=251658240,behindDoc=int(pic.kind not in ("red-ink","detail","signature-appearance")),
                    locked=0,layoutInCell=0,allowOverlap=1,distT=0,distB=0,distL=0,distR=0).items():
        a.set(k,str(v))
    a.insert(0,OxmlElement("wp:simplePos",attrs={"x":"0","y":"0"}))
    for i,(axis,coord) in enumerate([("H",b.left),("V",b.top)],1):
        base=("column" if axis=="H" else "paragraph") if relative else "page"
        pos=OxmlElement("wp:position"+axis,attrs={"relativeFrom":base})
        off=OxmlElement("wp:posOffset")
        off.text=str(round(12700*coord))
        pos.append(off)
        a.insert(i,pos)
    a.insert(a.index(a.find(qn("wp:docPr"))),OxmlElement("wp:wrapNone"))


@lru_cache(maxsize=1024)
def run_properties(font,bold,color,highlight,half_points,scale):
    """Cache only detached formatting, never text or an actual document node."""
    run=Run(OxmlElement("w:r"),None)
    run.font.name=font if font.isascii() else "Times New Roman"
    pr=run._r.get_or_add_rPr()
    locale={"Meiryo":"ja-JP","MS PGothic":"ja-JP","Malgun Gothic":"ko-KR"}.get(font)
    pr.rFonts.set(qn("w:eastAsia"),font if locale or not font.isascii() else "宋体")
    if locale:
        pr.append(tag("lang",eastAsia=locale,val=locale))
    run.bold=bold
    if color!="000000":
        run.font.color.rgb=RGBColor.from_string(color)
    if scale!=100:
        pr.append(tag("w",val=scale))
    run.font.size=Pt(half_points/2)
    if highlight:
        pr.append(tag("shd",val="clear",fill=highlight))
    return pr


def styled(run,t,size,scale=100):
    pr=run_properties(t.font,t.bold,t.color,t.highlight,max(4,min(800,round(2*size))),scale)
    run._r.insert(0,deepcopy(pr))


def width(t):
    if t.font=='SimSun':
        return t.size*sum(.5 if ord(ch)<128 else 1 for ch in t.text)
    return t.size*sum(.28 if c in " .,il:;!'|" else .54 if ord(c)<256 or 0x400<=ord(c)<=0x52f else 1 for c in t.text)


def parts(line):
    group=[]
    gap=max(3.5,line.size*.45)
    for token in line.tokens:
        if group and (token.leader or token.box.left-group[-1].box.right>gap):
            yield group
            group=[]
        group.append(token)
    if group:
        yield group


def write_line(p,line,limit,in_cell=False,shrink=1,stretch=1.0):
    if not in_cell and any(t.field_fill for t in line.tokens):
        # Padded labels often use half-em blanks in a CJK font. Proportional
        # Latin spaces in Word misalign the right edges of adjacent blanks.
        # Drop trailing padding and route long internal gaps to native tabs.
        kept=[]
        blanks=[]
        for tok in line.tokens:
            if not tok.field_fill and tok.text==' ':
                blanks.append(tok)
                continue
            if len(blanks)<4 or not kept:
                kept.extend(blanks)
            blanks=[]
            kept.append(tok)
        line=replace(line,tokens=kept)
    # Parenthesized codes may be moved as a unit in Word. Reserve a little
    # more room for the end of short, tightly packed mixed Chinese labels.
    if (in_cell and len(line.text)<18 and line.box.w>limit*.92
            and re.search('[（(][a-zA-Z0-9]{1,4}[）)]',line.text)
            and all(t.confidence is None for t in line.tokens)):
        stretch=min(stretch,.93)
    segments=list(parts(line))
    # In a citation Word can jump to the following tab stop when a single
    # substituted glyph is wider than its source. Use normal word gaps here.
    citation=(not in_cell and len(segments)>=5 and line.box.w>limit*.55
              and re.search('[一-鿿]',line.text) and re.search('[A-Za-z]{3,}',line.text)
              and all(b[0].box.left-a[-1].box.right<line.size for a,b in zip(segments,segments[1:]))
              and all(t.confidence is None and not t.field_fill for t in line.tokens))
    cell_ratio=(limit-1)/max(1,sum(width(t) for t in line.tokens)) if in_cell else None
    for i,group in enumerate(segments):
        x=group[0].box.left
        if i:
            if in_cell or citation:
                p.add_run(" ")
            else:
                # Repeated stops in long TOC paragraphs can make Word refuse
                # the entire document. Positions are serialized in twips.
                stops=p.paragraph_format.tab_stops
                leader=group[0].leader
                pos=Pt(max(0,group[0].box.right if leader else x))
                if len(stops)<64 and not any(t.position.twips==pos.twips for t in stops):
                    if leader:
                        from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
                        stops.add_tab_stop(pos,WD_TAB_ALIGNMENT.RIGHT,WD_TAB_LEADER.DOTS)
                    else:stops.add_tab_stop(pos)
                run=p.add_run()
                if leader:run.font.size=Pt(group[0].size)
                run.add_tab()
        measured=group[-1].box.right-x
        available=limit if in_cell else limit-x
        ideal=sum(t.box.w if t.field_fill else width(t) for t in group)
        ratio=min(available-.5,measured)/max(1,ideal)
        if in_cell:
            ratio=min(ratio,cell_ratio)
        if len(group)==1 and (len(group[0].text)==1 or
                  in_cell and group[0].confidence is not None and len(group[0].text)<=3):
            ratio=min(1,(available-1)/max(1,ideal))
        scale=max(55,min(135,round(100*ratio*stretch)))
        if 99<=scale<=101:
            scale=100
        for _,tokens in groupby(group,lambda t:(round(t.size*2),t.font,t.bold,t.color,t.field_fill,t.highlight,t.field_dotted,t.inline_math)):
            row=list(tokens)
            if row[0].inline_math:
                from docx.oxml import parse_xml
                for tok in row:p._p.append(parse_xml(tok.inline_math))
                continue
            if row[0].field_fill:
                run=p.add_run("\u00a0"*max(1,round(row[0].box.w/2.5)))
                run.font.name="Times New Roman"
                # NBSP is otherwise laid out with a CJK advance in Writer.
                for key in ('eastAsia','cs'):
                    run._r.rPr.rFonts.set(qn('w:'+key),'Times New Roman')
                run.font.size=Pt(10)
                run.underline=WD_UNDERLINE.DOTTED if row[0].field_dotted else True
                run._r.rPr.append(tag("shd",val="clear",fill=row[0].field_fill))
                continue
            text="".join(t.text for t in row)
            styled(p.add_run(text),row[0],row[0].size*shrink,scale)


def paragraph_indent(box,lines):
    """Identify a common left margin, allowing a separate first-line indent."""
    if len(lines)<3 or box.h<40 or max(l.box.w for l in lines)<.60*box.w:
        return None
    start=median(l.box.left for l in lines[1:])
    indent=lines[0].box.left-start
    if (any(abs(l.box.left-start)>1.6 for l in lines[1:])
            or not -1.6<=indent<=4.2*lines[0].size
            or not box.left-1<=start<box.left+.35*box.w):
        return None
    return max(0,indent)


def position_cell(p,c,box,lines,wrap_guard=False):
    """Use the source's first baseline and pitch. Preserve one editable paragraph and soft breaks."""
    if (not lines or c.pictures or c.nested or any(t.confidence is not None or t.field_fill for t in c.tokens)
            or lines[0].box.top<box.top-1 or lines[-1].box.bottom>box.bottom+1):
        return False
    size=max(l.size for l in lines)
    if size>min(l.size for l in lines)*1.14:
        return False
    step=size*1.14
    if len(lines)>1:
        distances=[b.box.y-a.box.y for a,b in zip(lines,lines[1:])]
        step=median(distances)
        if not size*1.1<=step<=size*2.4 or max(distances)-min(distances)>1.8:
            return False
    # Word adds most of the leading above the glyph.
    above=max(0,lines[0].box.y-box.top-size*.50-(step-size*1.1)*.80)
    if above+len(lines)*step>box.h-.5:
        return False
    indent=paragraph_indent(box,lines)
    center=indent is None and all(abs(l.box.x-box.x)<1.6 for l in lines)
    left=0 if center else max(0,min(l.box.left for l in lines)-box.left-1.5)
    if not center and indent is None and any(abs(l.box.left-box.left-1.5-left)>2 for l in lines):
        return False
    indent=indent or 0
    width=box.w-left-3.6
    if width-indent<3 or max(l.box.w+(0 if i else indent) for i,l in enumerate(lines))>width+1.5:
        return False
    props=p._p.getparent().find(qn('w:tcPr'))
    if props is None:return False
    align=props.find(qn('w:vAlign'))
    if align is None:props.append(tag('vAlign',val='top'))
    else:align.set(qn('w:val'),'top')
    # Word applies the largest cell margin to adjacent cells in the row.
    # Paragraph spacing is private to the cell, including a vertical merge.
    p.alignment=Align.CENTER if center else Align.LEFT
    fmt=p.paragraph_format
    fmt.space_before=Pt(above)
    fmt.left_indent=Pt(left)
    if indent:fmt.first_line_indent=Pt(indent)
    fmt.line_spacing=Pt(step)
    for index,line in enumerate(lines):
        if index:
            p.add_run().add_break()
        available=width if index else width-indent
        stretch=.975 if line.box.w>available*.99 else 1.
        if wrap_guard and len(lines)>=2 and line.box.w>=available*.90:
            stretch=.95
        write_line(p,line,available,True,stretch=stretch)
    return True


def cell_text(p,c,box,tight=False,flow=False,position=False):
    if c.nested is not None:
        host=_Cell(p._p.getparent(),p._parent)
        above=[q for q in c.pictures if q.box.y<c.nested.box.top]
        below=[q for q in c.pictures if q not in above]
        prefix=[t for t in c.tokens if t.box.y<c.nested.box.top]
        rest=[t for t in c.tokens if t.box.y>=c.nested.box.top]
        if above or prefix:
            cell_text(p,replace(c,nested=None,tokens=prefix,pictures=above),
                      box._replace(bottom=c.nested.box.top),tight)
            if prefix and not above:
                lines=as_lines(prefix)
                step=(c.nested.box.top-box.top-1)/len(lines)
                if 1.25*lines[0].size<step<2.5*lines[0].size:
                    p.paragraph_format.line_spacing=Pt(step)
        else:
            spacer(p,1)
        table(host,c.nested,{"x":-box.left-1.5})
        if rest or below:
            cell_text(host.paragraphs[-1],replace(c,nested=None,tokens=rest,pictures=below),box,tight)
        else:
            spacer(host.paragraphs[-1],1)
        return
    fmt=p.paragraph_format
    lines=as_lines(c.tokens)
    if (position or paragraph_indent(box,lines) is not None) and position_cell(p,c,box,lines,position=='guard'):
        return
    # Dense grids need a compact baseline, but the separately measured
    # positioning trial may use the available height for indented paragraphs.
    if (flow and len(lines)>=3 and not c.pictures and (not tight or position)
            and lines[0].box.top>=box.top-2 and lines[-1].box.bottom<=box.bottom+2
            and max(l.box.w for l in lines)>box.w*.65):
        # Preserve variable paragraph gaps and in-cell indents in tall, multi-line
        # descriptions. Only the measured trial enables this placement.
        pitch=(lines[-1].box.y-lines[0].box.y)/(len(lines)-1)
        if pitch>median(l.size for l in lines)*1.20 and box.h>40:
            host=_Cell(p._p.getparent(),p._parent)
            last=None
            for line in lines:
                para=p if last is None else host.add_paragraph()
                fmt=para.paragraph_format
                leading=max(5,line.size*1.115)
                if last is not None:
                    fmt.space_before=Pt(max(0,line.box.y-last.box.y-leading-.08))
                fmt.line_spacing=Pt(leading)
                offset=max(0,min(box.w*.40,line.box.left-box.left-1.5))
                fmt.left_indent=Pt(offset)
                write_line(para,line,max(4,box.w-4-offset),True,1,.975 if line.box.w>box.w*.75 else 1)
                last=line
            return
    if not lines and not c.pictures:
        # Set the paragraph mark too: native Word typing and inserted rows
        # inherit it. A minimum, not exact leading, leaves room for pastes.
        size=9 if box.w<115 and box.h<40 else 10
        props=p._p.get_or_add_pPr()
        props.append(deepcopy(run_properties("宋体",False,"000000","",2*size,100)))
        fmt.line_spacing=Pt(size*1.12)
        fmt.line_spacing_rule=WD_LINE_SPACING.AT_LEAST
        p.alignment=Align.CENTER
        return
    centered=not lines or abs(median(l.box.x for l in lines)-box.x)<max(3,.07*box.w)
    p.alignment=Align.CENTER if centered else Align.LEFT
    if lines and not centered:
        if all(l.box.right>box.right-8 and l.box.left>box.left+10 for l in lines):
            p.alignment=Align.RIGHT
        else:
            fmt.left_indent=Pt(max(0,min(6,min(l.box.left for l in lines)-box.left-2)))
    for pic in c.pictures:
        ratio=min(1,(box.w-4)/pic.box.w,(box.h-4)/pic.box.h)
        if ratio<=0:
            ratio=.1
        p.add_run().add_picture(BytesIO(pic.data),Pt(pic.box.w*ratio),Pt(pic.box.h*ratio))
    if lines:
        size=max(l.size for l in lines)
        shrink=min(1,max(.68,(box.h-1)/len(lines)/max(1,size*1.1)))
        if not c.pictures:
            fmt.line_spacing=Pt(max(5,min(size*1.24,(box.h-1)/len(lines)),size*shrink*1.08))
            if tight:
                fmt.line_spacing=Pt(max(5,min(fmt.line_spacing.pt,size*shrink*1.11)))
        for i,line in enumerate(lines):
            if i or c.pictures:
                p.add_run().add_break()
            write_line(p,line,max(3,box.w-4-(fmt.left_indent.pt if fmt.left_indent else 0)),True,shrink,
                       (.94 if tight is True else tight) if tight and line.box.w>box.w*.72 else 1.)


def signed_lines(p,c,box):
    """Place short editable date/label lines below a page-relative signature."""
    if c.nested or c.pictures or any(t.confidence is not None for t in c.tokens):
        return False
    lines=as_lines(c.tokens)
    if not 1<=len(lines)<=4:return False
    positions=[]
    cursor=box.top
    for line in lines:
        leading=line.size*1.12
        gap=line.box.top-cursor
        left=max(0,line.box.left-box.left-1.5)
        if (gap < -1 or line.box.w>box.w*.85 or left+line.box.w>box.w-1
                or line.box.bottom>box.bottom-1):
            return False
        positions.append((left,max(0,gap),leading))
        cursor+=max(0,gap)+leading
    if cursor>box.bottom-.5:return False
    p._p.getparent().find(qn('w:tcPr')).find(qn('w:vAlign')).set(qn('w:val'),'top')
    host=_Cell(p._p.getparent(),p._parent)
    for index,(line,(left,gap,leading)) in enumerate(zip(lines,positions)):
        para=host.add_paragraph() if index else p
        para.alignment=Align.LEFT
        para.paragraph_format.left_indent=Pt(left)
        para.paragraph_format.space_before=Pt(gap)
        para.paragraph_format.line_spacing=Pt(leading)
        write_line(para,line,box.w-left-3,True)
    return True


def table(doc,g,adjust,signatures=()):
    if (g.origin=='vector' and not g.continued and g.cols<=5 and g.rows>=20
            and g.box.h>620 and not any(c.down>1 or c.across not in (1,g.cols) or c.nested for c in g.cells.values())):
        adjust={'tight':.98,'position':True,**adjust}
    # Emit spans directly: covered columns have no duplicate tc, vertical continuations do.
    t=doc.add_table(0,g.cols)
    t.style="Table Grid"
    t.autofit=False
    pr=t._tbl.tblPr
    w=pr.find(qn("w:tblW"))
    w.set(qn("w:w"),str(twips(g.box.w)))
    w.set(qn("w:type"),"dxa")
    layout=pr.find(qn("w:tblLayout"))
    layout.addprevious(tag("tblInd",type="dxa",w=twips(g.box.left+1.5+adjust.get("x",0))))
    margins=tag("tblCellMar")
    for side,d in (("top",0),("left",1.5),("bottom",0),("right",1.5)):
        margins.append(tag(side,type="dxa",w=twips(d)))
    layout.addnext(margins)
    for i,col in enumerate(t.columns):
        col.width=Pt(g.xs[i+1]-g.xs[i])
    index={(i,c.col):c for c in g.cells.values() for i in range(c.row,c.row+c.down)}
    for i in range(g.rows):
        tr=t._tbl.add_tr()
        trpr=tr.get_or_add_trPr()
        height=(g.ys[i+1]-g.ys[i])*adjust.get("height",1)
        if height<50 and all(c.down==1 for c in g.row(i)) and any(
                not c.tokens and not c.pictures and c.nested is None for c in g.row(i)):
            trpr.append(tag("cantSplit"))
        trpr.append(tag("trHeight",val=max(20,twips(height-.5)),hRule="atLeast"))
        if i<g.repeat:
            trpr.append(tag("tblHeader"))
        j=0
        while j<g.cols:
            c=index[i,j]
            b=g.bounds(c)
            tc=tr.add_tc()
            props=tc.get_or_add_tcPr()
            props.append(tag("tcW",type="dxa",w=twips(b.w)))
            if c.across>1:
                props.append(tag("gridSpan",val=c.across))
            if c.down>1:
                props.append(tag("vMerge",val="restart" if c.row==i else "continue"))
            if c.borders is not None:
                borders=tag("tcBorders")
                for side in ("top","left","bottom","right"):
                    spec=c.borders.get(side)
                    if (side=="top" and i!=c.row) or (side=="bottom" and i!=c.row+c.down-1):
                        spec=None
                    borders.append(tag(side,val="single",color=spec[0],sz=spec[1]) if spec else tag(side,val="nil"))
                props.append(borders)
            if c.fill:
                props.append(tag("shd",val="clear",fill=c.fill))
            props.append(tag("vAlign",val="top" if c.nested else "center"))
            p=Paragraph(tc.p_lst[0],t)
            if c.row==i:
                if not (signatures and any(b.contains(s.x,s.y) for s in signatures) and signed_lines(p,c,b)):
                    cell_text(p,c,b,adjust.get("tight",False),adjust.get("flow",False),adjust.get('position',False))
            else:
                p.paragraph_format.line_spacing=Pt(1)
            j+=c.across


def spacer(p,h):
    p.paragraph_format.line_spacing=Pt(max(1,h))
    p.paragraph_format.space_before=Pt(0)


def folio(sec,page):
    sec.footer.is_linked_to_previous=False
    if not page.footer:
        # add_section clones the preceding distance even when the footer
        # relationship is unlinked. Reserve only an empty mark on blank pages.
        sec.footer_distance=Pt(0)
        spacer(sec.footer.paragraphs[0],1)
        return
    line=page.footer
    # The visible bottom of a Chinese decorated folio already accounts for
    # descent. The previous extra gap shifted the ink down by about 5 pt.
    decorated=re.fullmatch(r"第\d+页(?:共\d+页)?","".join(line.text.split()))
    sec.footer_distance=Pt(max(1,page.height-line.box.bottom-(0 if decorated else 5)))
    p=sec.footer.paragraphs[0]
    p.style="Normal"
    p.paragraph_format.left_indent=Pt(max(0,line.box.left))
    p.paragraph_format.line_spacing=Pt(line.size*1.25)
    digits=line.text if line.text.isdecimal() else None
    prefix=suffix=""
    if page.before_join and page.before_join[-1].footer:
        # Only promote decorated page numbers when verified on the next sheet.
        parts=re.fullmatch(r"([-–—]?\s*第\s*)([1-9]\d{0,4})(\s*页\s*[-–—]?)",line.text)
        if parts:
            left,value,right=parts.groups()
            if page.before_join[-1].footer.text==left+str(int(value)+1)+right:
                prefix,digits,suffix=left,value,right
    if digits and int(digits)>0:
        n=tag("pgNumType",start=int(digits))
        cols=sec._sectPr.find(qn("w:cols"))
        if cols is not None:
            cols.addprevious(n)
        else:
            sec._sectPr.append(n)
        field=tag("fldSimple",instr=" PAGE ")
        if prefix:
            styled(p.add_run(prefix),line.tokens[0],line.size)
        run=p.add_run(digits)
        styled(run,line.tokens[0],line.size)
        field.append(run._r)
        p._p.append(field)
        if suffix:
            styled(p.add_run(suffix),line.tokens[-1],line.size)
    else:
        write_line(p,line,page.width)


def blocks(page):
    items=sorted(page.lines+page.tables,key=lambda o:o.box.top)
    group=[]
    for obj in items:
        if group and isinstance(obj,Line) and not obj.equation and not group[-1].equation:
            prev=group[-1]
            pitch=obj.box.top-prev.box.top
            if (not any(t.leader for t in prev.tokens+obj.tokens) and prev.box.w>page.width*.54 and prev.box.right>page.width*.78
                and abs(obj.size-prev.size)<1.2 and obj.box.left<page.width*.27
                and obj.box.left<prev.box.left+4 and prev.size<=pitch<prev.size*2.45
                and abs(group[-1].box.left-obj.box.left)<(45 if len(group)==1 else 4)
                and (len(group)==1 or abs(pitch-(prev.box.top-group[-2].box.top))<3)):
                group.append(obj)
                continue
        if group:
            yield group
            group=[]
        if isinstance(obj,Grid):
            yield obj
        else:
            group.append(obj)
    if group:
        yield group


def build(pages,corrections=None,*,editable=False):
    doc=Document()
    normal=doc.styles["Normal"]
    normal.font.name="Times New Roman"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"),"宋体")
    normal.font.size=Pt(10)
    fmt=normal.paragraph_format
    fmt.space_before=fmt.space_after=Pt(0)
    fmt.widow_control=False
    fmt.line_spacing=1.
    for k in ("autoSpaceDE","autoSpaceDN","snapToGrid"):
        normal._element.get_or_add_pPr().insert(0,tag(k,val=0))
    for number,page in enumerate(p for p in pages if not p.absorbed):
        poster=next((r for r in page.regions if r.get('type')=='scaled-poster'),None)
        if poster:
            from .poster import scale,frames
            page=scale(page,poster['ratio'])
        if number:
            sec=doc.add_section()
            spacer(Paragraph(sec._sectPr.getprevious(),doc._body),1)
            prior=sec._sectPr.find(qn("w:pgNumType"))
            if prior is not None:
                sec._sectPr.remove(prior)
        else:
            sec=doc.sections[0]
        sec.orientation=WD_ORIENT.LANDSCAPE if page.width>page.height else WD_ORIENT.PORTRAIT
        sec.page_width,sec.page_height=Pt(page.width),Pt(page.height)
        sec.left_margin=sec.right_margin=sec.header_distance=Pt(0)
        # Real top and bottom margins also apply on overflow pages of a joined table.
        first_y=min((t.box.top for t in page.lines+page.tables),default=1)
        joined=any(g.continued for g in page.tables)
        sec.top_margin=Pt(max(0,first_y-1) if joined else 0)
        bottom=page.height*.08 if joined else 3
        for g in page.tables:
            if g.first_end is not None:
                clearance=page.height-g.first_end-3
                footer=page.height-page.footer.box.top if page.footer else 3
                if clearance>=footer:
                    bottom=min(bottom,clearance)
        sec.bottom_margin=Pt(bottom)
        folio(sec,page)
        if editable:
            from .natural import can_flow,write_page
            if not poster and can_flow(page):
                write_page(doc,sec,page)
                continue
            page.regions.append(dict(type='flow-fallback'))
            page.warnings.append("此页含定位元素，保留原有排版。")
        anchor=doc.add_paragraph()
        spacer(anchor,1)
        for pic in page.pictures:
            floating(anchor,pic)
        if page.labels:
            from .labels17 import write as write_labels
            write_labels(anchor,page)
        if any(r.get('type')=='vision-frames' for r in page.regions):
            from .scanlayout import write as write_frames
            write_frames(doc,page)
            spacer(doc.add_paragraph(),1)
            continue
        if poster:
            frames(doc,page)
            spacer(doc.add_paragraph(),1)
            continue
        cursor=1+sec.top_margin.pt
        changes=(corrections or {}).get(page.number,{})
        # Reserve a small amount of horizontal space for different font metrics.
        # Only long specifications and densely filled forms need the extra room.
        rule_only=(page.mode=='mixed' and page.pictures and
                   all(p.kind=='header-rule' and p.box.h<=2 for p in page.pictures) and
                   all(t.confidence is None for line in page.lines for t in line.tokens))
        digital=(page.mode=='text' or rule_only) and not joined
        used=sum(g.box.h for g in page.tables if g.origin=='vector')
        dense_grid=(digital and used>=page.height*.72 and
                    any(len(c.text)>=150 for g in page.tables for c in g.cells.values()))
        dense_form=(digital and len(page.lines)>=10 and
                    max(l.box.bottom for l in page.lines)>=page.height*.88 and
                    (used>=page.height*.45 or sum('  ' in l.text for l in page.lines)>=6))
        layout=next((r for r in page.regions if r['type']=='reading-columns'),None)
        if layout:
            from .columns import write_columns
            flow=[[line] for line in page.lines]
        else:
            flow=blocks(page)
        for index,item in enumerate(flow):
            if layout and layout['first']<=index<layout['end']:
                if index==layout['first']:
                    cursor=write_columns(doc,page,layout,cursor)
                continue
            adjust=changes.get(index,{})
            if isinstance(item,Grid):
                if item.origin=='vector' and (dense_grid or dense_form):
                    adjust={'tight':.95,**adjust}
                gap=item.box.top+adjust.get("y",0)-cursor
                if gap>=1:
                    spacer(doc.add_paragraph(),gap)
                table(doc,item,adjust,[pic.box for pic in page.pictures if pic.kind=='signature-appearance'])
                cursor+=max(0,gap)+item.box.h*adjust.get("height",1)
                continue
            first=item[0]
            if first.equation:
                from .math15 import write
                cursor=write(doc,first,cursor,page.width)
                continue
            pitch=(item[-1].box.top-first.box.top)/(len(item)-1) if len(item)>1 else first.size*1.16
            pitch=max(pitch,first.size*1.06)
            if any(t.inline_math for l in item for t in l.tokens):
                pitch=max(pitch,first.size*1.55)
            # Extra leading in exact-height Word lines sits largely above the baseline.
            y=first.box.top-max(0,pitch-first.size*1.1)*.78+adjust.get("y",0)
            pitch+=adjust.get("pitch",0)
            p=doc.add_paragraph()
            fmt=p.paragraph_format
            fmt.line_spacing=Pt(pitch)
            fmt.space_before=Pt(max(0,y-cursor))
            indent=min(l.box.left for l in item)
            fmt.left_indent=Pt(max(0,indent+adjust.get("x",0)))
            fmt.first_line_indent=Pt(first.box.left-indent)
            for i,line in enumerate(item):
                if i:
                    p.add_run().add_break()
                default=.95 if dense_form and (len(line.text)>=12 or line.box.w>page.width*.5) else 1.
                write_line(p,line,page.width,stretch=adjust.get("stretch",{}).get(i,default))
            cursor=max(y,cursor)+len(item)*pitch
        if editable and not joined:
            available=page.height-max(bottom,page.height-page.footer.box.top if page.footer else 0)
            if cursor>available+1:page.regions[-1]['estimated_overflow']=True
    # Word supplies an implicit trailing paragraph after a final table.
    # Reserve the same one-point paragraph used by an intermediate section.
    if doc._element.body.sectPr.getprevious().tag==qn("w:tbl"):
        spacer(doc.add_paragraph(),1)
    return doc


def combine_sections(initial,trial,active,selected):
    """Reuse emitted section XML. Only the trial is mutated, so rollback stays safe."""
    def groups(doc):
        sections=[[]]
        for node in doc._element.body:
            sections[-1].append(node)
            if node.tag==qn("w:p") and node.find("w:pPr/w:sectPr",node.nsmap) is not None:
                sections.append([])
        return sections
    def refs(doc):
        return {rid:rel.target_ref for rid,rel in doc.part.rels.items()}
    if refs(initial)!=refs(trial):
        return None
    old,new=groups(initial),groups(trial)
    if len(old)!=len(active) or len(new)!=len(active):
        return None
    body=trial._element.body
    for pg,before,after in zip(active,old,new):
        if pg.number not in selected:
            for node in before:
                after[0].addprevious(deepcopy(node))
            for node in after:
                body.remove(node)
    return trial


def compose_trials(initial_path,trial,active,order,winners):
    """Copy only the winning body blocks into a fresh copy of the initial package.

    Keep each original anchor, section boundary, margins and footer relationship.
    Picture IDs and relationship IDs have to agree or the caller rebuilds normally.
    """
    def content(doc):
        current=[]
        for node in doc._element.body:
            if node.tag==qn("w:sectPr") or node.find(qn("w:pPr")+"/"+qn("w:sectPr")) is not None:
                # An explicit final spacer is present after a terminal table.
                if (node.tag==qn("w:sectPr") and len(current)>2 and
                        current[-2].tag==qn("w:tbl") and current[-1].tag==qn("w:p")
                        and all(el.tag==qn("w:pPr") for el in current[-1])):
                    current.pop()
                yield current[1:]
                current=[]
            else:
                current.append(node)
    def links(nodes):
        return [(el.get(qn("r:embed")),el.get("id")) for node in nodes
                for el in node.iter(qn("a:blip"),qn("wp:docPr"))]
    def words(group):
        return [el.text for node in group for el in node.iter(qn("w:t"))]
    if not initial_path.is_file():
        return None
    doc=Document(initial_path)
    original=list(content(doc))
    variants=list(content(trial))
    if len(original)!=len(active) or len(variants)!=len(order):
        return None
    index={p.number:i for i,p in enumerate(order)}
    for p,nodes in zip(active,original):
        if p.number not in winners:
            continue
        chosen=variants[index[winners[p.number]]]
        if not nodes or not chosen or links(nodes)!=links(chosen):
            return None
        # A real closing paragraph can sit directly after the final table.
        # The corrected section may change layout but not the text sequence.
        if words(nodes)!=words(chosen):
            return None
        for child in chosen:
            nodes[0].addprevious(deepcopy(child))
        for child in nodes:
            doc._element.body.remove(child)
    return doc
