"""Natural editing for paired columns separated by a continuous gutter."""
from itertools import groupby
from docx.shared import Pt
from .model import Line,Picture
from .multiscript_layout import columns,native_words
import re


def brochure_grid(grids,words,page):
    """A full-width border incorrectly split into narrow cells across long lines."""
    if len(grids)!=1 or len(words)<40:return False
    g=grids[0]
    if (g.box.h<page.height*.75 or g.cols>5 or g.rows>8 or
            max(b-a for a,b in zip(g.ys,g.ys[1:]))<page.height*.5 or
            any(c.nested for c in g.cells.values())):return False
    cross=sum(len(w.text)>18 and any(w.box.left+6<x<w.box.right-6 for x in g.xs[1:-1]) for w in words)
    return cross>=12 and len(columns(words,page.width,page.height) or [])==1


def plan(page):
    if page.tables or len(page.lines)<20 or page.rotation:return
    tokens=[t for line in page.lines for t in line.tokens]
    text=''.join(t.text for t in tokens)
    if len(text)<650 or len(re.findall('[a-zA-Z]',text))<len(text)*.5:return
    if any(t.inline_math or t.field_fill or t.rotated for t in tokens):return
    words=tokens if page.mode=='scan' else native_words(tokens,'en')
    cuts=columns(words,page.width,page.height)
    if not cuts and page.pictures:
        # Asymmetric cover with a sidebar. Require an entirely clean gutter.
        cut=min(range(int(page.width*.35),int(page.width*.68)),
                key=lambda x:(sum(t.box.left-4<x<t.box.right+4 for t in words+page.pictures),abs(x-page.width/2)))
        if any(t.box.left-4<cut<t.box.right+4 for t in words+page.pictures):return
    elif cuts and len(cuts)==1:cut=cuts[0]
    else:return
    H=page.height
    spans=[t.box.y for t in words if t.box.left+2<cut<t.box.right-2]
    if any(.31*H<y<.84*H for y in spans):return
    top=max((y+6 for y in spans if y<.31*H),default=0)
    bot=min((y-6 for y in spans if y>=.84*H),default=H)
    head,tail=[],[]
    sides=[[],[]]
    for t in words:
        if t.box.y<=top:head.append(t)
        elif t.box.y>=bot:tail.append(t)
        else:sides[int(t.box.x>cut)].append(t)
    for side in sides:
        if len(side)<9 or sum(len(t.text) for t in side)<120:return
    for pic in page.pictures:
        if pic.kind!='image' or not top<pic.box.y<bot or pic.box.left<cut<pic.box.right:return
        sides[int(pic.box.x>cut)].append(pic)
    return cut,head,sides,tail


def blocks(items):
    from .natural import paragraphs
    rows=[]
    # Short vertical side notes next to a large cover heading form their
    # own block even when some baselines happen to line up.
    images=[t for t in items if isinstance(t,Picture)]
    if len(images)==1:
        img=images[0].box
        aside=[t for t in items if t.box.right<img.left-6 and t.box.bottom<img.top]
        if len(aside)>=3 and all(t.box.w<.45*img.w for t in aside):
            from .geometry import as_lines
            yield as_lines(aside)
            items=[t for t in items if t not in aside]
    for t in sorted(items,key=lambda q:(q.box.y,q.box.left)):
        if isinstance(t,Picture):
            rows.append(t)
        elif (rows and isinstance(rows[-1],Line) and
              abs(t.box.y-rows[-1].box.y)<min(t.size,rows[-1].size)*.32):
            line=rows[-1]
            line.tokens.append(t)
            line.tokens.sort(key=lambda q:q.box.left)
            line.box=line.box.union(t.box)
        else:rows.append(Line(t.box,[t]))
    for is_line,group in groupby(rows,lambda o:isinstance(o,Line)):
        if is_line:yield from paragraphs(list(group))
        else:yield from group


def newspaper(doc,sec,page):
    """Reflow text within each confirmed newspaper column independently."""
    from .columns import column_groups
    from .writer import spacer
    from .natural import paragraphs,write_paragraph,draw_group
    from statistics import median
    layout=next((r for r in page.regions if r.get('type')=='reading-columns'),None)
    if (not layout or not 3<=layout.get('columns',0)<=5 or page.tables or page.rotation or
        layout.get('art') or layout.get('scan') or
        any(p.kind!='header-rule' or p.box.y>page.height*.18 for p in page.pictures)):return False
    cols=column_groups(page,layout)
    if min(map(len,cols))<12:return False
    normal=median(l.size for col in cols for l in col)
    top=max(col[0].box.top for col in cols)
    head=list(page.lines[:layout['first']])
    # A heading sharing the first column's x coordinate can still belong
    # above the rules, spanning the entire page.
    if all(col[0].box.top>=top-normal for col in cols[1:]):
        while (len(cols[0])>1 and cols[0][0].box.bottom<=top+1 and
               cols[0][0].size>normal*1.3):
            head.append(cols[0].pop(0))
    tail=page.lines[layout['end']:]
    margin=min(18,page.width*.03)
    sec.left_margin=sec.right_margin=Pt(margin)
    sec.top_margin=sec.bottom_margin=Pt(18)
    if page.footer:
        fmt=sec.footer.paragraphs[0].paragraph_format
        fmt.left_indent=Pt(page.footer.box.left-margin)
        fmt.right_indent=Pt(-margin)
    def emit(host,lines,limit):
        from .writer import width
        from math import ceil
        n=h=0
        for group in paragraphs(lines):
            p=write_paragraph(host,group,normal)
            f=p.paragraph_format
            f.space_before=Pt(0)
            f.space_after=Pt(1)
            f.widow_control=False
            f.line_spacing=1.
            wraps=max(1,ceil(sum(width(t) for l in group for t in l.tokens)/max(1,limit)))
            h+=wraps*max(l.size for l in group)*1.15+1
            n+=1
        return n,h
    count,height=emit(doc,head,page.width-2*margin)
    for pic in sorted(page.pictures,key=lambda q:q.box.top):
        draw_group(doc,pic,[pic],page,margin)
        height+=pic.box.h+4
    tbl=doc.add_table(1,len(cols))
    tbl.autofit=False
    limit=(page.width-2*margin)/len(cols)
    tallest=0
    for i,lines in enumerate(cols):
        cell=tbl.cell(0,i)
        tbl.columns[i].width=cell.width=Pt(limit)
        spacer(cell.paragraphs[0],1)
        n,h=emit(cell,lines,limit-11)
        count+=n
        tallest=max(tallest,h)
    n,h=emit(doc,tail,page.width-2*margin)
    page.regions.append(dict(type='natural-flow',paragraphs=count+n,columns=len(cols),
        estimated_overflow=height+tallest+h>(page.height-36)*1.06))
    return True


def write(doc,sec,page,layout):
    from io import BytesIO
    from dataclasses import replace
    from .natural import write_paragraph
    from .writer import spacer,width as measure
    from math import ceil
    cut,head,sides,tail=layout
    margin=min(23,page.width*.035)
    sec.left_margin=sec.right_margin=Pt(margin)
    sec.top_margin=sec.bottom_margin=Pt(min(22,page.height*.03))
    if page.footer:
        fmt=sec.footer.paragraphs[0].paragraph_format
        fmt.left_indent=Pt(page.footer.box.left-margin)
        fmt.right_indent=Pt(-margin)
    def emit(host,items,limit):
        n=0
        height=0
        for block in blocks(items):
            if isinstance(block,Picture):
                scale=min(1,(limit-12)/block.box.w,page.height*.36/block.box.h)
                p=host.add_paragraph()
                height+=block.box.h*scale+4
                p.alignment=1
                p.add_run().add_picture(BytesIO(block.data),Pt(block.box.w*scale),Pt(block.box.h*scale))
                continue
            # Wide titles must remain editable and leave room for both columns.
            rows=[Line(line.box,[replace(t,size=min(20,t.size)) for t in line.tokens]) for line in block]
            p=write_paragraph(host,rows,11)
            f=p.paragraph_format
            f.line_spacing=1.
            f.space_before=Pt(0)
            f.space_after=Pt(1.5)
            f.widow_control=False
            span=sum(measure(t) for line in rows for t in line.tokens)
            wraps=max(1,ceil(span/max(1,limit-12)))
            height+=wraps*max(l.size for l in rows)*1.22+1.5
            n+=1
        return n,height
    total,above=emit(doc,head,page.width-2*margin)
    body=0
    tbl=doc.add_table(1,2)
    tbl.autofit=False
    for i,(side,width) in enumerate(zip(sides,[cut-margin,page.width-cut-margin])):
        cell=tbl.cell(0,i)
        tbl.columns[i].width=cell.width=Pt(width)
        spacer(cell.paragraphs[0],1)
        n,h=emit(cell,side,width)
        total+=n
        body=max(body,h)
    n,below=emit(doc,tail,page.width-2*margin)
    available=page.height-sec.top_margin.pt-sec.bottom_margin.pt
    page.regions.append(dict(type='natural-flow',paragraphs=total+n,columns=2,
                             estimated_overflow=above+body+below>available*1.06))
