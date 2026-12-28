"""Return repeated data rows and ordinary columns to the editable Word body."""
from dataclasses import replace
from itertools import groupby
from statistics import median
import re

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from .writer import tag, twips, width, write_line, styled, spacer


def enabled():
    return True


def _plain(line):
    return not (line.axis_rotation or line.rtl or line.equation or any(
        t.field_fill or t.rotated or t.inline_math or t.leader or t.confidence is not None
        for t in line.tokens))


def _rows(lines):
    """Group by vertical overlap. Never combine the two sides of a spread here."""
    rows=[]
    for line in sorted(lines,key=lambda l:(l.box.y,l.box.left)):
        if not rows or abs(line.box.y-rows[-1][0].box.y)>.36*min(line.size,rows[-1][0].size):
            rows.append([])
        rows[-1].append(line)
    return [sorted(row,key=lambda l:l.box.left) for row in rows]


def _blank_table(doc,edges):
    tbl=doc.add_table(0,len(edges)-1)
    tbl.autofit=False
    props=tbl._tbl.tblPr
    w=props.find(qn('w:tblW'))
    w.set(qn('w:type'),'dxa')
    w.set(qn('w:w'),str(twips(edges[-1]-edges[0])))
    layout=props.find(qn('w:tblLayout'))
    layout.addprevious(tag('tblInd',type='dxa',w=twips(edges[0])))
    margins=tag('tblCellMar')
    for side in ('top','left','bottom','right'):
        margins.append(tag(side,type='dxa',w=0))
    layout.addnext(margins)
    for i,c in enumerate(tbl.columns):c.width=Pt(edges[i+1]-edges[i])
    return tbl


def _new_row(tbl,edges):
    tr=tbl._tbl.add_tr()
    cells=[]
    for a,z in zip(edges,edges[1:]):
        tc=tr.add_tc()
        tc.get_or_add_tcPr().append(tag('tcW',type='dxa',w=twips(z-a)))
        cells.append(tc)
    return cells


def _data(row):
    if len(row)<3 or not all(_plain(l) for l in row):return False
    return sum(bool(re.fullmatch(r'[-–—−+*/.,%()\d \u00a0]+|n/?a',c.text,re.I))
               for c in row[1:])>=max(2,len(row)-2)


def _grid(rows,limit):
    """Accept only repeated numeric centers, leaving a blank cell for missing values."""
    if len(rows)<3:return
    first=[r[0] for r in rows]
    if max(t.box.left for t in first)-min(t.box.left for t in first)>3:return
    axes=[]
    for item in sorted((l for row in rows for l in row[1:]),key=lambda l:l.box.x):
        if not axes or item.box.x-axes[-1][0].box.x>3.5:axes.append([])
        axes[-1].append(item)
    if not 2<=len(axes)<=18 or any(len(group)<2 for group in axes):return
    slots={id(t):i for i,group in enumerate(axes,1)for t in group}
    mapping=[]
    for row in rows:
        cols=[0]+[slots[id(t)]for t in row[1:]]
        if len(set(cols))!=len(cols):return
        mapping.append(dict(zip(cols,row)))
    centers=[median(t.box.x for t in group)for group in axes]
    edges=[min(t.box.left for t in first)]
    cut=(max(t.box.right for t in first)+min(t.box.left for t in axes[0]))/2
    edges.append(cut)
    edges.extend((x+z)*.5 for x,z in zip(centers,centers[1:]))
    edges.append(min(limit-1,centers[-1]+(centers[-1]-centers[-2])*.5))
    for j,group in enumerate([first]+axes):
        if any(t.box.left<edges[j]-.8 or t.box.right>edges[j+1]+.8 for t in group):return
    return edges,mapping


def _fill_grid(doc,plan,heights):
    edges,rows=plan
    table=_blank_table(doc,edges)
    for row,height in zip(rows,heights):
        cells=_new_row(table,edges)
        for j,tc in enumerate(cells):
            p=Paragraph(tc.p_lst[0],table)
            spacer(p,height)
            if j not in row:continue
            line=row[j]
            inset=max(0,line.box.left-edges[j])
            if inset:p.paragraph_format.left_indent=Pt(inset)
            write_line(p,line,max(3,edges[j+1]-edges[j]-inset),True,stretch=.98)


def _stats(doc,page,lines):
    if len(lines)<30 or not all(_plain(l) for l in lines):return False
    rows=_rows(lines)
    tops=[min(l.box.top for l in row)-.13*max(l.size for l in row)for row in rows]
    sizes=[max(l.size for l in row)for row in rows]
    if any(len(r)>40 for r in rows):return False
    steps=[min(1.2*s,max(s*.96,y-x))for x,y,s in zip(tops,tops[1:]+[page.height],sizes)]
    if any(x<0 or x+h>page.height-5 for x,h in zip(tops,steps)):return False
    cursor=1.
    i=0
    while i<len(rows):
        row=rows[i]
        j=i
        while (j<len(rows) and _data(rows[j]) and
               (j==i or .92*sizes[j-1]<=tops[j]-tops[j-1]<=1.37*sizes[j-1])):
            j+=1
        plan=_grid(rows[i:j],page.width)
        if plan:
            if tops[i]-cursor>=1:spacer(doc.add_paragraph(),tops[i]-cursor)
            heights=[tops[k+1]-tops[k]for k in range(i,j-1)]+[steps[j-1]]
            _fill_grid(doc,plan,heights)
            cursor=tops[j-1]+steps[j-1]
            i=j
            continue
        p=doc.add_paragraph()
        fmt=p.paragraph_format
        fmt.line_spacing=Pt(steps[i])
        fmt.space_before=Pt(max(0,tops[i]-cursor))
        fmt.left_indent=Pt(max(0,row[0].box.left))
        for k,l in enumerate(row):
            if k:
                fmt.tab_stops.add_tab_stop(Pt(l.box.left))
                p.add_run().add_tab()
            edge=row[k+1].box.left if k+1<len(row)else page.width
            write_line(p,l,max(3,edge-l.box.left-.8),True,stretch=.95)
        cursor=max(tops[i],cursor)+steps[i]
        i+=1
    return True


def _lanes(page):
    """Only move contiguous prose with no positioned material underneath."""
    W,H=page.width,page.height
    data=[]
    for side in (0,1):
        a,z=W*side/2,W*(side+1)/2
        middle=(a+z)/2
        items=[l for l in page.labels if a<=l.box.x<z and .09*H<l.box.y<.917*H]
        if len(items)<5:continue
        # A single wider column should remain one reading area.
        crossing=[l for l in items if l.box.left<middle<l.box.right and l.box.w>.25*W]
        spans=[(a,z)] if len(crossing)>=len(items)*.55 else [(a,middle),(middle,z)]
        for start,stop in spans:
            candidates=[l for l in items if l.box.left<stop-2 and l.box.right>start+2]
            candidates.sort(key=lambda l:l.box.top,reverse=True)
            group=[]
            for l in candidates:
                if (not _plain(l) or l.box.left<start-1 or l.box.right>stop+1 or
                    not 7<=l.size<=21 or not l.text or
                    (group and l.box.bottom>group[-1].box.top+1.5)):
                    break
                group.append(l)
            if len(group)<4:continue
            prose=[l for l in group if l.box.w>.49*(stop-start) and
                   sum(ch.isalpha() for ch in l.text)>=14 and l.size<15]
            if len(prose)<max(3,.4*len(group)):continue
            left=median(x.box.left for x in prose)
            if any(abs(l.box.left-left)>2.2*l.size for l in group):continue
            group.reverse()
            data.append((start,stop,group))
    return data


def _blocks(lines):
    from .natural import LIST
    block=[]
    for l in lines:
        if block:
            last=block[-1]
            if (abs(last.size-l.size)>.6 or last.box.w<l.box.w*.65 or
                not .96*l.size<l.box.top-last.box.top<1.55*l.size or
                abs(block[0].box.left-l.box.left)>l.size or
                last.tokens[0].bold!=l.tokens[0].bold or LIST.match(l.text)):
                yield block
                block=[]
        block.append(l)
    if block:yield block


def _flow(p,lines):
    from .natural import space
    p.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY
    last=''
    for line in lines:
        for _,run in groupby(line.tokens,key=lambda t:(t.font,t.size,t.color,t.bold,t.italic,t.rise,t.highlight)):
            part=list(run)
            text=''.join(t.text for t in part)
            if part[0] is line.tokens[0]:text=space(last,text)+text
            styled(p.add_run(text),part[0],part[0].size,97)
            last=text


def _spread(doc,page,lanes):
    edges=[lane[0] for lane in lanes]+[page.width-2]
    tbl=_blank_table(doc,edges)
    cells=_new_row(tbl,edges)
    for edge,(start,stop,lines),tc in zip(edges[1:],lanes,cells):
        cursor=1.
        right=min(stop-2,max(l.box.right for l in lines)+4)
        # Allow modest font-dependent reflow, including the paragraph
        # following a heading. Never compress leading below the type size.
        bottom=page.height-doc.sections[-1].bottom_margin.pt
        body_height=lines[-1].box.bottom-lines[0].box.top
        slack=bottom-lines[-1].box.bottom
        reserve=max(0,5*median(l.size for l in lines)-slack)
        leading=max(.955,1.-reserve/max(1,body_height)) if len(lines)>=20 else 1.
        for k,block in enumerate(_blocks(lines)):
            p=Paragraph(tc.add_p() if k else tc.p_lst[0],tbl)
            fmt=p.paragraph_format
            first=block[0]
            fmt.left_indent=Pt(max(0,first.box.left-start))
            fmt.right_indent=Pt(max(0,edge-right))
            pitch=(block[-1].box.top-first.box.top)/(len(block)-1) if len(block)>1 else first.size*1.12
            fmt.line_spacing=Pt(max(first.size,pitch*leading) if len(block)>1 else pitch)
            fmt.space_before=Pt(max(0,first.box.top-cursor-(1.5 if not k else 0)))
            if len(block)>1:
                _flow(p,block)
            else:
                write_line(p,first,max(4,right-first.box.left),True,stretch=.96)
            cursor=first.box.top+len(block)*pitch


def _numeric_strips(lines,width_pt):
    """Where rows interleave with labels, keep the graphic and align a row by tabs."""
    if len(lines)<40:return lines,{}
    entries={}
    skip=set()
    for side in (0,1):
        half=[l for l in lines if int(l.box.x>width_pt*.5)==side]
        for row in _rows(half):
            if not 3<=len(row)<=16:continue
            if any(not _plain(l) or not re.fullmatch(r'[\d%−.,()+*/–-]+',l.text) for l in row):continue
            if max(l.box.top for l in row)-min(l.box.top for l in row)>1:continue
            if max(l.size for l in row)-min(l.size for l in row)>.4:continue
            if any(b.box.left-a.box.right<.9*a.size for a,b in zip(row,row[1:])):continue
            entries[id(row[0])]=row
            skip.update(map(id,row[1:]))
    return [l for l in lines if id(l) not in skip],entries


def write(doc,anchor,page):
    from .labels17 import write as labels
    if (not enabled() or page.tables or page.fields or page.lines or
            any(r.get('type') in ('editable-cluster','scaled-poster','vision-frames','facing-tables')
                for r in page.regions)):return False
    route=next((r.get('route')for r in page.regions if r['type']=='physical-columns'),None)
    if route=='aligned-statistics':
        return _stats(doc,page,page.labels)
    if route=='reading-spread':
        lanes=_lanes(page)
        consumed={id(l) for _,_,group in lanes for l in group}
        other=[l for l in page.labels if id(l)not in consumed]
        if len(other)+len(consumed)!=len(page.labels):return False
        remaining,tabs=_numeric_strips(other,page.width)
        if not lanes and not tabs:return False
        if remaining:labels(anchor,replace(page,labels=remaining),tabs=tabs)
        if lanes:
            # Keep expanding body rows clear of independently positioned folios.
            foot=min((l.box.top for l in other if l.box.top>.92*page.height),default=page.height)
            if foot<page.height:
                doc.sections[-1].bottom_margin=Pt(page.height-foot+3)
            _spread(doc,page,lanes)
        return True
    return False
