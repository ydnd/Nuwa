"""Recover fixed-pitch rows and isolated non-text artwork in digital PDFs."""
from statistics import median

import cv2
import pypdfium2 as pdf
from .model import Box,Picture


def fixed_pitch(page):
    if (page.fields or page.labels or page.tables or page.rotation or page.mode!='text'
            or len(page.lines)<10 or page.pictures):return
    targets=[]
    for line in page.lines:
        tokens=line.tokens
        if len(tokens)<60 or line.box.w<.66*page.width:continue
        if (line.equation or line.rtl or any(t.font not in ('CourierNewPSMT','CourierNewPS-BoldMT','Courier New',
               'Courier','Courier-Bold') or t.confidence is not None or t.inline_math or t.field_fill
               or t.rotated or len(t.text)!=1 or not t.text.isascii() for t in tokens)):continue
        if sum(t.text==' ' for t in tokens)<len(tokens)*.18:continue
        steps=[b.box.left-a.box.left for a,b in zip(tokens,tokens[1:])]
        step=median(steps)
        if not (.55*line.size<step<.66*line.size and
                sum(abs(x-step)<.08*step for x in steps)>.97*len(steps)):continue
        targets.append(line)
    if len(targets)<max(8,.65*len(page.lines)):return
    for line in targets:
        # Measure the actual advance in half-point Word sizes. The small
        # guard absorbs rounding over hundreds of spaces in a single run.
        for token in line.tokens:
            token.font='Courier New'
            token.measured_advance=round(token.size*2)*.5*.60*1.024
    page.regions.append(dict(type='fixed-pitch-rows',rows=len(targets)))


def facing_tables(doc,page):
    """Let native tables on opposite halves occupy the same height."""
    from .writer import table,spacer,tag
    from docx.shared import Pt
    from docx.oxml.ns import qn
    half=page.width/2
    host=doc.add_table(rows=1,cols=2)
    host.autofit=False
    margins=tag('tblCellMar')
    for side in ('left','right','top','bottom'):
        margins.append(tag(side,w=0,type='dxa'))
    host._tbl.tblPr.find(qn('w:tblLayout')).addnext(margins)
    for i,g in enumerate(sorted(page.tables,key=lambda v:v.box.left)):
        cell=host.cell(0,i)
        host.columns[i].width=cell.width=Pt(half)
        spacer(cell.paragraphs[0],max(1,g.box.top-1))
        table(cell,g,{'x':-i*half,'tight':.96})
        spacer(cell.paragraphs[-1],1)
    spacer(doc.add_paragraph(),1)


def stacked_series(rects,width):
    """Evidence of many equally spaced, multi-colour stacks sharing a baseline."""
    from collections import defaultdict
    from .tables import color_hex
    groups=defaultdict(lambda:defaultdict(list))
    for r in rects:
        if not (r.get('fill') and 1<=r['width']<=24 and r['height']>=.6):continue
        col=color_hex(r.get('non_stroking_color'))
        if col in ('FFFFFF','000000',''):continue
        groups[round(r['width'],1)][round(r['x0'],1)].append((r['top'],r['bottom'],col))
    for w,stacks in groups.items():
        bases=defaultdict(list)
        for x,items in stacks.items():
            items.sort()
            if not 2<=len(items)<=20 or len({v[2] for v in items})<2:continue
            if any(abs(a[1]-b[0])>.4 for a,b in zip(items,items[1:])):continue
            for y in {round(v) for pair in items for v in pair[:2]}:
                bases[y].append(x)
        for xs in bases.values():
            if len(xs)<8 or max(xs)-min(xs)<.28*width:continue
            xs.sort()
            gaps=[b-a for a,b in zip(xs,xs[1:])]
            step=median(gaps)
            if w<=step+.2 and sum(abs(g-step)<.3 for g in gaps)>=.78*len(gaps):return True
    return False


def linked_nodes(lines,curves):
    """Small node markers connected by many distinct diagonal edges."""
    edges=[v for v in lines if v.get('stroke') and min(v['width'],v['height'])>1]
    if len(edges)<15:return False
    nodes=[((c['x0']+c['x1'])/2,(c['top']+c['bottom'])/2) for c in curves
           if c.get('stroke') and 2<=c['width']<=13 and abs(c['width']-c['height'])<.5]
    if not 8<=len(nodes)<=240:return False
    hits=set()
    for e in edges[:400]:
        for x,y in e.get('pts',())[:2]:
            for a,b in nodes:
                if abs(a-x)<7 and abs(b-y)<7:hits.add((a,b))
    return len(hits)>=8


def restore(pg,raster,page,tokens,dpi,render,encode):
    if (page.mode in ('text','mixed') and not page.fields and not pg.rotation
            and not any(pg.cropbox[:2]) and page.height>page.width and len(pg.curves)>=4
            and len(page.tables)==1 and any(r.get('type')=='image-ocr' for r in page.regions)):
        # Retain OCR for the upper panel. The lower panel can still contain
        # native connectors that were never part of the embedded image.
        lower=[Box(r['x0'],r['top'],r['x1'],r['bottom']) for r in pg.rects
               if r.get('fill') and .85*page.width<r['width']<=page.width and
               .30*page.height<r['height']<.44*page.height and r['top']>page.height*.5]
        if (len(lower)==1 and page.tables[0].box.bottom<lower[0].top
                and not any(p.box.overlap(lower[0])>0 for p in page.pictures)
                and not any(c['bottom']>lower[0].top for c in pg.images)
                and sum(c.get('fill') and c['width']>15 and c['height']>15 and
                        lower[0].contains(c['x0'],c['top'],2) for c in pg.curves)>=3):
            try:
                layer=render(raster,min(dpi,216),clip=lower[0],hide_text=True,strict_hide=True)
                if layer.size and layer.min()<200:
                    page.pictures.append(Picture(lower[0],encode(layer),'panel-background'))
                    page.regions.append(dict(type='panel-art',bbox=list(lower[0])))
            except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
                page.warnings.append('未能区分下半页连线和文字，请核对原图。')
        return
    if (page.mode not in ('text','mixed') or page.fields or page.rotation or page.labels or pg.rotation
            or any(pg.cropbox[:2]) or not 100<=len(tokens)<=7000 or max(page.width,page.height)>1250
            or any(r['type'] in ('reading-columns','section-fit','source-panel','native-zones',
                    'editable-math','image-ocr','fixed-pitch-rows') for r in page.regions)
            or any(p.kind not in ('header-rule','image') for p in page.pictures)
            or any(t.field_fill or t.confidence is not None or t.inline_math for t in tokens)):return
    if any(t.rotated for t in tokens):
        if any(not c.get('upright',True) and (not c.get('matrix') or
               abs(c['matrix'][0])+abs(c['matrix'][3])>.001 or c['matrix'][1]*c['matrix'][2]>=0)
               for c in pg.chars):return
    from .series_panels import _apply
    from .native_zones import _islands
    try:
        # Printed slide handouts have two separate, wide background plates.
        # Recover their connectors behind editable labels while leaving the
        # contents of an actual table in the normal Word document flow.
        if (page.height>page.width and len(pg.curves)>=4 and len(page.tables)==1
                and page.tables[0].origin=='vector' and not page.tables[0].continued
                and all(not c.nested and not c.pictures for c in page.tables[0].cells.values())
                and not any(t.rotated for t in tokens)):
            panels=sorted([Box(r['x0'],r['top'],r['x1'],r['bottom']) for r in pg.rects if
                    r.get('fill') and .85*page.width<r['width']<=page.width
                    and .30*page.height<r['height']<.44*page.height],key=lambda b:b.top)
            if (len(panels)==2 and panels[0].bottom<panels[1].top
                    and abs(panels[0].h-panels[1].h)<2
                    and page.tables[0].box.overlap(panels[0])>.99
                    and sum(c.get('fill') and c['height']>12 and c['width']>12 and
                            panels[1].contains(c['x0'],c['top'],2) for c in pg.curves)>=2):
                _apply(pg,raster,page,tokens,dpi,render,encode,('paired-handout',panels),
                       sheet=True,retained=page.tables)
                return
        # A small emblem built from paths doesn't show up in the PDF image list.
        # Preserve body paragraphs and table geometry for a header-only repair.
        if (not page.pictures and not page.tables and 9<=len(pg.curves)<=420 and not pg.images
                and max(c['bottom'] for c in pg.curves)<.16*page.height):
            layer=render(raster,min(dpi,216),hide_text=True,strict_hide=True)
            pics=_islands(layer,page,encode,plots=True)
            if pics and all(p.box.bottom<.21*page.height or p.box.h<3 for p in pics):
                page.pictures=pics
                page.regions.append(dict(type='header-art',pictures=len(pics)))
                return
        if len(pg.curves)>10000 or len(pg.lines)>2200 or len(pg.rects)>3800:return
        if not page.tables and not pg.images:
            if len(pg.rects)>=16 and stacked_series(pg.rects,page.width):
                _apply(pg,raster,page,tokens,dpi,render,encode,('stacked-series',[]),sheet=True)
                if page.labels:return
            if len(pg.lines)>=15 and len(pg.curves)>=8 and linked_nodes(pg.lines,pg.curves):
                # Keep the existing paragraphs and equations. Only restore
                # the edges and node markers beneath their editable text.
                layer=render(raster,min(dpi,216),hide_text=True,strict_hide=True)
                pics=_islands(layer,page,encode,plots=True)
                if pics and any(p.box.h>20 for p in pics):
                    page.pictures=pics
                    page.regions.append(dict(type='graph-connectors',pictures=len(pics)))
                    return
        if not page.tables and len(pg.curves)>=100 and any(
                r.get('fill') and r['width']>.44*page.width and
                .10*page.height<r['height']<.38*page.height and r['top']<.29*page.height
                for r in pg.rects):
            _apply(pg,raster,page,tokens,dpi,render,encode,('cover-art',[]),sheet=True)
            return
        diagonal=[v for v in pg.lines if min(v['width'],v['height'])>6 and
                  v['width']>.11*page.width and v['height']>.045*page.height]
        if not page.tables and not pg.images and len(diagonal)>=4 and len(pg.curves)>=5:
            _apply(pg,raster,page,tokens,dpi,render,encode,('sloped-lines',[]),sheet=True)
            return
        # Paired plots with labels inside the grid are easily mistaken for tables.
        axes=[t for t in tokens if t.rotated and t.text.strip()]
        panels=[r for r in pg.rects if r.get('fill') and .22*page.width<r['width']<.49*page.width
                and .10*page.height<r['height']<.35*page.height]
        if not (len(axes)>=15 and 2<=len(panels)<=12 and (len(pg.rects)>=100 or len(pg.lines)>=60)):return
        if any(g.origin!='vector' or g.continued or any(c.nested or c.pictures for c in g.cells.values())
               or sum(bool(c.text) for c in g.cells.values())>max(2,len(g.cells)*.14)
               or any(any(ch.isdecimal() for ch in c.text) for c in g.cells.values()) for g in page.tables):return
        _apply(pg,raster,page,tokens,dpi,render,encode,('paired-plots',[]),sheet=True)
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        page.warnings.append('未能区分图形和数据表，保留原有排版。')
