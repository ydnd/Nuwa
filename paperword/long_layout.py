"""Repair parallel table rows, dense numeric blocks and rotated illustrations."""
from bisect import bisect_right
from dataclasses import replace
from statistics import median
import re

from .model import Cell,Grid


def reference_rows(page):
    """Retain individual source baselines only for dense, indented bibliographies."""
    from .columns import column_groups
    from .native_zones import _measure
    if (not page.footer or page.labels or page.tables or page.pictures or page.mode!='text'
            or page.rotation or page.fields or page.equation_columns):return
    region=next((r for r in page.regions if r.get('type')=='reading-columns'),None)
    if (not region or region['columns']!=2 or region['first'] or region['end']!=len(page.lines)
            or region.get('art') or region.get('tracks') or region.get('scan')):return
    cols=column_groups(page,region)
    if min(map(len,cols))<44:return
    grouped=[line for col in cols for line in col]
    if (max(l.box.bottom for l in grouped)<.9*page.height or
            sum(bool(re.search(r'\b(?:19|20)\d\d[a-z]?\b',l.text))for l in grouped)<9 or
            any(t.rotated or t.inline_math or t.field_fill or t.confidence is not None
                for l in grouped for t in l.tokens)):return
    if any(sum(l.box.left-min(x.box.left for x in col)>5 for l in col)<7 for col in cols):return
    if sum(len(t.text.strip())for line in page.lines for t in line.tokens)!=sum(
            len(t.text.strip())for line in grouped for t in line.tokens):return
    for line in grouped:
        for t in line.tokens:
            if t.font=='Times New Roman' and len(t.text)==1:_measure(t)
    page.labels=grouped
    page.lines=[]
    page.regions.remove(region)
    page.regions.append(dict(type='parallel-layout',reason='reference-baselines'))
    page.warnings.append('密集双栏参考文献已按原始行定位，修改长段文字时请检查换行。')


def pair_map(page):
    """Only pair complete rows of independently editable grids, with real gutters."""
    if (page.fields or page.rotation or len(page.tables)<2 or len(page.tables)%2
            or len(page.tables)>12 or page.labels or page.mode not in ('text','mixed')):return {}
    grids=sorted(page.tables,key=lambda g:(round(g.box.top),g.box.left))
    pairs={}
    prior=0
    for i in range(0,len(grids),2):
        a,z=sorted(grids[i:i+2],key=lambda g:g.box.left)
        if (min(a.box.top,z.box.top)<prior or abs(a.box.top-z.box.top)>.85
             or a.box.right+9>z.box.left or z.box.right>page.width-4 or a.box.left<4):return {}
        for g in (a,z):
            if (g.origin!='vector' or g.continued or g.rows<2 or g.cols<2 or
                    any(c.nested or c.pictures or any(t.rotated or t.confidence is not None for t in c.tokens)
                        for c in g.cells.values()) or sum(bool(c.text) for c in g.cells.values())<4):return {}
        prior=max(a.box.bottom,z.box.bottom)
        if any(l.box.top<prior-1 and l.box.bottom>min(a.box.top,z.box.top)+1 for l in page.lines):return {}
        pairs[id(grids[i])]=(a,z);pairs[id(grids[i+1])]=None
    return pairs


def pair(doc,left,right,width):
    from .writer import tag,table,spacer
    from docx.shared import Pt
    from docx.oxml.ns import qn
    host=doc.add_table(1,2)
    host.autofit=False
    cut=(left.box.right+right.box.left)/2
    margins=tag('tblCellMar')
    for side in ('left','right','top','bottom'):margins.append(tag(side,type='dxa',w=0))
    host._tbl.tblPr.find(qn('w:tblLayout')).addnext(margins)
    for j,(grid,origin,w) in enumerate(((left,0,cut),(right,cut,width-cut))):
        cell=host.cell(0,j)
        cell.width=host.columns[j].width=Pt(w)
        spacer(cell.paragraphs[0],1)
        table(cell,grid,dict(x=-origin-1.5,tight=.97))
        spacer(cell.paragraphs[-1],1)
    return max(left.box.h,right.box.h)+2


def dense_data(grid):
    return (grid.origin=='vector' and not grid.continued and grid.rows>=25 and grid.cols>=5
            and median(b-a for a,b in zip(grid.ys,grid.ys[1:]))<12
            and not any(c.pictures or c.nested or any(t.rotated or t.confidence is not None for t in c.tokens)
                        for c in grid.cells.values()))


def split_values(g):
    """Reinstate numeric cells only when both coordinates and repeated occupancy agree."""
    if not dense_data(g):return 0
    additions={}
    removed=set()
    for k,cell in g.cells.items():
        if (cell.row<1 or cell.across<3 or cell.down<2 or len(cell.tokens)<8
                or not re.fullmatch(r'[0-9*.,\s%+()\-−–—/]+',cell.text)):continue
        block={(i,j):[] for i in range(cell.row,cell.row+cell.down)
                        for j in range(cell.col,cell.col+cell.across)}
        for t in cell.tokens:
            row=bisect_right(g.ys,t.box.y)-1
            col=bisect_right(g.xs,t.box.x)-1
            if ((row,col) not in block or t.inline_math or t.field_fill
                or t.text.strip() and (t.box.left<g.xs[col]-.6 or t.box.right>g.xs[col+1]+.6)):break
            block[row,col].append(t)
        else:
            live={pos for pos,ts in block.items()if any(t.text.strip()for t in ts)}
            if (len(live)<.64*len(block) or len({a for a,z in live})<2
                    or len({z for a,z in live})<3 or any(p!=k and p in g.cells for p in block)):continue
            removed.add(k)
            for (i,j),ts in block.items():
                sides={}
                for side,preserve in [('top',i==cell.row),('bottom',i==cell.row+cell.down-1),
                                      ('left',j==cell.col),('right',j==cell.col+cell.across-1)]:
                    if preserve and cell.borders and side in cell.borders:sides[side]=cell.borders[side]
                additions[i,j]=Cell(i,j,tokens=ts,fill=cell.fill,borders=sides)
    if removed:
        g.cells={k:c for k,c in g.cells.items()if k not in removed}
        g.cells.update(additions)
    return len(additions)


def classify(page,pg):
    if page.fields or page.rotation or pg.rotation or any(pg.cropbox[:2]) or page.mode not in ('text','mixed'):return
    if any(r.get('type') in ('image-ocr','editable-math','diagonal-watermark','native-zones') for r in page.regions):return
    if len(page.tables)==1:
        g=page.tables[0]
        if (g.origin=='vector' and not g.continued and g.box.h>.64*page.height and not pg.images
                and len(g.cells)>60 and not any(c.nested or c.pictures for c in g.cells.values())):
            count=sum(not c['upright'] for c in pg.chars)
            if (count>180 and len(pg.lines)>=30 and len(pg.chars)<6000 and
                    all(c.get('upright',True) or (c.get('matrix') and c['matrix'][1]*c['matrix'][2]<0
                         and abs(c['matrix'][0])+abs(c['matrix'][3])<.005) for c in pg.chars)):
                return 'rotated-figure'
    if (2<=len(page.tables)<=5 and len(pg.rects)>=60 and len(pg.lines)>=55
            and all(g.origin=='vector' and not g.continued and g.cols>=14 and g.box.h<.19*page.height
                    and not any(c.pictures or c.nested for c in g.cells.values())
                    and sum(bool(c.text)for c in g.cells.values())<=.19*len(g.cells)for g in page.tables)):
        bars=[r for r in pg.rects if r.get('fill')and 1<r['width']<22 and r['height']>4]
        if len(bars)>=25 and all(any(g.box.contains((r['x0']+r['x1'])*.5,(r['top']+r['bottom'])*.5,3)
                  for r in bars) or g.rows==1 and g.cols>20 for g in page.tables):return 'sparse-plots'


def recover(page,pg,raster,tokens,dpi,render,encode):
    from .series_panels import _apply
    import cv2
    import pypdfium2 as pdf
    route=classify(page,pg)
    if not route:
        for g in page.tables:
            n=split_values(g)
            if n:page.regions.append(dict(type='restored-data',cells=n))
        return
    if any(t.inline_math or t.field_fill or t.confidence is not None for t in tokens):return
    demo=replace(page,labels=[],pictures=[],warnings=page.warnings[:],review=page.review[:],
                 regions=[s for s in page.regions if s['type']not in ('source-panel','reading-columns','section-fit')])
    if route=='rotated-figure':
        demo.regions.append(dict(type='vertical-figure'))
    def draw(*args,**kw):
        if not slanted or not kw.get('hide_text'):return render(*args,**kw)
        seen=[]
        def keep(obj):
            matrix=obj.get_matrix()
            if abs(matrix.a)>.01 and .25<abs(matrix.b/matrix.a)<4:
                seen.append(1)
                return True
            return False
        kw['keep_text']=keep
        pixels=render(*args,**kw)
        if not seen:raise ValueError('unconfirmed tilted labels')
        return pixels
    slanted=set()
    if route=='sparse-plots':
        slanted={(round(r['x0'],2),round(r['top'],2))for r in pg.chars
                  if r.get('matrix') and abs(r['matrix'][0])>.01
                  and .25<abs(r['matrix'][1]/r['matrix'][0])<4}
        if slanted:
            if len(slanted)>.2*len(tokens):return
            tokens=[t for t in tokens if (round(t.box.left,2),round(t.box.top,2))not in slanted]
            demo.warnings.append('斜向坐标标签按图形保留，请核对图例和数值。')
    try:
        _apply(pg,raster,demo,tokens,dpi,draw,encode,('partition',[]),sheet=True,retained=[])
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        return
    if not demo.pictures or not demo.labels:return
    demo.regions.append(dict(type='parallel-layout',reason=route))
    for key in ('labels','lines','pictures','tables','regions','review','warnings'):
        setattr(page,key,getattr(demo,key))
