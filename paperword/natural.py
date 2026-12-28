"""Editable Word flow with a stable source section for page-level review."""
from io import BytesIO
from itertools import groupby
from statistics import median
import re

from docx.oxml.ns import qn
from docx.shared import Pt
from .model import Line,Picture
from .writer import parts,styled,table

LIST = re.compile(r'^(?:[•●▪◆►■]|[（(]?\d{1,3}[、.)）]\s*(?!\d)|[一二三四五六七八九十]+、)')
CJK = re.compile('[一-鿿ぁ-ヿ，。？！：；、（）「」]')


def decorations(page):
    """Attach each approved piece of artwork to a single flow block.

    Values are (host, children). None means the relationships are ambiguous.
    A signature appearance, rotating content or an image covering body text
    must keep the original layout.
    """
    hosts={}
    for pic in page.pictures:
        b=pic.box
        if b.w<=0 or b.h<=0:return None
        if any(b.overlap(l.box)>.03 for l in page.lines):return None
        overlaps=[g for g in page.tables if b.overlap(g.box)>.03]
        if pic.kind in ('image','illustration','photo'):
            if overlaps or min(b.w,b.h)<=1:return None
            continue
        if pic.kind not in ('red-ink','detail','header-rule'):return None
        if len(overlaps)>1:return None
        if overlaps:
            grid=overlaps[0]
            # Near the first rows a stamp can move with the start of the table.
            if (b.y>grid.box.top+min(96,grid.box.h*.30) or b.top<grid.box.top-60 or
                b.h>140 or b.w>grid.box.w*.45 or grid.continued):return None
            host=grid
        elif pic.kind=='detail':
            # Attach fragments of the same line/stamp to its host, preserving offsets.
            parent=next((p for p in page.pictures if p.kind=='red-ink' and b.overlap(p.box)>.65),None)
            if parent:host=parent
            elif (b.h<page.height*.05 and b.w<page.width*.18 and
                  (b.bottom<page.height*.05 or b.top>page.height*.93)):
                host=pic
            else:return None
        elif b.w>=page.width*.25 and b.h<=min(18,b.w*.055):
            host=pic
        else:return None
        hosts[id(pic)]=(host,pic)
    groups={}
    for host,pic in hosts.values():
        host=hosts.get(id(host),(host,None))[0]
        groups.setdefault(id(host),[]).append(pic)
    return groups


def can_flow(page):
    if (page.fields or page.labels or not (page.lines or page.tables) or
        any(r.get('type')=='vision-frames' for r in page.regions) or
        any(l.equation or any(t.rotated or t.field_fill or t.leader for t in l.tokens) for l in page.lines)):
        return False
    return decorations(page) is not None


def draw_group(doc,host,images,page,margin):
    from dataclasses import replace
    from .writer import floating,spacer
    from .model import Box
    p=doc.add_paragraph()
    grid=not isinstance(host,Picture)
    if grid:
        top=min([host.box.top]+[q.box.top for q in images])
        height=max(1,host.box.top-top)
        p.paragraph_format.keep_with_next=True
    else:
        top=min(q.box.top for q in images)
        height=max(q.box.bottom for q in images)-top
    spacer(p,height if grid else height+4)
    for pic in images:
        b=pic.box
        left=b.left-host.box.left+(page.width-host.box.w)/2-margin if grid else b.left-margin
        y=b.top-top
        floating(p,replace(pic,box=Box(left,y,left+b.w,y+b.h)),relative=True)
    return p


def space(left,right):
    if not left or not right or left[-1].isspace() or right[0].isspace():return ''
    if (CJK.match(left[-1]) or CJK.match(right[0]) or left[-1] in '-/([' or
        right[0] in ',.;:?!)]'):return ''
    return ' '


def paragraphs(lines):
    block=[]
    edge=max((l.box.right for l in lines),default=0)
    for line in lines:
        if not line.text:continue
        if block:
            first,prev=block[0],block[-1]
            size=max(1,prev.size)
            step=line.box.y-prev.box.y
            # Keep list markers, headers, address lines and paragraph indents.
            if (LIST.match(line.text) or not .65*size<=step<=2.1*size or
                abs(line.size-size)>max(.9,.09*size) or
                abs(line.box.left-min(first.box.left,prev.box.left))>2.5*size or
                line.box.left>prev.box.left+size or prev.box.right<edge-3*size or
                prev.box.w<8*size or prev.text.endswith(('。','！','？',':','：')) or
                (prev.text.endswith(('.','?','!')) and line.text[:1].isupper())):
                yield block
                block=[]
        block.append(line)
    if block:yield block


def flow_blocks(page,groups=None):
    layout=next((r for r in page.regions if r['type']=='reading-columns'),None)
    if layout and not page.tables and not page.pictures:
        from .columns import column_groups
        yield from paragraphs(page.lines[:layout['first']])
        for col in column_groups(page,layout):yield from paragraphs(col)
        yield from paragraphs(page.lines[layout['end']:])
        return
    grouped={id(p) for k,v in (groups or {}).items() for p in v if id(p)!=k}
    items=sorted(page.lines+page.tables+[p for p in page.pictures if id(p) not in grouped],key=lambda b:(b.box.top,b.box.left))
    for is_line,group in groupby(items,lambda o:isinstance(o,Line)):
        if is_line:yield from paragraphs(list(group))
        else:yield from group


def write_paragraph(doc,lines,normal):
    from docx.oxml import parse_xml
    from dataclasses import replace
    p=doc.add_paragraph()
    fmt=p.paragraph_format
    fmt.line_spacing=1.15
    fmt.space_after=Pt(4)
    fmt.widow_control=True
    if len(lines)>1:
        indent=lines[0].box.left-lines[1].box.left
        if 0<indent<=lines[0].size*2.5:fmt.first_line_indent=Pt(indent)
    elif lines[0].size>normal*1.22:
        fmt.keep_with_next=True
        fmt.space_before=Pt(5)
    previous=''
    for line in lines:
        for group in parts(line):
            for _,tokens in groupby(group,lambda t:(round(t.size*2),t.font,t.bold,t.italic,t.color,t.highlight,t.inline_math)):
                run=list(tokens)
                if run[0].inline_math:
                    for t in run:p._p.append(parse_xml(t.inline_math))
                else:
                    text=''.join(t.text for t in run)
                    if run[0] is group[0]:text=space(previous,text)+text
                    t=run[0]
                    if not t.highlight and t.color.upper() in ('FFFFFF','FEFEFE','FDFDFD'):
                        t=replace(t,color='182943')
                    styled(p.add_run(text),t,t.size)
                    previous=text
    return p


def illustrated_rows(page):
    """Match captions and inset images to a shared row, in document order."""
    if page.tables or not page.pictures or any(p.kind!='image' for p in page.pictures):
        return {}
    rows={}
    for pic in page.pictures:
        b=pic.box
        if b.w<.09*page.width or b.w>.52*page.width or b.h>.43*page.height:continue
        if any(q is not pic and q.box.top<b.bottom and b.top<q.box.bottom for q in page.pictures):continue
        ls=[l for l in page.lines if l.box.top<b.bottom and b.top<l.box.bottom]
        if not ls or any(not b.top<=l.box.y<=b.bottom for l in ls):continue
        # Do not collect nearby prose on the opposite side of a heading.
        if all(l.box.right+4<b.left for l in ls):
            cut=(max(l.box.right for l in ls)+b.left)/2
            sides=ls,pic
        elif all(l.box.left>b.right+4 for l in ls):
            cut=(min(l.box.left for l in ls)+b.right)/2
            sides=pic,ls
        else:continue
        if .16*page.width<cut<.84*page.width:
            rows[id(pic)]=(cut,sides)
    if not rows:return rows
    # Parallel bullet lists below an illustration may share baselines. Require
    # both markers and a repeated clear gutter to avoid splitting sentences.
    for i,first in enumerate(page.lines):
        if id(first) in rows:continue
        starts=[t for t in first.tokens if t.text.strip() in ('•','●','▪')]
        if len(starts)!=2 or not .4*page.width<starts[1].box.left<.6*page.width:continue
        cut=starts[1].box.left-4
        sides=[[],[]]
        for l in page.lines[i:]:
            if sides[0] and l.box.y-sides[0][-1].box.y>2*l.size:break
            if any(t.box.left<cut<t.box.right for t in l.tokens):break
            pair=[[t for t in l.tokens if int(t.box.x>cut)==j] for j in range(2)]
            if not all(pair) or pair[1][0].box.left-pair[0][-1].box.right<6:break
            for part,ls in zip(pair,sides):
                ls.append(Line(part[0].box.union(part[-1].box),part))
        if len(sides[0])>1:
            orig=page.lines[i:i+len(sides[0])]
            if any(l.box.top<p.box.bottom and p.box.top<l.box.bottom for l in orig for p in page.pictures):continue
            rows[id(first)]=(cut,sides)
            for l in orig[1:]:rows[id(l)]=None
    return rows


def row_blocks(page,rows):
    pending=[]
    taken={id(l) for entry in rows.values() if entry for group in entry[1]
           if isinstance(group,list) for l in group}
    for item in sorted(page.lines+page.pictures,key=lambda o:o.box.top):
        if id(item) in taken:continue
        if id(item) in rows:
            if rows[id(item)] is None:continue
            yield from paragraphs(pending)
            pending=[]
            yield rows[id(item)]
        elif isinstance(item,Picture):
            yield from paragraphs(pending)
            pending=[]
            yield item
        else:pending.append(item)
    yield from paragraphs(pending)


def write_row(doc,block,page,margin,normal):
    from .writer import spacer,width
    from math import ceil
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    cut,sides=block
    tbl=doc.add_table(1,2)
    tbl.autofit=False
    high=0
    for i,content in enumerate(sides):
        limit=(page.width-cut if i else cut)-margin
        cell=tbl.cell(0,i)
        tbl.columns[i].width=cell.width=Pt(limit)
        cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
        limit=max(1,limit-12)
        p=cell.paragraphs[0]
        if isinstance(content,Picture):
            b=content.box
            scale=min(1,limit/b.w)
            p.alignment=1
            p.add_run().add_picture(BytesIO(content.data),width=Pt(b.w*scale),height=Pt(b.h*scale))
            high=max(high,b.h*scale+4)
        else:
            spacer(p,1)
            height=1
            for lines in paragraphs(content):
                p=write_paragraph(cell,lines,normal)
                fmt=p.paragraph_format
                fmt.line_spacing=1.
                fmt.space_before=Pt(0)
                fmt.space_after=Pt(2)
                fmt.keep_with_next=False
                fmt.widow_control=False
                sz=max(l.size for l in lines)
                wraps=max(1,ceil(sum(width(t) for l in lines for t in l.tokens)/limit))
                height+=wraps*sz*1.36+2
            high=max(high,height)
    spacer(doc.add_paragraph(),1)
    return high+1


def fit_overflow(doc,pages,session,folder,initial):
    """One bounded spacing trial for verified overflow in editable prose.

    Keep tables, images, text, font sizes and already fitted sections untouched.
    Return the original result unless the trial demonstrably improves pagination.
    """
    from .audit import groups,printed_check
    from docx import Document
    from docx.text.paragraph import Paragraph
    targets=[]
    ids=[]
    for pg in pages:
        if not pg.absorbed:ids.append([])
        ids[-1].append(pg)
    if len(initial.spans)!=len(ids):return doc,initial,1
    for i,((a,b),group) in enumerate(zip(initial.spans,ids)):
        if len(group)!=1 or b-a<=1:continue
        pg=group[0]
        if (pg.tables or pg.pictures or pg.footer or pg.fields or pg.labels or
                not any(r.get('type')=='natural-flow' for r in pg.regions)):continue
        targets.append(i)
    if not targets:return doc,initial,1
    # Clone the current layout in memory so LibreOffice bookmarks never
    # enter the draft and a failed trial cannot modify the original.
    buf=BytesIO()
    doc.save(buf)
    buf.seek(0)
    trial=Document(buf)
    sections=list(trial.sections)
    for i,nodes in enumerate(groups(trial)):
        if i not in targets:continue
        sec=sections[i]
        for attr in ('top_margin','bottom_margin'):
            if getattr(sec,attr).pt>22:setattr(sec,attr,Pt(22))
        for n in nodes:
            if n.tag!=qn('w:p'):continue
            fmt=Paragraph(n,trial._body).paragraph_format
            if isinstance(fmt.line_spacing,float) and fmt.line_spacing>1:fmt.line_spacing=1.
            if fmt.space_after and fmt.space_after.pt>1:fmt.space_after=Pt(1)
            if fmt.space_before and fmt.space_before.pt>2:fmt.space_before=Pt(2)
    try:
        check=session.render(trial,folder,'flow-spacing',len(sections))
        before=[b-a for a,b in initial.spans]
        after=[b-a for a,b in check.spans]
        if (len(after)!=len(before) or sum(after)>=sum(before) or
            any(n<1 or n>before[j] or (j not in targets and n!=before[j]) for j,n in enumerate(after))):
            return doc,initial,2
        # Reject even a shorter trial if the renderer clipped or lost text.
        if printed_check(check.path,trial)['issues']:return doc,initial,2
    except (RuntimeError,ValueError,OSError):
        return doc,initial,2
    return trial,check,2


def write_page(doc,section,page):
    from . import flow_columns
    if flow_columns.newspaper(doc,section,page):return
    columns=flow_columns.plan(page)
    if columns:return flow_columns.write(doc,section,page,columns)
    rows=illustrated_rows(page)
    margin=max(0,min(54,page.width*(.055 if rows else .08),*[(page.width-g.box.w)/2 for g in page.tables]))
    section.left_margin=section.right_margin=Pt(margin)
    section.top_margin=section.bottom_margin=Pt(min(48,page.height*.06))
    if page.footer:
        # The regular footer was authored against a zero-margin section.
        fmt=section.footer.paragraphs[0].paragraph_format
        fmt.left_indent=Pt(page.footer.box.left-margin)
        fmt.right_indent=Pt(-margin)
    normal=median([l.size for l in page.lines if l.tokens] or [11])
    from math import ceil
    from .writer import width
    height=0.
    dense=(len(page.lines)>=22 and len(page.pictures)>=2 or
           sum(g.rows for g in page.tables)>=22 and sum(g.box.h for g in page.tables)>.4*page.height)
    compact_ja=(len(page.lines)>=20 and
                sum(any(t.font=='Meiryo' and t.confidence is not None for t in l.tokens)
                    for l in page.lines)>=len(page.lines)*.65)
    # Long merged cells are often just a handful of rows. Measure the
    # occupied height and the script as well as the row count.
    jp_table=(sum(g.box.h for g in page.tables)>.43*page.height and
              sum(len(re.findall('[ぁ-ヿ]',c.text)) for g in page.tables for c in g.cells.values())>=12)
    if jp_table:
        compact_ja=True
        section.top_margin=Pt(24)
    dense=dense or compact_ja or bool(rows)
    if dense and not page.footer:
        section.top_margin=section.bottom_margin=Pt(min(14 if rows else 24,page.height*.04))
    if compact_ja and not page.tables and not page.pictures:
        # Avoid exaggerating the whitespace on a scan with generous margins.
        margin=max(margin,min(page.width*.113,min(l.box.left for l in page.lines)))
        section.left_margin=section.right_margin=Pt(margin)
        if page.footer:
            fmt=section.footer.paragraphs[0].paragraph_format
            fmt.left_indent=Pt(page.footer.box.left-margin)
            fmt.right_indent=Pt(-margin)
    count=0
    groups=decorations(page) or {}
    for block in (row_blocks(page,rows) if rows else flow_blocks(page,groups)):
        if isinstance(block,tuple):
            height+=write_row(doc,block,page,margin,normal)
            count+=sum(1 for group in block[1] if isinstance(group,list) for _ in paragraphs(group))
        elif isinstance(block,list):
            if compact_ja:
                from dataclasses import replace
                block=[replace(l,tokens=[replace(t,font='MS PGothic') if t.font=='Meiryo' else t
                                         for t in l.tokens]) for l in block]
            p=write_paragraph(doc,block,normal)
            if dense:
                p.paragraph_format.space_after=Pt(2)
                p.paragraph_format.line_spacing=1.
                p.paragraph_format.widow_control=False
            span=sum(width(t) for line in block for t in line.tokens)
            wraps=max(1,ceil(span/max(1,page.width-2*margin)))
            font_height=max(line.size for line in block)
            factor=1.32 if dense else 1.46
            if any(t.font=='Meiryo' for l in block for t in l.tokens):factor=1.98 if dense else 2.25
            if compact_ja:
                from docx.enum.text import WD_LINE_SPACING
                p.paragraph_format.line_spacing=Pt(1.37*font_height)
                p.paragraph_format.line_spacing_rule=WD_LINE_SPACING.AT_LEAST
                factor=1.37
            height+=wraps*font_height*factor+(2 if dense else 4)+(5 if len(block)==1 and font_height>normal*1.22 else 0)
            if len(block)==1:
                b=block[0].box
                if b.w<page.width*(.66 if compact_ja else .8) and abs(b.x-page.width/2)<page.width*.05:
                    p.alignment=1
                elif b.w<page.width*.32 and b.left>page.width*.55:
                    p.alignment=2
            count+=1
        elif isinstance(block,Picture) and id(block) in groups:
            if page.footer and block.kind=='detail' and block.box.top>page.height*.93:
                from .writer import floating
                for pic in groups[id(block)]:floating(section.footer.paragraphs[0],pic)
            else:
                draw_group(doc,block,groups[id(block)],page,margin)
                height+=block.box.h+4
        elif isinstance(block,Picture):
            p=doc.add_paragraph()
            scale=min(1,(page.width-2*margin)/block.box.w,page.height*.8/block.box.h)
            if (rows and not page.footer and block.box.top>page.height*.90
                    and block.box.h<page.height*.08 and block.box.w<page.width*.42):
                # Keep the small publisher mark with the text even at the
                # end of a tightly filled page. Retain its intrinsic ratio.
                scale=min(scale,page.height*.052/block.box.h)
            height+=block.box.h*scale+4
            if block.box.left>page.width*.52:p.alignment=2
            p.add_run().add_picture(BytesIO(block.data),width=Pt(block.box.w*scale),height=Pt(block.box.h*scale))
        else:
            if doc._element.body.sectPr.getprevious() is not None and doc._element.body.sectPr.getprevious().tag==qn('w:tbl'):
                doc.add_paragraph()
            if id(block) in groups:
                draw_group(doc,block,groups[id(block)],page,margin)
            height+=block.box.h
            shift=(page.width-block.box.w)/2-margin if id(block) in groups else 0
            table(doc,block,{'x':shift-block.box.left-1.5,'flow':True,'tight':.96 if jp_table else False})
            grid=doc._element.body.sectPr.getprevious()
            if dense:
                # Meiryo has a large Windows line gap. Use a compact Japanese
                # face for dense rows so growing cells need not be clipped.
                for face in grid.iter(qn('w:rFonts')):
                    if (face.get(qn('w:eastAsia'))=='Meiryo' or
                        jp_table and face.get(qn('w:ascii'))=='MS'):
                        for attr in ('eastAsia','ascii','hAnsi'):
                            face.set(qn('w:'+attr),'MS PGothic')
            # Preserve merged cells, formulas and drawings. Let long values increase row height.
            for row_height in grid.iter(qn('w:trHeight')):
                row_height.set(qn('w:hRule'),'atLeast')
            for spacing in grid.iter(qn('w:spacing')):
                if spacing.get(qn('w:lineRule'))=='exact':
                    spacing.set(qn('w:lineRule'),'atLeast')
    available=page.height-section.top_margin.pt-section.bottom_margin.pt
    if page.footer:available=min(available,page.footer.box.top-section.top_margin.pt-3)
    if height>available and section.top_margin.pt>20 and not page.footer:
        extra=min(section.top_margin.pt-20,(height-available+6)/2)
        section.top_margin=section.bottom_margin=Pt(section.top_margin.pt-extra)
        available+=2*extra
    page.regions.append(dict(type='natural-flow',paragraphs=count,attached=sum(map(len,groups.values())),
                             paired_rows=sum(bool(v) for v in rows.values()),estimated_overflow=height>1.04*available))
