"""Identify repeated series without treating every rectangular grid as a table."""
import re
from collections import Counter
from .model import Box,Picture


def plot_labels(tokens,faces,*,split_vertical=False):
    """Do not let a taller body line connect two adjacent numeric baselines."""
    from .native_zones import _parts
    from .model import Line
    from dataclasses import replace
    from collections import defaultdict
    normal=[]
    vertical=defaultdict(list)
    for t in tokens:
        c=faces.get((round(t.box.left,2),round(t.box.top,2)),{})
        matrix=c.get('matrix')
        if (matrix and matrix[1]*matrix[2]<0 and
                abs(matrix[0])+abs(matrix[3])<min(.005,.04*min(abs(matrix[1]),abs(matrix[2])))):
            vertical[(round(t.box.x,1),-90 if matrix[1]>0 else 90)].append(t)
        else:
            normal.append(t)
    for (_,angle),group in vertical.items():
        ordered=sorted(group,key=lambda t:t.box.y,reverse=angle<0)
        if split_vertical:
            # Identical x on a technical sheet can repeat across a dozen
            # distinct vertical labels. Split at gaps before joining text.
            spans=[]
            for t in ordered:
                if not spans or abs(spans[-1][-1].box.y-t.box.y)>1.38*max(t.box.w,spans[-1][-1].box.w):
                    spans.append([])
                spans[-1].append(t)
            for span in spans:
                box=span[0].box
                for t in span:box=box.union(t.box)
                txt=''.join(t.text for t in span)
                if not txt.strip():continue
                run=replace(span[0],box=box,text=txt,size=max(2.5,box.w))
                yield Line(box,[run],axis_rotation=angle)
            continue
        if any(abs(a.box.y-b.box.y)>1.55*max(a.box.w,b.box.w) for a,b in zip(ordered,ordered[1:])):
            normal.extend(group)
            continue
        b=ordered[0].box
        for t in ordered:b=b.union(t.box)
        if b.h<=b.w or len(ordered)<2:
            normal.extend(group)
            continue
        run=replace(ordered[0],text=''.join(c.text for c in ordered),size=b.w,box=b)
        yield Line(b,[run],axis_rotation=angle)
    for part in _parts(normal,split=.65):
        if part.box.h<1.32*part.size:
            yield part
            continue
        levels=[]
        for t in sorted(part.tokens,key=lambda t:t.box.y):
            if not levels or t.box.y-levels[-1][0].box.y>.34*min(t.size,levels[-1][0].size):
                levels.append([])
            levels[-1].append(t)
        for group in levels:
            yield from _parts(group,split=.65)


def _horizontal_series(pg,grid):
    """Several independently coloured segments must share the same row."""
    b=grid.box
    if grid.rows<6 or b.h<60:return False
    text=''.join(c.text for c in grid.cells.values())
    if not re.fullmatch(r'[\d%％.,+\s−-]*',text):return False
    segments=[r for r in pg.rects if r.get('fill') and 1<=r['height']<=8 and r['width']>=1
              and b.top-2<=r['top']<=b.bottom+2 and min(r['x1'],b.right)>max(r['x0'],b.left)]
    levels=Counter(round(r['top']) for r in segments)
    colours={str(r.get('non_stroking_color')) for r in segments}
    return len(colours)>=2 and sum(n>=2 for n in levels.values())>=6


def fill_gaps(page,pictures,solid):
    """Place the tint only outside the artwork. Word and Writer disagree on z-order."""
    edges=sorted({0,page.height,*(v for p in pictures for v in (p.box.top,p.box.bottom))})
    if len(edges)>120:return []
    boxes=[]
    for top,bottom in zip(edges,edges[1:]):
        ranges=sorted((p.box.left,p.box.right) for p in pictures
                      if p.box.top<bottom and top<p.box.bottom)
        cursor=0
        for left,right in ranges+[(page.width,page.width)]:
            if left>cursor+.06 and bottom>top+.06:
                boxes.append(Picture(Box(cursor,top,left,bottom),solid,'paper-fill'))
            cursor=max(cursor,right)
        if len(boxes)>150:return []
    return boxes


def dense_plot(grid,paths):
    """Distinguish sampled traces from sparse diagonals in a table."""
    b=grid.box
    if (grid.rows<5 or grid.cols<6 or b.h<60 or grid.continued or
            any(c.nested or c.pictures or c.fill not in ('','FFFFFF') for c in grid.cells.values())):
        return False
    series=[p for p in paths if p.w>=.88*b.w and p.h>=.24*b.h and p.overlap(b)>=.94]
    if not series:return False
    values=[c for c in grid.cells.values() if c.text]
    if not values:return True
    # Legends can be split into adjacent cells by the scaffold. A numeric
    # cell or labels spread through the body rule out this interpretation.
    return (len(series)>=2 and len(values)<.18*len(grid.cells)
            and len({c.row for c in values})<=2 and sum(len(c.text) for c in values)<=280
            and not any(ch.isdecimal() for c in values for ch in c.text))


def plan(pg,page):
    """Return the original table objects outside high-confidence plotted regions."""
    if not page.tables or len(page.tables)>10 or len(pg.curves)+len(pg.rects)>4500:return None
    if any(g.origin!='vector' or any(c.nested for c in g.cells.values()) for g in page.tables):
        return None
    if len(page.tables)>=2 and all(_horizontal_series(pg,g) and not any(c.pictures for c in g.cells.values()) for g in page.tables):
        return 'horizontal-plots',[]
    paths=[Box(c['x0'],c['top'],c['x1'],c['bottom']) for c in pg.curves
           if c.get('stroke') and len(c.get('pts',()))>=10 and c['height']>=7 and c['width']>=64]
    dense=[Box(c['x0'],c['top'],c['x1'],c['bottom']) for c in pg.curves
           if c.get('stroke') and len(c.get('pts',()))>=65 and c['height']>=20 and c['width']>=100]
    if len(paths)<2 and not dense:return None
    survivors=[]
    for g in page.tables:
        if dense and dense_plot(g,dense):continue
        b=g.box
        spanning=[p for p in paths if p.w>=.64*b.w and p.w<=1.35*b.w and p.overlap(b)>=.75]
        nonempty=[c for c in g.cells.values() if c.text]
        # One plot may contain a small legend or numbers on the axes. Do not
        # replace a filled matrix merely because two polylines cross it.
        if (g.rows>=3 and b.h>60 and len(spanning)>=2 and not any(c.pictures for c in g.cells.values()) and
            sum(len(c.text) for c in nonempty)<=110 and
            (len(nonempty)<=len(g.cells)*.42 or
             (g.cols==2 and any(p.w>=.55*page.width for p in spanning)
              and sum(ch.isdigit() for c in nonempty for ch in c.text)>20))):
            continue
        survivors.append(g)
    if len(survivors)<len(page.tables):
        # A wide, shaded caption strip with small legend icons has no data
        # matrix. Put the title back over its own strip, never over the plot.
        def caption(g):
            icons=[pic for c in g.cells.values() for pic in c.pictures]
            return (g.rows<=2 and g.box.w>page.width*.80 and g.box.h<page.height*.055
                    and icons and all(pic.kind=='image' and pic.box.w<=25 and pic.box.h<=25 for pic in icons)
                    and all(c.fill and c.fill!='FFFFFF' for c in g.cells.values())
                    and not any(re.fullmatch(r'[\d\s.,%+-]+',c.text) for c in g.cells.values() if c.text))
        return 'line-plots',[g for g in survivors if not caption(g)]
    if all(g.box.h<page.height*.10 for g in page.tables):
        last=max(g.box.bottom for g in page.tables)
        insets=[p for p in paths if p.top>last and p.w>=page.width*.25]
        if len(insets)>=2 and any(c.get('stroke') and c['height']>page.height*.25 and
            sum(Box(c['x0'],c['top'],c['x1'],c['bottom']).contains(p.x,p.y) for p in insets)>=2
            for c in pg.curves):
            return 'plot-panel',survivors
    return None


def align_columns(g):
    """Retain internal numeric columns as editable Word tab stops in a real cell."""
    from .geometry import as_lines
    from .writer import parts
    if g.rows<2 or g.cols<2 or any(c.nested or c.pictures for c in g.cells.values()):return
    split=0
    for c in g.cells.values():
        for line in as_lines(c.tokens):
            groups=[a for a in parts(line) if any(t.text.strip() for t in a)]
            if len(groups)>=3 and all(any(t.text.isdecimal() for t in a) for a in groups):
                split+=1
    if split>=3:
        for c in g.cells.values():c.tabbed=True


def paper_colour(pg,page,layer):
    """Accept a uniform very light paper tint only with a matching PDF fill."""
    if not any(r.get('fill') and r['width']>=page.width*.99 and r['height']>=page.height*.99
               for r in pg.rects):
        return None
    h,w=layer.shape[:2]
    samples=[tuple(int(x) for x in layer[int(h*y),int(w*x)])
             for x in (.025,.50,.975) for y in (.025,.50,.975)]
    colour,n=Counter(samples).most_common(1)[0]
    if n>=7 and min(colour)>=220 and min(colour)<248:
        return colour
    return None
