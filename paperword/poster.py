"""Word page dimensions are capped at 22 inches. Preserve oversize digital layouts at scale."""
from dataclasses import replace
from itertools import groupby
from .model import Box,Line

def plan(page):
    side=max(page.width,page.height)
    if side<=1584 or page.tables or page.rotation or page.mode not in ('text','mixed'):
        return False
    if any(t.confidence is not None or t.field_fill for l in page.lines for t in l.tokens):
        return False
    ratio=1583/side
    if page.footer:
        page.lines.append(page.footer)
        page.footer=None
    page.regions.append(dict(type='scaled-poster',ratio=ratio))
    page.warnings.append(f'超大版面等比缩至 {ratio:.1%}，采用可编辑的定位段落。大幅增删文字时请检查相邻区域。')
    return True

def scale(page,ratio):
    def box(b):
        return Box(*(x*ratio for x in b))
    def token(t):
        return replace(t,box=box(t.box),size=t.size*ratio)
    return replace(page,width=page.width*ratio,height=page.height*ratio,
                   pictures=[replace(p,box=box(p.box)) for p in page.pictures],
                   lines=[Line(box(l.box),[token(t) for t in l.tokens]) for l in page.lines])

def runs(page):
    # A headline can be level with several rows of the adjacent story.
    # Recluster from individual glyphs instead of inheriting merged row boxes.
    tokens=[t for line in page.lines for t in line.tokens]
    for size,by_size in groupby(sorted(tokens,key=lambda t:round(t.size,1)),lambda t:round(t.size,1)):
        rows=[]
        for t in sorted(by_size,key=lambda t:t.box.y):
            if not rows or t.box.y-rows[-1][0].box.y>max(.5,size*.18):
                rows.append([])
            rows[-1].append(t)
        for row in rows:
            line=None
            for t in sorted(row,key=lambda t:t.box.left):
                if line and t.box.left-line.box.right>size*1.45:
                    if line.text:
                        yield line
                    line=None
                if not line:
                    line=Line(t.box,[])
                line.box=line.box.union(t.box)
                line.tokens.append(t)
            if line and line.text:
                yield line

def frames(doc,page):
    from docx.shared import Pt
    from .writer import tag,twips,write_line
    for l in sorted(runs(page),key=lambda l:(l.box.top,l.box.left)):
        p=doc.add_paragraph()
        x=max(0,l.box.left)
        y=max(0,l.box.top-.08*l.size)
        w=max(2,min(page.width-x-1,l.box.w+l.size*.9+1))
        props=p._p.get_or_add_pPr()
        props.append(tag('framePr',w=twips(w),hAnchor='page',vAnchor='page',
                         x=twips(x),y=twips(y),wrap='around',vSpace=0,hSpace=0,anchorLock=1))
        fmt=p.paragraph_format
        fmt.line_spacing=Pt(max(3,l.size*1.15))
        write_line(p,l,w,True,stretch=.975)
