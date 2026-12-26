"""Find sustained empty gutters; retain the full-width title and footnotes in the normal flow."""
from bisect import bisect_right
from statistics import median
from itertools import groupby
from .geometry import as_lines

def detect(page):
    if page.tables or len(page.lines)<24 or page.mode not in ('text','mixed'):
        return None
    lines=page.lines
    body=[l for l in lines if .16*page.height<l.box.y<.88*page.height]
    if len(body)<18 or any(t.confidence is not None or t.field_fill for l in lines for t in l.tokens):
        return None
    size=median(l.size for l in body)
    left=min(l.box.left for l in body)
    right=max(l.box.right for l in body)
    if right-left<32*size:
        return None
    # Measure vertical occupancy at one-point intervals. Ignore isolated strokes
    # here; the second pass below will never cut through one of those strokes.
    occupancy=[0]*(int(page.width)+3)
    for l in body:
        for t in l.tokens:
            if not t.text.strip():
                continue
            a=max(0,int(t.box.left))
            b=min(len(occupancy)-1,int(t.box.right)+1)
            if b>a and a<len(occupancy):
                occupancy[a]+=1
                occupancy[b]-=1
    for i in range(1,len(occupancy)):
        occupancy[i]+=occupancy[i-1]
    gaps=[]
    for empty,positions in groupby(range(max(0,int(left)),min(len(occupancy),int(right))),lambda x:occupancy[x]<=len(body)*.035):
        if not empty:
            continue
        xx=list(positions)
        if len(xx)>=max(6,size*.72):
            gaps.append((xx[0]+xx[-1])*.5)
    if not 1<=len(gaps)<=4:
        return None
    bounds=[left,*gaps,right]
    widths=[b-a for a,b in zip(bounds,bounds[1:])]
    if min(widths)<max(size*11,max(widths)*.67):
        return None
    def clear(line):
        return not any(t.text.strip() and t.box.left-1<x<t.box.right+1 for t in line.tokens for x in gaps)
    spans=[list(rows) for valid,rows in groupby(range(len(lines)),lambda i:clear(lines[i])) if valid]
    if not spans:
        return None
    rows=max(spans,key=len)
    a,b=rows[0],rows[-1]+1
    active=lines[a:b]
    top,bottom=active[0].box.top,active[-1].box.bottom
    if len(rows)<18 or bottom-top<page.height*.40:
        return None
    # Prevent forms, free-floating labels or side notes from looking like newspaper columns.
    cols=[[] for w in widths]
    for line in active:
        for tok in line.tokens:
            cols[bisect_right(gaps,tok.box.x)].append(tok)
    for col,width in zip(cols,widths):
        local=as_lines(col)
        if (len(local)<14 or local[-1].box.bottom-local[0].box.top<.48*(bottom-top) or
                sum(l.box.w>.70*width and len(l.text)>9 for l in local)<max(8,len(local)*.32)):
            return None
    return dict(type='reading-columns',first=a,end=b,cuts=gaps,columns=len(cols))

def column_groups(page,layout):
    cols=[[] for _ in range(layout['columns'])]
    for line in page.lines[layout['first']:layout['end']]:
        for tok in line.tokens:
            cols[bisect_right(layout['cuts'],tok.box.x)].append(tok)
    if layout.get('tracks'):
        from .model import Line
        # Tilted OCR rectangles can overlap vertically even on separate lines.
        return [[Line(t.box,[t]) for t in sorted(c,key=lambda t:t.box.y)] for c in cols]
    return [as_lines(c) for c in cols]

def write_columns(doc,page,layout,cursor):
    from .writer import spacer,tag,write_line
    from docx.shared import Pt
    from docx.oxml.ns import qn
    groups=column_groups(page,layout)
    if layout.get('art'):
        from .native14 import space_latin
        from types import SimpleNamespace
        for lines in groups:space_latin(SimpleNamespace(lines=lines))
    top=min(c[0].box.top for c in groups)
    limits=[0,*layout['cuts'],page.width]
    if top>cursor+1:
        spacer(doc.add_paragraph(),top-cursor)
    table=doc.add_table(1,len(groups))
    table.autofit=False
    props=table._tbl.tblPr
    m=tag('tblCellMar')
    for side in ('top','left','bottom','right'):
        m.append(tag(side,w=0,type='dxa'))
    props.find(qn('w:tblLayout')).addnext(m)
    end=top
    for i,lines in enumerate(groups):
        x=limits[i]
        width=limits[i+1]-x
        cell=table.cell(0,i)
        table.columns[i].width=cell.width=Pt(width)
        pos=top
        for index,line in enumerate(lines):
            p=cell.paragraphs[0] if index==0 else cell.add_paragraph()
            fmt=p.paragraph_format
            lead=max(4,line.size*(1.09 if layout.get('art') else 1.14))
            if layout.get('scan'):
                lead=max(5,min(lead,line.box.h*1.01))
            offset=max(0,line.box.left-x)
            fmt.left_indent=Pt(offset)
            fmt.line_spacing=Pt(lead)
            fmt.space_before=Pt(max(0,line.box.top-pos))
            pos=max(pos,line.box.top)+lead
            write_line(p,line,max(5,width-offset-1),True,stretch=.98)
        end=max(end,pos)
    return end
