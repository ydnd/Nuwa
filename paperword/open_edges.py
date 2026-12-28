"""Restore two unruled edge columns when every row shares the same outer endpoints."""
from bisect import bisect_right
from dataclasses import replace
from statistics import median
from .model import Cell
from .geometry import as_lines


def extend(page,pg):
    if (len(page.tables)!=1 or page.fields or page.rotation or page.labels or
            page.mode not in ('text','mixed') or not page.lines or len(pg.lines)>2000):
        return
    grid=page.tables[0]
    if (grid.origin!='vector' or grid.continued or not 5<=grid.rows<=70 or not 2<=grid.cols<=16
            or any(c.down>1 or c.across>1 or c.pictures or c.nested for c in grid.cells.values())):return
    box=grid.box
    rules=[r for r in pg.lines if r['height']<=1 and r['x0']<box.left-18 and r['x1']>box.right+18
           and box.top-1<=r['top']<=box.bottom+1]
    if len(rules)<grid.rows+1:return
    a,z=median(r['x0'] for r in rules),median(r['x1'] for r in rules)
    if a<0 or z>page.width or not all(any(abs(y-r['top'])<1 and abs(r['x0']-a)<1
               and abs(r['x1']-z)<1 for r in rules) for y in grid.ys):return
    edges={(i,j):[] for i in range(grid.rows) for j in (0,grid.cols+1)}
    rest=[]
    for line in page.lines:
        if not box.top<line.box.y<box.bottom:
            rest.append(line)
            continue
        if line.equation or line.rtl:return
        for t in line.tokens:
            b=t.box
            if not t.text.strip() and (b.left<a or b.right>z or
                    (b.right>box.left and b.left<box.right)):continue
            if (b.left<a-1 or b.right>z+1 or t.confidence is not None or t.rotated
                    or t.inline_math or t.field_fill or (b.right>box.left+1 and b.left<box.right-1)):return
            i=bisect_right(grid.ys,b.y)-1
            if not 0<=i<grid.rows or b.top<grid.ys[i]-2 or b.bottom>grid.ys[i+1]+2:return
            edges[i,0 if b.x<box.left else grid.cols+1].append(t)
    if not all(any(t.text.strip() for t in ts) for ts in edges.values()):return
    if any(len(as_lines(tokens))>1 for (i,_),tokens in edges.items() if i):return
    if sum(any(t.text.isdecimal() for t in edges[i,grid.cols+1])
           for i in range(1,grid.rows))<.7*(grid.rows-1):return
    cells={(i,j+1):replace(c,col=j+1) for (i,j),c in grid.cells.items()}
    for (i,j),tokens in edges.items():
        edge='right' if j==0 else 'left'
        weight=('000000',4)
        cells[i,j]=Cell(i,j,tokens=tokens,borders={'top':weight,'bottom':weight,edge:weight})
    page.tables=[replace(grid,xs=[a,*grid.xs,z],cells=cells)]
    page.lines=rest
    page.regions.append(dict(type='open-edges',rows=grid.rows,added_columns=2))
