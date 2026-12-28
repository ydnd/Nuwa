"""Bounded artwork and native type on at-risk digital pages in faithful mode.

Keep live prose separate from unresolved glyphs. Work on detached lists until
the page's ownership and the rendered layer have both been checked.
"""
from collections import Counter
from ctypes import create_string_buffer, c_ushort, c_int, byref
from dataclasses import replace
from functools import lru_cache
import re
import unicodedata

import cv2
import numpy as np
import pypdfium2 as pdf
from PIL import ImageFont

from .geometry import as_lines
from .model import Box, Line, Picture


def _box(o):
    return Box(o['x0'], o['top'], o['x1'], o['bottom'])


def _covered_title(raster,page,tokens,render,*,extent=.09):
    """Some slide masters have a hidden header under an opaque title strip.
    Only omit a unique, matched glyph run if toggling it changes zero pixels.
    """
    band = Box(0,0,page.width,extent*page.height)
    runs = [t for t in tokens if t.box.bottom<band.bottom and t.text.strip()]
    if not runs or len(runs)>200:
        return set()
    if not any(a.box.overlap(b.box)>.35 for i,a in enumerate(runs) for b in runs[i+1:]):
        return set()
    rotation=raster.get_rotation()
    if rotation not in (0,90):return set()
    crop=raster.get_bbox()
    text=raster.get_textpage()
    removed=set()
    try:
        # In a rotated PDF, object bounds are in unrotated user space.
        # Verify invisibility against the complete visible page in this case.
        clip=None if rotation else band
        original=render(raster,180,clip=clip)
        for obj in raster.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT]):
            if obj.level:
                continue
            x,y,r,t=obj.get_bounds()
            top,bottom=(x-crop[0],r-crop[0]) if rotation else (crop[3]-t,crop[3]-y)
            if top<0 or bottom>band.bottom:
                continue
            count=pdf.raw.FPDFTextObj_GetText(obj,text,None,0)
            if not 8<=count<=402 or count%2:continue
            buf=(c_ushort*(count//2))()
            if pdf.raw.FPDFTextObj_GetText(obj,text,buf,count)!=count:continue
            visible=''.join(bytes(buf).decode('utf-16-le').rstrip('\0').split())
            row=''.join(t.text for t in runs)
            if not visible or row.count(visible)!=1 or len(row)!=len(runs):continue
            pos=row.index(visible)
            state=c_int()
            if not pdf.raw.FPDFPageObj_GetIsActive(obj,byref(state)) or not state.value:continue
            if not pdf.raw.FPDFPageObj_SetIsActive(obj,False):continue
            try:
                if np.array_equal(original,render(raster,180,clip=clip)):
                    removed.update(id(t) for t in runs[pos:pos+len(visible)])
            finally:
                pdf.raw.FPDFPageObj_SetIsActive(obj,True)
    finally:
        text.close()
    return removed


def _swatches(grids,page,layer):
    """Use the true rendered fill only for uniformly painted, nonwhite cells."""
    h,w=layer.shape[:2]
    for g in grids:
        for c in g.cells.values():
            if not c.fill:continue
            b=g.bounds(c)
            patch=layer[max(0,round((b.top+1)*h/page.height)):round((b.bottom-1)*h/page.height):3,
                        max(0,round((b.left+1)*w/page.width)):round((b.right-1)*w/page.width):3]
            if patch.size<36:continue
            rgb=patch[patch.shape[0]//2,patch.shape[1]//2]
            if max(rgb)-min(rgb)>=10 and np.mean(np.all(patch==rgb,axis=2))>.85:
                c.fill=bytes(rgb[::-1]).hex().upper()


@lru_cache(maxsize=8)
def _font(name):
    try:
        return ImageFont.truetype(name,128)
    except OSError:
        return None


@lru_cache(maxsize=2048)
def _em(name, text):
    font = _font(name)
    return font.getlength(text)/128 if font else None


def _measure(token):
    if token.font=='Times New Roman':
        face = 'times'+('bi' if token.bold and token.italic else
                        'bd' if token.bold else 'i' if token.italic else '')+'.ttf'
    elif token.font=='Calibri':
        face = 'calibrib.ttf' if token.bold else 'calibri.ttf'
    elif token.font=='Consolas':
        face = 'consola.ttf'
    else:
        return
    unit = _em(face,token.text)
    if unit:
        token.measured_advance = unit*round(2*token.size)*.5


def _islands(layer, page, encode, handout=False, *, plots=False, tint=None, area_limit=.34):
    """Separate the visible paint. Bound both picture count and covered area."""
    h, w = layer.shape[:2]
    sx, sy = w/page.width, h/page.height
    mask = cv2.bitwise_not(cv2.inRange(layer, (248,248,248), (255,255,255)))
    if plots:
        if tint is not None:
            mask[cv2.inRange(layer,tint,tint)!=0]=0
        # Hairline crop marks at the media box otherwise connect all plots
        # into a single page-sized bounding box.
        border=max(1,round(min(sx,sy)*1.2))
        mask[:border,:]=mask[-border:,:]=0
        mask[:,:border]=mask[:,-border:]=0
    if handout:
        # Ignore trim around two stacked slides when finding connected regions.
        mask[:, :round(sx*4)] = 0
        mask[:, -round(sx*4):] = 0
        mask[:round(sy*3), :] = 0
        mask[-round(sy*3):, :] = 0
        rules = np.where(np.count_nonzero(mask,axis=1) > w*.90)[0]
        mask[rules] = 0
    k = np.ones((2*round(sy)+1, 2*round(2.5*sx)+1),np.uint8)
    count,_,boxes,_ = cv2.connectedComponentsWithStats(cv2.dilate(mask,k))
    if count > 301:
        return []
    pictures = []
    total = 0
    for x,y,cw,ch,ink in sorted(boxes[1:].tolist(),key=lambda v:-v[2]*v[3]):
        if cw*ch > area_limit*w*h:
            return []
        b = Box(x/sx,y/sy,(x+cw)/sx,(y+ch)/sy)
        if any(b.overlap(p.box)>.999 for p in pictures):
            continue
        total += cw*ch
        if total > max(.66,area_limit)*w*h or len(pictures)>=120:
            return []
        clip = np.ascontiguousarray(layer[y:y+ch,x:x+cw])
        pictures.append(Picture(b,encode(clip),'native-detail'))
    if handout and pictures and len(rules):
        for ys in np.split(rules,np.where(np.diff(rules)>1)[0]+1):
            if 0<len(ys)<=sy*3 and .45*h<ys[0]<.55*h:
                y0,y1=int(ys[0]),int(ys[-1])+1
                pictures.append(Picture(Box(0,y0/sy,page.width,y1/sy),
                                        encode(layer[y0:y1]),'native-detail'))
    return pictures


def _boundaries(text):
    parts = []
    gaps = set()
    for c in unicodedata.normalize('NFKC',text):
        if c.isspace():
            gaps.add(len(parts))
        else:
            parts.append(c)
    return ''.join(parts),gaps


def _space(tokens, reference):
    """Combine a unique PDFium text match with the visible inter-glyph gaps."""
    source, breaks = reference
    normalized = [_boundaries(t.text)[0] for t in tokens]
    text = ''.join(normalized)
    offset = source.find(text) if len(text)>=8 else -1
    matched = offset>=0 and source.find(text,offset+1)<0
    out = []
    for t,s in zip(tokens,normalized):
        if out and t.text.strip() and out[-1].text.strip():
            prev = out[-1]
            gap = t.box.left-prev.box.right
            em = min(t.size,prev.size)
            alpha = t.text[0].isalpha() or prev.text[-1].isalpha()
            if (alpha or prev.text[-1] in ',.:;!?)') and (
                    (matched and offset in breaks and .07*em <= gap <= 1.3*em)
                    or (not matched and .17*em <= gap <= 1.1*em)):
                out.append(replace(t,text=' ',box=Box(prev.box.right,t.box.top,t.box.left,t.box.bottom)))
        out.append(t)
        offset += len(s)
    return out


def _parts(tokens, reference=None, split=1.15):
    for row in as_lines(tokens):
        part = []
        for token in row.tokens:
            if part and token.box.left-part[-1].box.right > split*min(token.size,part[-1].size):
                if any(t.text.strip() for t in part):
                    yield _line(part,reference)
                part = []
            part.append(token)
        if part and any(t.text.strip() for t in part):
            yield _line(part,reference)


def _line(tokens, reference):
    b = tokens[0].box
    for t in tokens[1:]:
        b = b.union(t.box)
    return Line(b,_space(tokens,reference) if reference else tokens)


def _painted_grid(pg,page):
    """Require independent chart evidence, not just a rectangular grid."""
    bars = [r for r in pg.rects if r.get('fill') and 2<=r['width']<=26 and r['height']>=6]
    series = [_box(c) for c in pg.curves if c.get('stroke') and len(c.get('pts',()))>=6
              and c['width']>=75 and c['height']>=8]
    dots = sum(1 for r in pg.rects if r.get('fill') and 1<=r['width']<=5 and 1<=r['height']<=5)
    frames = [_box(o) for o in (*pg.rects,*pg.curves) if o.get('stroke')
              and o['width']>.94*page.width and .46*page.height<o['height']<.54*page.height]
    stacked = any(f.top<5 for f in frames) and any(f.bottom>page.height-5 for f in frames)
    if stacked and not page.tables and sum(s.w>.18*page.width and s.h>12 for s in series)>=2:
        return 'slides'
    if not page.tables:
        return None
    if (page.width>page.height and len(page.tables)>=2 and (len(series)>=2 or len(bars)>=12)
            and all(g.rows>=3 and g.cols>=3 and not any(c.text for c in g.cells.values())
                    for g in page.tables)
            and all(g.box.w<page.width*.42 for g in page.tables)):
        return 'chart-slide'
    if len(page.tables)>1 and any(g.rows>=3 and sum(bool(c.text) for c in g.cells.values())>=6
                                  and not _bar_grid(g,bars) for g in page.tables):
        if (sum(_bar_grid(g,bars) for g in page.tables)>=2
            or (len(series)>=2 and all(not any(g.box.overlap(s)>.1 for g in page.tables) for s in series))):
            return 'mixed-panel'
    if stacked and (len(bars)>=15 or dots>=25):
        # Protect unrelated populated grids on a slide. Every grid must also
        # overlap a plotted series or many aligned bars/scatter markers.
        for g in page.tables:
            inside = sum(g.box.contains(_box(r).x,_box(r).y,2) for r in bars)
            points = sum(g.box.contains(_box(r).x,_box(r).y) for r in pg.rects
                         if r.get('fill') and 1<=r['width']<=5 and 1<=r['height']<=5)
            if inside<4 and points<20 and not any(s.overlap(g.box)>.20 for s in series):
                return None
        return 'slides'
    if len(page.tables)!=1:
        return None
    g = page.tables[0]
    b = g.box
    inside = [_box(r) for r in bars if _box(r).overlap(b)>.96]
    if (b.w<.48*page.width and g.cols>=3 and g.rows>=3 and
            not any(c.text for c in g.cells.values()) and
            sum(s.w>.70*b.w and s.overlap(b)>.9 for s in series)>=2):
        return 'series'
    if (b.w<.48*page.width and g.cols>=5 and g.rows>=4 and len(inside)>=6
            and len({round(r.x) for r in inside})>=5
            and any(s.w>.65*b.w and s.overlap(b)>.94 for s in series)):
        return 'series'
    panels = [_box(c) for c in pg.curves if c.get('fill') and c['width']>.30*page.width
              and c['height']>.12*page.height]
    if (b.w<.46*page.width and sum(bool(c.text) for c in g.cells.values())>=6
            and any(b.overlap(p)>.98 for p in panels)
            and any(b.overlap(p)<.05 and abs(p.top-b.top)<.09*page.height for p in panels)):
        return 'panels'
    return None


def _bar_grid(grid,bars):
    if grid.cols<10 or grid.rows<5:
        return False
    labels=''.join(c.text for c in grid.cells.values())
    if not re.fullmatch(r'[\s\d.,＋+−%％-]{0,60}',labels):
        return False
    inside=[_box(r) for r in bars if _box(r).overlap(grid.box)>.92]
    return len(inside)>=10 and len({round(b.x) for b in inside})>=5


def _dual(page, tokens):
    """Find a sustained gutter, also below a full-width heading."""
    cut = page.width/2
    first = [l for l in page.regions if l['type']=='reading-columns' and l.get('columns')==2]
    if first:
        cut = first[0]['cuts'][0]
    parts = [t for t in tokens if .33*page.height<t.box.y<.85*page.height and t.text.strip()]
    for side in (False,True):
        group = [t for t in parts if (t.box.x<cut)==side]
        if len(group)<180 or len(as_lines(group))<12:
            return None
    if sum(t.box.left<=cut+2 and t.box.right>=cut-2 for t in parts)>4:
        return None
    return cut


def _paper(pg,page,tokens):
    if page.tables or len(tokens)<500 or sum(t.text==' ' for t in tokens)>len(tokens)*.01:
        return None
    fonts = Counter(t.font for t in tokens)
    if sum(cnt for name,cnt in fonts.items() if name.startswith(('NimbusRom','CMR'))) < len(tokens)*.5:
        return None
    broken = {t.font for t in tokens if t.text.startswith('(cid:')}
    nimbus = sum(cnt for name,cnt in fonts.items() if name.startswith('NimbusRom'))>len(tokens)*.5
    math = {name for name in fonts if re.match(r'^(?:CM(?:MI|SY|EX)|MS[AB]M|stmary)', name)
            or (name.startswith('CMR') and (nimbus or name in ('CMR5','CMR6','CMR7','CMR8')))}
    opaque = math | broken
    if not opaque or sum(fonts[f] for f in opaque)>.28*len(tokens):
        return None
    if any(any(t.text.startswith('(cid:') for t in tokens if t.font==f)
           and fonts[f]>len(tokens)*.15 for f in broken):
        return None
    cut = _dual(page,tokens)
    # Only recover isolated single-column cases with actual corrupt symbols.
    if cut is None and not broken:
        return None
    return cut,opaque,broken


def _layout(tokens,cut,reference,obstacles):
    """Keep paragraphs in flow. Only use anchored runs near interrupted baselines."""
    cols = [[],[]] if cut else [[]]
    floating = []
    for t in tokens:
        if any(b.contains(t.box.x,t.box.y) for b in obstacles):
            floating.append(t)
        else:
            cols[int(bool(cut) and t.box.x>=cut)].append(t)
    labels = list(_parts(floating,reference,.82))
    flow = []
    for group in cols:
        for row in as_lines(group):
            split = list(_parts(row.tokens,reference))
            if len(split)>1:
                labels.extend(split)
            elif split:
                flow.append(split[0])
    flow.sort(key=lambda l:l.box.top)
    return flow,labels


def _repair(pg,raster,page,tokens,dpi,render,encode,arabic_edit=False):
    from .extract import font_name
    route = _painted_grid(pg,page)
    plan = None
    if not route and page.tables and not arabic_edit:
        from .layout_recovery import panel_plan
        plan=panel_plan(pg,page)
        if not plan:
            from .plot_layers import plan as plot_plan
            plan=plot_plan(pg,page)
        if plan:route=plan[0]
    paper = None if route else _paper(pg,page,tokens)
    if not route and not paper:
        return
    keep_grid = route in ('panels','mixed-panel') or bool(plan)
    kept = plan[1] if plan else page.tables
    plots=route in ('line-plots','horizontal-plots','plot-panel')
    if route and any(g.origin!='vector' or any(c.nested or (c.pictures and not plots) for c in g.cells.values())
                     for g in page.tables):
        return
    covered=_covered_title(raster,page,tokens,render) if route=='chart-slide' else set()
    if covered:
        tokens=[t for t in tokens if id(t) not in covered]
    if keep_grid:
        if route=='mixed-panel':
            bars=[r for r in pg.rects if r.get('fill') and 2<=r['width']<=26 and r['height']>=6]
            kept=[g for g in page.tables if not _bar_grid(g,bars)]
        occupied = {id(t) for g in kept for c in g.cells.values() for t in c.tokens}
        tokens = [t for t in tokens if id(t) not in occupied]
    if page.footer:
        footer = set(map(id,page.footer.tokens))
        tokens = [t for t in tokens if id(t) not in footer]
    opaque = set()
    broken = set()
    blocks = []
    reference = None
    cut = None
    if paper:
        cut,opaque,broken = paper
        # A numbered large-operator display can contain regular text objects
        # from the body font. Retain them inside the same isolated formula.
        for token in tokens:
            if token.font.startswith('CMEX') and cut and token.box.y>.85*page.height:
                left,right = (0,cut) if token.box.x<cut else (cut,page.width)
                box = Box(left,token.box.y-19,right,token.box.y+20)
                if sum(t.text.isalpha() and t.font not in opaque and box.contains(t.box.x,t.box.y)
                       for t in tokens)<=8:
                    blocks.append(box)
        if cut and len(pg.curves)>=10:
            for obj in pg.curves:
                b = _box(obj)
                if b.w>=25 and b.h>=20 and b.top<page.height*.35 and b.left>cut and obj.get('stroke'):
                    blocks.append(Box(cut,b.top-2,page.width,b.bottom+2))
        text = raster.get_textpage()
        try:
            reference = _boundaries(text.get_text_bounded())
        finally:
            text.close()
        if len(reference[1])<20:
            return
    elif route=='series':
        cut = _dual(page,tokens)
        if cut is None:
            return
    # Nested forms report object bounds in their local coordinate system.
    # Crop a confirmed island from the final display instead. Never infer
    # page-space locations from untransformed object coordinates.
    if blocks:
        merged = []
        for box in sorted(blocks,key=lambda a:a.top):
            if merged and box.overlap(merged[-1]):
                merged[-1] = merged[-1].union(box)
            else:
                merged.append(box)
        blocks = merged
        if any(t.box.overlap(box)>.08 and not box.contains(t.box.x,t.box.y)
               for box in blocks for t in tokens):
            return
    rtl = []
    if arabic_edit and paper and opaque=={'xnsh14'} and not blocks:
        from .arabic_tex import transcribe
        rtl=transcribe(pg)
    found = set()
    def retain(obj):
        font = pdf.raw.FPDFTextObj_GetFont(obj)
        buf = create_string_buffer(256)
        if not font or not 0<pdf.raw.FPDFFont_GetBaseFontName(font,buf,len(buf))<=len(buf):
            raise ValueError('Cannot resolve painted font')
        name = font_name(buf.value.decode('latin1'))
        if name in opaque:
            found.add(name)
            return True
        return False
    layer = render(raster,min(dpi,216),hide_text=True,strict_hide=True,keep_text=retain if paper and not rtl else None)
    if not rtl and opaque-found:
        return
    if blocks:
        h,w=layer.shape[:2]
        for b in blocks:
            target = layer[round(b.top*h/page.height):round(b.bottom*h/page.height),
                           round(b.left*w/page.width):round(b.right*w/page.width)]
            full = render(raster,min(dpi,216),clip=b)
            if full.shape!=target.shape or not full.size:
                return
            target[:] = full
    tint=None
    if plots:
        from .plot_layers import paper_colour
        tint=paper_colour(pg,page,layer)
        # Retained native cells own their embedded icons. Do not also paint
        # them into the page-anchored background behind the same cells.
        h,w=layer.shape[:2]
        for grid in kept:
            if (route=='line-plots' and all(not c.pictures and not c.nested and
                    c.fill in ('','FFFFFF') for c in grid.cells.values())):
                # The native grid already owns these rules. Painting them
                # twice makes even a small vertical shift cross out a row.
                b=grid.box
                layer[max(0,round((b.top-1)*h/page.height)):round((b.bottom+1)*h/page.height),
                      max(0,round((b.left-1)*w/page.width)):round((b.right+1)*w/page.width)]=tint or (255,255,255)
            for cell in grid.cells.values():
                for pic in cell.pictures:
                    b=pic.box
                    layer[max(0,round(b.top*h/page.height)):round(b.bottom*h/page.height),
                          max(0,round(b.left*w/page.width)):round(b.right*w/page.width)]=tint or (255,255,255)
    pictures = _islands(layer,page,encode,route=='slides',plots=plots,tint=tint)
    if not pictures and not rtl:
        return
    marks = []
    live = []
    faces = {(round(c['x0'],2),round(c['top'],2)):c for c in pg.chars}
    for t in tokens:
        if t.font in opaque or any(b.contains(t.box.x,t.box.y) for b in blocks):
            marks.append(t)
            continue
        char = faces.get((round(t.box.left,2),round(t.box.top,2)),{})
        face = char.get('fontname','').split('+')[-1]
        if t.text.startswith('(cid:') or '\ufffd' in t.text:
            return
        if paper:
            font = 'Consolas' if t.font.startswith('Inconsolata') else 'Times New Roman'
            t = replace(t,font=font,bold=t.bold or face.startswith(('NimbusRomNo9L-Medi','CMBX')),
                        italic='Ital' in face or 'CMTI' in face,
                        text=unicodedata.normalize('NFKC',t.text) if t.text in 'ﬀﬁﬂﬃﬄ' else t.text)
        elif t.font=='MS':
            from .tables import color_hex
            colour = t.color
            if color_hex(char.get('non_stroking_color'))=='FFFFFF':
                h,w = layer.shape[:2]
                y,x = min(h-1,int(t.box.y*h/page.height)),min(w-1,int(t.box.x*w/page.width))
                if layer[y,x].mean()<180:
                    colour='FFFFFF'
            t = replace(t,font='MS Gothic',color=colour)
        elif t.font=='FuturaStd':
            t = replace(t,font='Calibri',bold=t.bold or 'Heavy' in face)
        elif route=='cards' and t.font=='Wingdings' and t.text=='⚫':
            t=replace(t,font='Segoe UI Symbol')
        elif ((plots and face.startswith(('OpenSans','Myriad','Poppins'))) or
              (route=='mixed-panel' and face.startswith('Myriad')) or
              (route=='multipanel' and face.startswith(('Myriad','Akzidenz','OpenSans')))):
            t = replace(t,font='Calibri',bold=t.bold or 'Bold' in face)
        elif t.font=='Wingdings' and t.text=='\uf06c':
            t = replace(t,text='●',font='Arial')
        if (plots or route in ('chart-slide','mixed-panel','multipanel','cards')) and t.color=='182943':
            from .tables import color_hex
            if color_hex(char.get('non_stroking_color'))=='FFFFFF':
                h,w=layer.shape[:2]
                if layer[min(h-1,int(t.box.y*h/page.height)),min(w-1,int(t.box.x*w/page.width))].mean()<182:
                    t=replace(t,color='FFFFFF')
        live.append(t)
    if not live or paper and not marks:
        return
    if paper:
        # Pieces next to math must remain at their original x coordinate.
        affected = [Box(0 if not cut or t.box.x<cut else cut,t.box.y-t.size*.55,
                        page.width if not cut or t.box.x>=cut else cut,t.box.y+t.size*.55)
                    for t in marks if t.font in opaque]
        if cut:
            edges = [t.box.y for t in live if t.box.left<=cut+1 and t.box.right>=cut-1]
            affected.extend(Box(0,y-5,page.width,y+5) for y in edges)
        flow,labels = _layout(live,cut,reference,affected)
    elif route=='series':
        box = page.tables[0].box
        side = (0,cut) if box.x<cut else (cut,page.width)
        protected = [Box(0,0,page.width,page.height*.13),
                     Box(side[0],box.top-50,side[1],box.bottom+12)]
        flow,labels = _layout(live,cut,None,protected)
    elif plots:
        from .plot_layers import plot_labels
        flow,labels=[],list(plot_labels(live,faces))
    else:
        flow,labels = [],list(_parts(live,split=.65))
    if len(labels)>(260 if plots else 190) or (paper and len(flow)<10):
        return
    if paper or route=='series' or plots:
        for line in flow+labels:
            for t in line.tokens:
                _measure(t)
    if sum(len(t.text.strip()) for t in live)!=sum(len(t.text.strip()) for l in flow+labels for t in l.tokens):
        return
    # CMEX delimiters can have a large depth below the ink's actual baseline.
    if paper and not rtl and any(not any(pic.box.contains(t.box.x,t.box.y,6) or
                     (t.font.startswith('CMEX') and pic.box.contains(t.box.x,t.box.top,2)) for pic in pictures)
                     for t in marks if t.text.startswith('(cid:')):
        return
    meta=dict(type='native-zones',route=route or 'paper',painted=len(marks),
              anchored=len(labels),columns=2 if cut else 1,cut=cut,
              resolved_spaces=sum(t.text==' ' for l in flow+labels for t in l.tokens))
    # Commit only a fully formed representation, with a single owner per glyph.
    page.regions = [r for r in page.regions if r['type'] not in ('reading-columns','image','vector-background')]
    page.regions.append(meta)
    if cut and flow:
        page.regions.append(dict(type='reading-columns',first=0,end=len(flow),cuts=[cut],
                                 columns=2,native_zones=True))
    page.tables = kept if keep_grid else []
    if plots or route in ('mixed-panel','multipanel','cards'):
        _swatches(kept,page,layer)
    if tint is not None:
        from .plot_layers import fill_gaps
        strips=fill_gaps(page,pictures,encode(np.array([[tint]],dtype=np.uint8)))
        if strips:
            meta['paper_fill']=bytes(tint[::-1]).hex().upper()
            pictures[:0]=strips
    if route=='line-plots':
        from .plot_layers import align_columns
        for grid in kept:align_columns(grid)
    if route=='multipanel':
        for grid in kept:
            for cell in grid.cells.values():
                cell.tokens=[replace(t,font='Calibri') if t.font=='OpenSans' else t for t in cell.tokens]
    if covered:
        meta['covered_chars']=len(covered)
    page.lines,page.labels,page.pictures = flow,labels,pictures
    if rtl:
        page.labels.extend(rtl)
        meta.update(rtl_lines=len(rtl),painted=0,anchored=len(page.labels))
        page.warnings.append('阿拉伯文按字形和点号位置转写，请对照原稿核对拼写、连字及词间空格。')
        for line in rtl:
            page.review.append(dict(reason='source-content-review',bbox=list(line.box),text=line.text))
    elif marks:
        page.warnings.append('复杂符号、缺少映射的字形或图内文字按局部原图保留，请核对。')
        page.review.append(dict(reason='source-content-review' if broken else 'formula-verify',
                                bbox=list(marks[0].box),text='局部原图，请对照 PDF 核对'))
    elif route:
        page.warnings.append('图表保留为图形和定位文字，修改后请核对标签位置。')


def recover(pg,raster,page,tokens,dpi,render,encode,*,arabic_edit=False):
    if (page.mode not in ('text','mixed') or not page.lines or page.rotation or pg.rotation
            or pg.cropbox!=pg.mediabox or any(pg.cropbox[:2]) or max(page.width,page.height)>1584
            or page.fields or page.labels or not 100<=len(tokens)<=10000
            or any(p.kind not in ('image','header-rule','vector-background') for p in page.pictures)
            or any(t.confidence is not None or t.rotated or t.field_fill or t.inline_math for t in tokens)):
        return
    try:
        _repair(pg,raster,page,tokens,dpi,render,encode,arabic_edit)
    except (ValueError,OverflowError,RuntimeError,pdf.PdfiumError,cv2.error):
        page.warnings.append('局部图形无法安全分离，请核对图表或公式。')
