"""Route page and sub-page regions, keeping every visible object in page coordinates."""
from __future__ import annotations
import math
import hashlib
from copy import deepcopy
import re
from functools import lru_cache
from operator import itemgetter
import cv2
import numpy as np
import pypdfium2 as pdf

from .geometry import distribute
from .model import Box, Page, Picture, Token
from .ocr import red_mask,stamp_echoes
from .refine import numeric_runs,protect_signatures,review_grid,percent_ranges,printed_artwork
from .refine import split_cell_lines,missing_code_lines,trailing_ink
from .reread import check_prices,missing_heading,diagonal_labels
from .money import normalize_dots
from .quantity import circular_ink,ruled_columns,reread_quantities
from .tables import color_hex, mark_header, raster_tables, robust_tables, vector_tables, is_glyph_shading, is_highlight

_BAD=re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_FOLIO=re.compile(r"[-–—]?(?:\d{1,5}(?:/\d{1,5})?|[IVXLCDM]{1,7}|第\d{1,5}页(?:共\d{1,5}页)?)[-–—]?")


def safe_text(s):
    return _BAD.sub("",s)


def encode(img):
    ok, data=cv2.imencode(".png",img)
    if not ok:
        raise ValueError("PNG encoding failed")
    return data.tobytes()


def render(p,dpi,hide_text=False,clip=None,*,strict_hide=False,keep_text=None):
    scale=min(dpi/72,math.sqrt(24000000/(p.get_width()*p.get_height())),8000/max(p.get_size()))
    crop=(0,0,0,0)
    if clip is not None:
        width,height=p.get_size()
        w,h=math.ceil(width*scale),math.ceil(height*scale)
        # Mirror crop_image's pixel boundaries exactly, accounting for PDFium's
        # ceil rounding and left, bottom, right, top crop order.
        pixels=(round(clip.left*w/width),h-round(clip.bottom*h/height),
                w-round(clip.right*w/width),round(clip.top*h/height))
        if pixels[0]+pixels[2]>=w or pixels[1]+pixels[3]>=h:
            return np.empty((0,0,3),dtype=np.uint8)
        crop=tuple(max(0,n-.25)/scale for n in pixels)
    hidden=[]
    try:
        if hide_text:
            for obj in p.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT]):
                if keep_text is not None and keep_text(obj):
                    continue
                if strict_hide:
                    from ctypes import byref, c_int
                    active = c_int()
                    if not pdf.raw.FPDFPageObj_GetIsActive(obj, byref(active)):
                        raise RuntimeError("Cannot verify PDF text state")
                    if not active.value:
                        continue
                if pdf.raw.FPDFPageObj_SetIsActive(obj,False):
                    hidden.append(obj)
                elif strict_hide:
                    raise RuntimeError("Cannot separate PDF text from the background")
        # The signature layer is rendered separately, after OCR and scan reuse.
        bm=p.render(scale=scale,draw_annots=False,may_draw_forms=False,crop=crop)
        try:
            return bm.to_numpy()[:,:,:3].copy()
        finally:
            bm.close()
    finally:
        for obj in hidden:
            pdf.raw.FPDFPageObj_SetIsActive(obj,True)


@lru_cache(maxsize=512)
def font_name(name):
    name=name.split("+")[-1].split(",")[0]
    if name.lower().startswith('malgungothic'):return 'Malgun Gothic'
    if name.lower()=='song':
        # Embedded Song subsets use half-width Latin digits. Give Word a
        # real Windows font name instead of relying on font substitution.
        return 'SimSun'
    # Some subset names arrive as the literal repr of a GB-encoded byte string.
    if re.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){2,32}['\x22]?",name):
        try:
            decoded=bytes.fromhex(name.rstrip("'\x22").replace("\\x","")).decode("gb18030")
            if re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9_-]+",decoded):
                name=decoded
        except UnicodeDecodeError:
            pass
    for key,f in (("SimHei","黑体"),("FangSong","仿宋"),("Song","宋体"),("SimSun","宋体"),
                  ("KaiTi","楷体"),("YaHei","微软雅黑"),("Times","Times New Roman"),
                  ("Arial","Arial"),("Calibri","Calibri"),("Helvetica","Arial")):
        if key in name:
            return f
    return name.split("-")[0] if name and len(name)<40 else "宋体"


def scanned_graphics(img, region, tokens, grids, protected, *, tilted=False, recovered=()):
    """Keep red seals, rules, QR codes and substantial non-text islands, never double-print OCR text."""
    h,w=img.shape[:2]
    sx,sy=w/region.w,h/region.h
    def coords(b,pad=0):
        return (max(0,int((b.left-region.left)*sx)-pad),max(0,int((b.top-region.top)*sy)-pad),
                min(w,math.ceil((b.right-region.left)*sx)+pad),min(h,math.ceil((b.bottom-region.top)*sy)+pad))
    def islands(mask,kind):
        k=max(5,round(4*sx))
        joined=cv2.dilate(mask.astype("uint8"),np.ones((k,k),np.uint8))
        for contour in cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
            x,y,ww,hh=cv2.boundingRect(contour)
            if max(ww/sx,hh/sy)<15 or ww*hh/(sx*sy)<110 or ww*hh>w*h*.86:
                continue
            submask=mask[y:y+hh,x:x+ww]
            if tilted and kind=='detail':
                submask=submask & contrast[y:y+hh,x:x+ww]
            if submask.sum()<25*sx*sy:
                continue
            px=img[y:y+hh,x:x+ww]
            alpha=np.uint8(submask)*255
            if kind=="detail":
                alpha=cv2.dilate(alpha,np.ones((3,3),np.uint8))
            yield Picture(Box(region.left+x/sx,region.top+y/sy,region.left+(x+ww)/sx,
                              region.top+(y+hh)/sy),encode(np.dstack((px,alpha))),kind)
    red=red_mask(img)
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    rest=(gray<193) & ~red
    if tilted:
        # Faint show-through and paper shadows otherwise form vast grey islands.
        local=cv2.blur(gray,(31,31))
        # Filter after grouping so that the rejected outer background
        # cannot split into many false foreground islands.
        contrast=(gray<150) | (cv2.subtract(local,gray)>28)
    for t in tokens:
        x,y,r,b=coords(t.box,3)
        rest[y:b,x:r]=False
        if t.color!="000000":
            red[y:b,x:r]=False
        if t.box in recovered:
            x,y,r,b=coords(t.box,max(3,round(.52*sy*t.box.h)))
            rest[y:b,x:r]=False
            # Only suppress small red glyphs confined to a recovered baseline.
            # Retain ink that continues beyond the line (e.g. a seal).
            stripe=red[y:b,x:r]
            if stripe.any() and not (stripe[[0,-1]].any() or stripe[:,[0,-1]].any()):
                ys,xs=np.where(stripe)
                if np.ptp(ys)<1.35*sy*t.box.h and np.ptp(xs)>2.5*sy*t.box.h:
                    stripe[:]=False
    for g in grids:
        x,y,r,b=coords(g.box,round(4*sx))
        rest[y:b,x:r]=False
    for area in protected:
        x,y,r,b=coords(area,1)
        red[y:b,x:r]=False
        rest[y:b,x:r]=False
    return list(islands(red,"red-ink"))+list(islands(rest,"detail"))


def captioned_inset(page,box,tokens):
    """A digital caption and flowing text beside a figure rule out a full text scan."""
    if not (.28*page.width<box.w<.85*page.width and .20*page.height<box.h<.72*page.height):
        return False
    side=sum(t.text.strip()!='' and box.top<t.box.y<box.bottom and
             (t.box.right<box.left-2 or t.box.left>box.right+2) for t in tokens)
    if side<80 and not (box.w>=.65*page.width and abs(box.x-.5*page.width)<.06*page.width and
                        box.h>=.30*page.height and len(tokens)>300):return False
    below=sorted([t for t in tokens if box.left-6<t.box.x<box.right+6 and
                  box.bottom-2<t.box.top<box.bottom+24 and t.text.strip()],
                 key=lambda t:(round(t.box.top/4),t.box.left))
    caption=''.join(t.text for t in below).replace('\u00a0','').replace(' ','')
    return bool(re.match(r'(?i)^(?:fig(?:ure)?\.?|图|図)\d+[.:：\-]',caption))


def control_pairs(chars):
    """Ignore paired, zero-advance PDF record separators, never visible glyphs."""
    skip=set()
    for i,c in enumerate(chars):
        if c.get('text') not in ('\n','\r') or i+1==len(chars):continue
        z=chars[i+1]
        if (z.get('text')=='\ufffd' and c.get('fontname')==z.get('fontname')
                and c.get('upright',True) and z.get('upright',True)
                and abs(c['x1']-c['x0'])<.001 and abs(z['x1']-z['x0'])<.001
                and abs(c['x0']-z['x0'])<.001 and abs(c['top']-z['top'])<.001):
            skip.update((i,i+1))
    return [c for i,c in enumerate(chars) if i not in skip] if skip else chars


def compact_tiles(page,images,layer):
    """Combine a tiled border on an existing background, never a set of photos."""
    if page.rotation or len(images)<65 or layer.ndim!=3 or layer.shape[2]!=3:return
    # Empty clipped tiles and white footer backgrounds may have been skipped.
    allowed=set(images)
    selected=[]
    for p in reversed(page.pictures):
        if p.kind!='image' or p.box not in allowed:break
        selected.append(p.box)
    images=list(reversed(selected))
    if len(images)<65:return
    base,*parts=images
    if base.w*base.h<.22*page.width*page.height:return
    if any(max(t.w,t.h)>7 or min(t.w,t.h)<1 or abs(t.w-parts[0].w)>.25
           or abs(t.h-parts[0].h)>.25 or not base.contains(t.x,t.y,16)
           or base.contains(t.x,t.y,-8) for t in parts):return
    pics=page.pictures[-len(images):]
    if len(pics)!=len(images) or any(p.kind!='image' or p.box!=t for p,t in zip(pics,images)):return
    records=page.regions[-len(images):]
    if len(records)!=len(images) or any(r['type']!='image' for r in records):return
    whole=base
    for b in parts:whole=whole.union(b)
    if whole.w*whole.h>1.14*base.w*base.h:return
    sy,sx=layer.shape[0]/page.height,layer.shape[1]/page.width
    x,y=round(whole.left*sx),round(whole.top*sy)
    region=crop_image(layer,whole,page)
    if not region.size or region.size>36000000:return
    # Preserve exact pixel support. Leave the uncovered corners transparent.
    mask=np.zeros(region.shape[:2],np.uint8)
    for b in images:
        mask[round(b.top*sy)-y:round(b.bottom*sy)-y,
             round(b.left*sx)-x:round(b.right*sx)-x]=255
    if np.count_nonzero(mask)<.90*mask.size:return
    # Writer can spend more time exporting a large transparent bitmap
    # than all its original tiles. Omit alpha only on verified white paper.
    if (np.all(region[mask==0]==255)
            and not any(whole.overlap(p.box)>0 for p in page.pictures[:-len(images)])
            and not any(whole.overlap(g.box)>0 for g in page.tables)):
        data=encode(region)
    else:
        rgba=cv2.cvtColor(region,cv2.COLOR_BGR2BGRA)
        rgba[mask==0]=0
        data=encode(rgba)
    if len(data)>sum(len(pic.data) for pic in pics)*1.2:return
    page.pictures[-len(images):]=[Picture(whole,data)]
    page.regions[-len(images):]=[dict(type="image",bbox=list(whole),tiles=len(images),
                                         native_chars=records[0]['native_chars'])]


def crop_image(img,region,pg):
    sy,sx=img.shape[0]/pg.height,img.shape[1]/pg.width
    return np.ascontiguousarray(img[max(0,round(region.top*sy)):round(region.bottom*sy),
                                    max(0,round(region.left*sx)):round(region.right*sx)])


def recover_fields(pg,box,page,tokens):
    """Restore shaded blanks as editable Word runs anchored to the preceding label."""
    rects=sorted((r for r in pg.rects if is_glyph_shading(r)),key=lambda r:(r["top"],r["x0"]))
    spans=[]
    for r in pg.rects:
        if is_highlight(r):
            area=box(r)
            for tok in tokens:
                if area.contains(tok.box.x,tok.box.y):
                    tok.highlight=color_hex(r.get("non_stroking_color"))
    # A print header rule is typically a thin filled rectangle or a stroked path.
    for line in pg.lines+pg.rects:
        if line["width"]<page.width*.48 or line["height"]>2:
            continue
        b=box(line)
        if not .025*page.height<b.y<.105*page.height or any(g.box.contains(b.x,b.y,2) for g in page.tables):
            continue
        color=color_hex(line.get("stroking_color" if line.get("stroke") else "non_stroking_color"))
        if color=="FFFFFF":
            continue
        weight=max(.25,b.h or line.get("linewidth") or .5)
        px=np.array([[list(bytes.fromhex(color))[::-1]]],dtype=np.uint8)
        page.pictures.append(Picture(Box(b.left,b.y-weight/2,b.right,b.y+weight/2),encode(px),"header-rule"))
    for r in rects:
        b=box(r)
        color=color_hex(r.get("non_stroking_color"))
        if color in ("FFFFFF","000000") or is_highlight(r):
            continue
        if spans and spans[-1][1]==color and abs(spans[-1][0].top-b.top)<.5 and abs(spans[-1][0].right-b.left)<.6:
            spans[-1]=(spans[-1][0].union(b),color)
        else:
            spans.append((b,color))
    for b,color in spans:
        if b.w<18 or any(g.box.contains(b.x,b.y) for g in page.tables):
            continue
        near=[t for t in tokens if abs(t.box.y-b.y)<b.h*.48 and t.text.strip()]
        if not any(0<=b.left-t.box.right<18 for t in near) or any(b.contains(t.box.x,t.box.y) for t in near):
            continue
        if not any(abs(box(l).bottom-b.bottom)<3 and abs(box(l).left-b.left)<3
                   and l["width"]>=b.w*.8 and l["height"]<1 for l in pg.lines):
            continue
        tokens.append(Token(b," ",b.h*.72,field_fill=color))
        page.fields+=1

    # Plain blanks drawn as short horizontal rules after an explicit label.
    # Exclude populated fields, table borders, header rules and shading.
    for rule in pg.lines+pg.rects:
        fill=rule.get('fill') and .18<=rule['height']<.8
        if not ((rule.get('stroke') or fill) and rule['height']<.8 and 32<rule['width']<page.width*.60):
            continue
        b=box(rule)
        color=color_hex(rule.get('non_stroking_color' if fill else 'stroking_color'))
        if color=='FFFFFF' or (fill and color!='000000'):
            continue
        table=next((g for g in page.tables if g.box.contains(b.x,b.y,2)),None)
        if table is None:
            anchor=next((t for t in tokens if t.text in ('：',':') and
                      -1<=b.left-t.box.right<5 and abs(t.box.bottom-b.y)<3),None)
        else:
            # A percentage blank must sit inside a single cell, clear of the grid.
            if not fill or any(abs(y-b.y)<2 for y in table.ys):
                continue
            anchor=next((t for t in tokens if t.text in ('%','％') and
                        -1<=t.box.left-b.right<3 and abs(t.box.bottom-b.y)<2),None)
            if anchor is None or not any(
                    cell.contains(b.left,b.y,-1) and cell.contains(anchor.box.x,anchor.box.y,-1)
                    for cell in (table.bounds(c) for c in table.cells.values())):
                continue
        if anchor is None:
            continue
        field=Box(b.left,anchor.box.top,b.right,anchor.box.bottom)
        if any((t.text.strip() or t.field_fill) and field.contains(t.box.x,t.box.y) for t in tokens):
            continue
        tokens[:]=[t for t in tokens if t.text.strip() or not field.contains(t.box.x,t.box.y)]
        dash=rule.get('dash')
        tokens.append(Token(field,' ',anchor.size,field_fill='FFFFFF',
                            field_dotted=bool(dash and dash[0] and max(dash[0])<=2.5)))
        page.fields+=1


def embedded_grid(page,region,img,grids,words,native):
    """Handle a single isolated grid inside a screenshot in an outer cell.

    Keep unrecognised bands (title and explanatory notes) in their original
    form. Fall back to the unmodified picture on overlaps or ambiguous cells.
    """
    if len(grids)!=1:
        return False
    grid=grids[0]
    parents=[(g,c) for g in page.tables for c in g.cells.values() if region.overlap(g.bounds(c))>.97]
    if len(parents)!=1 or grid.rows<3 or grid.cols<2:
        return False
    parent,cell=parents[0]
    container=parent.bounds(cell)
    if cell.nested or any(container.contains(t.box.x,t.box.y) and t.box.y<region.bottom
                          and t.text.strip() for t in native):
        return False
    tokens=[t for t in words if grid.box.contains(t.box.x,t.box.y)]
    if len(tokens)<max(5,len(grid.cells)*.5) or min(np.diff(grid.ys))<7:
        return False
    if any(t.box.overlap(grid.box)<.65 for t in tokens):
        return False
    h,w=img.shape[:2]
    sx,sy=w/region.w,h/region.h
    l,t,r,b=grid.box
    for x0,x1 in ((0,round((l-region.left)*sx)-5),(round((r-region.left)*sx)+5,w)):
        if x1>x0:
            stripe=img[round((t-region.top)*sy):round((b-region.top)*sy),x0:x1]
            if stripe.size and np.mean(stripe<175)>.004:
                return False
    sub=Page(page.number,page.width,page.height,tables=[grid])
    distribute(sub,tokens)
    if sub.lines:
        return False
    # Preserve complex diagonal header artwork as a cropped cell, without
    # printing the same words on top.
    for c in grid.row(0):
        cb=grid.bounds(c)
        if len(c.tokens)<3 or cb.h<22:
            continue
        x0,y0=round((cb.left-region.left)*sx)+2,round((cb.top-region.top)*sy)+2
        x1,y1=round((cb.right-region.left)*sx)-2,round((cb.bottom-region.top)*sy)-2
        part=img[y0:y1,x0:x1]
        if not part.size:
            continue
        lines=cv2.HoughLinesP(cv2.Canny(part,60,180),1,np.pi/180,28,
                              minLineLength=max(20,part.shape[1]*.47),maxLineGap=4)
        if lines is not None and any(abs(y2-y)>10 and abs(x2-x)>24 for x,y,x2,y2 in lines[:,0]):
            c.tokens=[]
            c.pictures=[Picture(cb,encode(part),"diagonal-header")]
    mark_header(grid)
    review_grid(page,grid)
    cell.nested=grid
    for top,bot,role in ((region.top,t,"title-band"),(b,region.bottom,"notes-band")):
        if bot-top>3:
            band=img[max(0,round((top-region.top)*sy)+2):round((bot-region.top)*sy)-2]
            if band.size:
                cell.pictures.append(Picture(Box(region.left,top,region.right,bot),encode(band),role))
    for c in grid.cells.values():
        if any(ch.isdigit() for ch in c.text) or any(tok.confidence<.86 for tok in c.tokens):
            page.review.append(dict(reason="nested-cell",bbox=list(grid.bounds(c)),text=c.text[:80]))
    page.regions.append(dict(type="nested-grid",bbox=list(region),rows=grid.rows,columns=grid.cols))
    page.warnings.append("已重建嵌套表格，图中说明和斜线表头按图片保留，请复核表内数值")
    return True


def unique_chars(chars,tolerance=.45):
    """Match pdfplumber's y-then-x clusters without a linear index search per glyph."""
    def clusters(items,axis,limit=tolerance):
        group=[]
        last=None
        for i in sorted(items,key=lambda j:chars[j][axis]):
            value=chars[i][axis]
            if last is not None and value-last>limit:
                yield group
                group=[]
            group.append(i)
            last=value
        yield group
    style=itemgetter("upright","text","fontname","size")
    pos=itemgetter("doctop","x0")
    groups={}
    for i,c in enumerate(chars):
        groups.setdefault(style(c),[]).append(i)
    keep=set()
    heavy=set()
    for indices in groups.values():
        if len(indices)==1:
            keep.add(indices[0])
            continue
        for row in clusters(indices,"doctop"):
            if len(row)==1:
                keep.add(row[0])
                continue
            # Some PDF producers fake bold display text by drawing the same
            # glyph twice, shifted horizontally by a small fraction of an em.
            size=chars[row[0]]["size"]
            limit=max(tolerance,min(1.,size*.03))
            for cluster in clusters(row,"x0",limit):
                index=min(cluster,key=lambda j:pos(chars[j]))
                if chars[cluster[-1]]["x0"]-chars[cluster[0]]["x0"]>tolerance:
                    c=chars[index]
                    if (len(cluster)==2 and c.get("x1",c["x0"])-c["x0"]>limit*5
                            and all(abs(chars[k]["doctop"]-c["doctop"])<.05 and
                            chars[k].get("non_stroking_color")==c.get("non_stroking_color") for k in cluster)):
                        heavy.add(index)
                    else:
                        for sub in clusters(cluster,"x0"):
                            keep.add(min(sub,key=lambda j:pos(chars[j])))
                        continue
                keep.add(index)
    return (dict(c,simulated_bold=True) if i in heavy else c for i,c in enumerate(chars) if i in keep)


def stroke_bold(raster,tokens,pending=None):
    """Match fill-and-stroke glyphs by Unicode and loose bounds, never by text alone."""
    if not tokens or raster.get_rotation() or any(abs(n)>.1 for n in raster.get_bbox()[:2]):
        return 0
    if not any(pdf.raw.FPDFTextObj_GetTextRenderMode(o)==2
               for o in raster.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT])):
        return 0
    t=raster.get_textpage()
    marked={}
    try:
        h=raster.get_height()
        for i in range(t.count_chars()):
            ch=chr(pdf.raw.FPDFText_GetUnicode(t,i))
            if ch.isspace():
                continue
            obj=pdf.raw.FPDFText_GetTextObject(t,i)
            if not obj or pdf.raw.FPDFTextObj_GetTextRenderMode(obj)!=2:
                continue
            l,b,r,top=t.get_charbox(i,loose=True)
            marked.setdefault(ch,[]).append((l,h-top,r,h-b))
    finally:
        t.close()
    count=0
    for item in tokens:
        # PDFium uses the font's ascender for the loose top; PDFMiner uses
        # one em above the descent. Match both edges in x and the descent.
        if not item.bold and any(abs(item.box.left-left)<.85 and abs(item.box.right-right)<.85
                                 and abs(item.box.bottom-bottom)<.85
                                 and abs(item.box.top-top)<max(.85,.18*item.size)
                                 for left,top,right,bottom in marked.get(item.text,())):
            if pending is None:
                item.bold=True
            else:
                pending.append(item)
            count+=1
    return count


def photo_quality(image,region,words):
    """Page-level cues for review only. Never infer the missing text."""
    text=[t for t in words if any(c.isalnum() for c in t.text)]
    uncertain=sum(t.confidence is not None and t.confidence<.86 for t in text)
    near_edge=any(len(t.text)>1 and (
        min(t.box.left-region.left,region.right-t.box.right)<region.w*.004 or
        min(t.box.top-region.top,region.bottom-t.box.bottom)<region.h*.004) for t in text)
    hints=[]
    if not text or uncertain >= len(text)*.35:
        sample=cv2.resize(image,(max(1,round(900*image.shape[1]/max(image.shape[:2]))),
                                 max(1,round(900*image.shape[0]/max(image.shape[:2])))),
                          interpolation=cv2.INTER_AREA)
        gray=cv2.cvtColor(sample,cv2.COLOR_BGR2GRAY)
        low,high=np.percentile(gray,[.5,99.5])
        if high<100:
            hints.append('画面偏暗，请补光后重拍')
        elif high-low<35:
            hints.append('明暗对比很低，请检查反光或空白区域')
        elif np.percentile(cv2.convertScaleAbs(cv2.Laplacian(gray,cv2.CV_16S)),99.5)<18:
            hints.append('画面可能模糊，请对焦后重拍')
        elif not text:
            hints.append('未读到清晰文字，请检查方向和清晰度')
        else:
            hints.append('多处文字识别不确定，请逐行对照' if uncertain>1 else '文字识别不确定，请对照原件')
    if near_edge:
        hints.append('文字贴近边缘，请检查是否裁掉了字')
    return '。'.join(hints)+'。' if hints else ''


def parse_page(pg, raster, number, ocr, options, fast_chars=None):
    page=Page(number,*raster.get_size())
    area=page.width*page.height
    bounds=Box(0,0,page.width,page.height)
    dx,dy=pg.cropbox[:2]
    def box(a):
        return Box(a["x0"]-dx,a["top"]-dy,a["x1"]-dx,a["bottom"]-dy)
    images=[]
    if fast_chars is not None:
        page.regions.append(dict(type="native-text",parser="pdf_oxide"))
    for i in sorted(pg.images if fast_chars is None else [],key=lambda i:-i["width"]*i["height"]):
        b=box(i)
        clipped=Box(max(0,b.left),max(0,b.top),min(page.width,b.right),min(page.height,b.bottom))
        if min(clipped.w,clipped.h)>1 and not any(clipped.overlap(o)>.98 for o in images):
            images.append(clipped)
    tokens=[]
    bad=0
    from .native14 import baseline_chars,watermark,tex_recover,space_latin
    chars=pg.chars if fast_chars is None else fast_chars
    if fast_chars is None:
        if not pg.rotation:chars=control_pairs(chars)
        chars=tex_recover(pg,chars,page)
        from .native14 import standard_marks
        chars=standard_marks(pg,chars)
    if fast_chars is None and not pg.rotation and not dx and not dy and options.ocr!='always':
        chars=watermark(raster,chars,page,render,encode)
    faithful_native=(fast_chars is None and not pg.rotation and not dx and not dy
                     and options.ocr!='always' and getattr(options,'goal','faithful')=='faithful'
                     and not options.editable_math and not options.formula_images)
    if faithful_native and len(chars)>=150:
        from .layout_recovery import align_marks
        chars,realigned=align_marks(chars)
        from .local_details import displaced_numbers
        chars,corrected=displaced_numbers(chars,raster)
        if corrected:
            page.regions.append(dict(type='verified-numbers',count=corrected))
        if realigned:
            page.regions.append(dict(type='baseline-marks',count=realigned))
    for ch in unique_chars(baseline_chars(chars)):
        b=box(ch)
        if not bounds.contains(b.x,b.y) or not ch.get("text") or ch["size"]<.1:
            continue
        s=safe_text(ch["text"])
        if s.startswith("(cid:") or "\ufffd" in s:
            bad+=1
        if s:
            tokens.append(Token(b,s,min(300,ch["size"]),font_name(ch["fontname"]),
                                ch.get("simulated_bold",False) or any(v in ch["fontname"].lower() for v in ("bold","heavy","黑体")),
                                color_hex(ch.get("non_stroking_color")),
                                rotated=not ch.get('upright',True),
                                baseline=page.height-ch['matrix'][5] if ch.get('matrix') and getattr(options,'editable_math',False) else None))
    meaningful=[t for t in tokens if t.text.strip() and .07*page.height<t.box.y<.93*page.height]
    if getattr(options,'stroke_bold',False):
        count=stroke_bold(raster,tokens)
        if count:
            page.regions.append(dict(type='stroke-bold',glyphs=count))
    elif getattr(options,'calibrate',False) and getattr(options,'auto_style',True):
        page.try_cell_positions=True
        count=stroke_bold(raster,tokens,page.stroke_candidates)
        if count:
            page.regions.append(dict(type='stroke-candidate',glyphs=count))
    hidden=False
    if images and tokens:
        modes=[pdf.raw.FPDFTextObj_GetTextRenderMode(o) for o in raster.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_TEXT])]
        hidden=bool(modes) and modes.count(3)>len(modes)*.65
    coverage=sum(b.w*b.h for b in images)/area
    largely_image=coverage>.32 and (not meaningful or (coverage>.72 and len(meaningful)<5))
    force=options.ocr=="always"
    scan=force or largely_image or (hidden and coverage>.35) or bad>max(3,len(tokens)*.18)
    if not scan and not meaningful and fast_chars is None:
        from .ledger15 import outlines
        if outlines(pg,page.width,page.height):
            scan=True
            page.regions.append(dict(type='outlined-text'))
            page.warnings.append('检测到文字轮廓，已按整页图像处理。')
    if hidden:
        page.warnings.append("发现隐形文字层，扫描图与文字层可能不一致")
    if bad:
        page.warnings.append(f"发现 {bad} 个可能损坏的编码")
    if (not scan and not bad and not hidden and fast_chars is None and coverage<.12
            and not options.editable_math and not options.formula_images and tokens):
        from .multiscript_layout import native
        if native(page,pg,raster,tokens,options,bounds,render,encode):
            return page
    photo_source=None
    visual_source=None
    scan_key=None
    previous_hits=getattr(ocr,'hits',0)
    def recognize(img,b,full,original=None):
        nonlocal photo_source,visual_source
        try:
            source,region,words,info=ocr.recognize(img,b,page,full and options.auto_rotate)
        except (ImportError,ModuleNotFoundError,RuntimeError,cv2.error,OSError) as e:
            if force:
                raise
            page.warnings.append("OCR 不可用，保留图片。"+str(e)[:160])
            return False
        grids=robust_tables(source,region) if full else raster_tables(source,region)
        if full and grids and info.get('language')=='en' and getattr(options,'goal',None)=='editable':
            from .flow_columns import brochure_grid
            if brochure_grid(grids,words,page):
                grids=[]
                page.regions.append(dict(type='brochure-columns'))
        if full and grids and getattr(ocr,'language','zh') in ('ja','ru','ko'):
            from .tables import diagram_grid,empty_photo_grid
            kept=[g for g in grids if not (diagram_grid(source,region,g,words)
                  or (info.get('color_background') and empty_photo_grid(source,region,g,words)))]
            if len(kept)!=len(grids):
                page.regions.append(dict(type='diagram-rules',rejected=len(grids)-len(kept)))
                page.warnings.append('疑似图框已按图文排版，请检查插图及相邻文字。')
            grids=kept
        if full and not grids and not page.rotation:visual_source=source
        if full and not grids and getattr(options,'photo',False) and not page.rotation:
            photo_source=source
            from .reread18 import supplement
            try:supplement(ocr,source,region,words,page)
            except (RuntimeError,OSError,cv2.error):
                page.warnings.append('拍照件分区复读失败，请对照检查漏行。')
        if full and not grids and not page.rotation and any(a['type']=='photo-book' for a in page.regions):
            from .strips17 import recover
            try:recover(ocr,source,region,words,page)
            except (RuntimeError,OSError,cv2.error):
                page.warnings.append('书页补读失败，请核查页边。')
        words=[t for t in words if safe_text(t.text).strip()]
        if original is not None and getattr(options,'photo',False):
            hint=photo_quality(original,region,words)
            if hint:
                page.review.append(dict(reason='photo-quality',text=hint))
        if full and len(grids)==1:
            from .edges import edge_grid
            grids=[edge_grid(source,region,grids[0],words)]
        for t in words:
            t.text=safe_text(t.text)
        if full and not grids and info.get('language')=='ko' and info.get('red_channel'):
            from .multiscript_layout import panel_gutter
            if panel_gutter(page,words,source):info.update(color_background=True)
        if (full and not page.rotation and not options.editable_math and not options.formula_images
                and not info.get('vertical_script') and
                  (not info.get('red_channel') or info.get('color_background'))):
            from .multiscript_layout import scanned
            if scanned(page,words,grids,info.get('language'),source,region,encode,ocr):
                page.regions.append(dict(type='scan',bbox=list(region),**info))
                return True
        if not words and not grids:
            page.warnings.append("图片未检测到可靠文字，保留原图")
            return False
        if full and not force and not grids and len(words)<6:
            lum=cv2.cvtColor(source,cv2.COLOR_BGR2GRAY)
            if np.mean((lum>28)&(lum<213))>.45:
                page.warnings.append("连续色调区域较大且文字稀疏，按整页插图保留")
                return False
        if not full and not grids:
            # Charts tend to contain many short labels. Preserve axes and curves with the labels.
            lines=[t for t in words if len(t.text)>=9 and t.box.w>b.w*.31]
            if len(lines)<3 or sum(t.box.w*t.box.h for t in lines)<.19*b.w*b.h:
                return False
        if not full and any(b.overlap(t.box)>.75 for t in page.tables):
            return embedded_grid(page,region,source,grids,words,tokens)
        if full:
            tokens.clear()
        if grids:
            for g in grids:
                ruled_columns(source,region,g)
            seals=circular_ink(source,region,page)
            nested=[c.nested for g in grids for c in g.cells.values() if c.nested]
            try:
                numeric_runs(ocr,source,region,grids+nested,words,page)
                split_cell_lines(ocr,source,region,grids+nested,words,page)
                trailing_ink(ocr,source,region,grids+nested,words,page)
                missing_code_lines(ocr,source,region,grids+nested,words,page)
                check_prices(ocr,source,region,grids+nested,words,page)
                normalize_dots(ocr,source,region,grids+nested,words,page)
                from .cellcheck import verify_grid
                verify_grid(ocr,source,region,grids+nested,words,page)
            except (ImportError,RuntimeError,OSError,cv2.error) as exc:
                page.warnings.append("单元格复识失败，保留首轮结果。"+str(exc)[:120])
            reread_quantities(source,region,grids+nested,words,page,seals)
            for child in nested:
                page.regions.append(dict(type="inset-grid",bbox=list(child.box),rows=child.rows,columns=child.cols))
        if full:
            try:
                from .decimal15 import check as decimal_check
                decimal_check(ocr,source,region,words,page)
                missing_heading(ocr,source,region,grids,words,page)
            except (ImportError,RuntimeError,OSError,cv2.error) as exc:
                page.warnings.append("标题复识失败，请核对原图。"+str(exc)[:120])
        protected=protect_signatures(source,region,grids,words,page,encode)
        if full and not grids:
            from .ledger15 import ledger
            transaction=ledger(source,region,words,page)
            if transaction:grids=[transaction]
        if full:
            printed_artwork(source,region,grids,words,page,encode,protected)
            diagonal_labels(source,region,grids,words,page,encode,protected)
        percent_ranges(words,page)
        page.tables.extend(grids)
        page.regions.append({"type":"scan" if full else "image-ocr","bbox":list(region),**info})
        tilted=full and any(a.get('method')=='text-angle' for a in page.regions)
        recovered={Box(*r['bbox']) for r in page.review if r.get('reason')=='photo-recovered'} if full else ()
        page.pictures.extend(scanned_graphics(source,region,words,grids,protected,
                                               tilted=tilted,recovered=recovered))
        seals=[p for p in page.pictures if p.kind=="red-ink" and min(p.box.w,p.box.h)>30]
        for echo in list(stamp_echoes(source,region,words,seals)):
            words.remove(echo)
            page.review.append(dict(reason="stamp-image-only",text=echo.text,bbox=list(echo.box)))
        tokens.extend(words)
        for t in words:
            t.text=safe_text(t.text)
            if t.confidence<.86 or re.search(r"\d",t.text):
                page.review.append({"bbox":list(t.box),"confidence":round(t.confidence,3),
                                    "reason":"low-confidence" if t.confidence<.86 else "number",
                                    "text":t.text[:80]})
        for t in words:
            if any(t.box.overlap(p.box)>.15 for p in seals):
                page.review.append(dict(reason="ink-overlap",bbox=list(t.box),text=t.text[:80],
                                        confidence=round(t.confidence,3)))
        return True
    if scan:
        page.mode="scan"
        # Some library scans use image pixels as PDF points, beyond Word's 22-inch limit.
        if max(page.width,page.height)>1584:
            ratio=1583/max(page.width,page.height)
            page.width*=ratio
            page.height*=ratio
            bounds=Box(0,0,page.width,page.height)
            page.regions.append(dict(type="scaled-scan",ratio=ratio))
            page.warnings.append(f"超大扫描页已等比缩放到 {ratio:.1%} 以适应 Word 纸张。")
        source=render(raster,options.dpi)
        # OCR instances belong to one conversion, before any table stitching.
        # Never key off text, image object IDs, or a subset of the visible page.
        if (getattr(options,'reuse_scans',False) and not tokens and not page.regions and not page.warnings
                and not page.pictures and options.ocr!='off' and hasattr(ocr,'scans')):
            scan_key=(page.width,page.height,source.shape,source.dtype.str,options,
                      hashlib.blake2b(np.ascontiguousarray(source),digest_size=24).digest())
            if scan_key in ocr.scans:
                saved=deepcopy(ocr.scans[scan_key])
                ocr.scans.move_to_end(scan_key)
                saved.regions.append(dict(type='reused-scan',source_page=saved.number))
                saved.number=number
                return saved
        original=source
        if getattr(options,'photo',False) and getattr(options,'rectify_photo',True) and options.ocr!='off':
            from .artwork15 import photo_paper
            result=photo_paper(source)
            if result is None:
                from .book16 import flatten
                result=flatten(source)
            if result is not None:
                source,geometry=result
                page.regions.append(geometry)
                page.warnings.append('已按书页文字行校正明暗与弯曲，注意复核页边和数字。' if geometry['type']=='photo-book'
                                     else '已校正拍照纸面与明暗，页面边缘和数字请对照原件。')
            else:
                page.warnings.append('未确认完整纸面边界，保留原范围识别。')
        if options.ocr=="off" or not recognize(source,bounds,True,original):
            tokens.clear()
            page.width,page.height=bounds.w,bounds.h
            page.rotation=0
            page.mode="image-only"
            page.pictures.append(Picture(bounds,encode(original),"unconverted"))
            page.warnings.append("整页仅保留图像，正文不可编辑")
        elif any(r.get('kind')=='parallel-script' for r in page.regions):
            return page
        elif (not page.tables and not page.rotation and
              any(r.get('vertical_script') for r in page.regions)):
            from .scanlayout import vertical_page
            vertical_page(page,tokens)
            return page
    else:
        if fast_chars is None:
            page.tables=vector_tables(pg,dx,dy,page.warnings,raster)
            recover_fields(pg,box,page,tokens)
            if len(page.tables)>=2 and options.images=='auto':
                from .labels17 import chart
                chart(pg,page,images,tokens,raster,render,encode,options.dpi)
            if not images and options.images=='auto':
                from .artwork15 import vector_column
                vector_column(pg,page,tokens,raster,render,encode,options.dpi)
        if images:
            page.mode="mixed"
            from .artwork15 import figure,text_likely
            keeps=figure(page,images,tokens,raster,render,encode,options.dpi) if options.images=='auto' else set()
        if images:
            clip=images[0] if len(images)==1 else None
            oversized=(max(page.width,page.height)>1584 and not page.tables and len(meaningful)>250
                       and not any(t.field_fill for t in tokens))
            if oversized:clip=None
            layer=render(raster,min(options.dpi,144) if oversized else options.dpi,hide_text=True,clip=clip)
            for b in ([] if oversized else images):
                img=layer if clip else crop_image(layer,b,page)
                if not img.size:
                    continue
                inside=sum(1 for t in meaningful if b.contains(t.box.x,t.box.y))
                # A white backing under native text can obscure the footer in
                # Word even when the floating picture is behind body text.
                if b.top>page.height*.85 and img.min()==255:
                    continue
                # The native layer owns overlaid labels. A photo is kept as a picture by default.
                if options.ocr!="off" and options.images=="auto" and b not in keeps and inside==0 and min(b.w,b.h)>35:
                    lum=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
                    if np.mean(lum>222)>.52 and text_likely(lum):
                        from .vision16 import graphic
                        reason=('captioned-inset' if options.goal=='faithful' and
                                captioned_inset(page,b,tokens) else graphic(img))
                        if reason:
                            page.regions.append(dict(type='graphic',kind=reason,bbox=list(b)))
                        elif recognize(img,b,False):
                            continue
                if any(g.box.contains(b.x,b.y) for g in page.tables) and b.w>page.width*.4:
                    page.warnings.append("大幅插图嵌在原生表格中，内部内容按图片保留")
                page.pictures.append(Picture(b,encode(img)))
                page.regions.append(dict(type="image",bbox=list(b),native_chars=inside))
            if (len(images)>=65 and not oversized and options.images=='auto' and
                    options.goal=='faithful' and not hidden and not pg.rotation):
                compact_tiles(page,images,layer)
        if not tokens and not page.tables and not page.pictures and (pg.curves or pg.lines or pg.rects):
            source=render(raster,options.dpi)
            page.mode="drawing"
            if options.ocr=="off" or not recognize(source,bounds,True):
                page.pictures.append(Picture(bounds,encode(source),"drawing"))
    page.tables.sort(key=lambda g:(g.box.top,g.box.left))
    if page.mode in ('text','mixed'):
        from .native14 import overlapping_prices
        overlapping_prices(page,tokens)
    distribute(page,tokens)
    for grid in page.tables:
        if grid.origin!="raster":
            continue
        for c in grid.cells.values():
            if c.nested:
                child=c.nested
                sub=Page(number,page.width,page.height,tables=[child])
                distribute(sub,c.tokens)
                c.tokens=[t for line in sub.lines for t in line.tokens]
                review_grid(page,child)
                mark_header(child)
    if (visual_source is not None and page.mode=='scan' and not page.tables and
            not page.rotation and len(page.lines)>=4 and not page.labels):
        from .leaders import restore as restore_leaders
        restore_leaders(page,visual_source,ocr)
    if page.lines:
        last=page.lines[-1]
        folio="".join(last.text.split())
        visible=[t for t in last.tokens if t.text.strip()]
        if visible and last.box.top>page.height*(.85 if page.width>page.height else .9) and _FOLIO.fullmatch(folio):
            # Word-generated PDF can contain an isolated space from the left
            # margin. It must not widen a centred footer to half the sheet.
            bounds=visible[0].box.union(visible[-1].box)
            if bounds.w<page.width*.42 and (not folio.isdecimal() or last.text.isdecimal()
                                           or abs(bounds.x-page.width/2)<page.width*.1):
                last.tokens=last.tokens[last.tokens.index(visible[0]):last.tokens.index(visible[-1])+1]
                last.box=bounds
                page.footer=page.lines.pop()
        if not page.footer and last.box.top>page.height*.949 and last.box.w<page.width*.42:
            page.footer=page.lines.pop()
    if (fast_chars is None and getattr(options,'goal','faithful')=='faithful'
            and not scan and not hidden and not bad
            and not options.editable_math and not options.formula_images):
        from .vector_background import restore as restore_background
        restore_background(pg,raster,page,options.dpi,render,encode)
    for line in page.lines:
        for token in line.tokens:
            if (token.color.upper() in ('FFFFFF','FEFEFE','FDFDFD') and not token.highlight and
                    not token.field_fill and not any(token.box.overlap(q.box)>.5 for q in page.pictures)):
                # Vector fills may be absent in DOCX. Keep reverse text legible.
                token.color='182943'
    for t in page.tables:
        review_grid(page,t)
        mark_header(t)
    from .columns import detect
    from .poster import plan
    poster=plan(page)
    if poster and images and max(page.width,page.height)>1584:
        # Preserve clipped and overlapping graphics as a single background without text.
        background=layer if clip is None else render(raster,options.dpi,hide_text=True)
        page.pictures=[Picture(bounds,encode(background),'poster-background')]
        page.regions=[r for r in page.regions if r.get('type')!='image']
        page.warnings.append('背景图与插画已合并保留，正文仍可编辑。')
    layout=None if poster else detect(page)
    if (not layout and not poster and not hidden and not scan and fast_chars is None
            and getattr(options,'editable_math',False) and options.goal=='faithful'):
        from .math_bands import lower_columns
        layout=lower_columns(page)
    regions=[]
    vision=getattr(options,'vision',None)
    if (page.mode=='scan' and visual_source is not None and not page.tables and not page.rotation and
            (vision or (vision is None and (getattr(options,'photo',False) or getattr(options,'editable_math',False))))):
        from .vision import detect as visual_detect,root,LAYOUT
        if (root()/LAYOUT/'inference.onnx').is_file():
            try:
                regions=visual_detect(visual_source,page)
                page.regions.append(dict(type='vision',model='PP-DocLayoutV4',
                    displays=sum(r.kind=='display' for r in regions),images=sum(r.kind=='image' for r in regions)))
            except Exception as exc:
                page.warnings.append('版面模型未能运行，已采用基础排版。'+type(exc).__name__)
        else:page.warnings.append('未安装增强版面模型，已使用基础排版。')
    if regions and not poster:
        from .scanlayout import arrange
        try:layout=arrange(page,visual_source,regions,ocr) or layout
        except (RuntimeError,OSError,cv2.error,ValueError):
            page.warnings.append('分栏复读失败，已保留原始识别结果。')
    if not layout and page.mode=='scan' and getattr(options,'photo',False):
        from .reread18 import photo_columns,lower_illustration
        layout=photo_columns(page)
        if layout and photo_source is not None:
            lower_illustration(page,layout,photo_source,encode)
    if not layout and not poster and page.labels:
        from .labels17 import below_caption
        layout=below_caption(page)
    if any(r['type']=='vector-column' for r in page.regions):
        layout=dict(type='reading-columns',first=0,end=len(page.lines),cuts=[page.width/2],columns=2,art=True)
    stacked=False
    if (not layout and getattr(options,'editable_math',False) and not poster and not scan
            and not hidden and options.images=='auto'):
        from .stacked_math import hybrid
        stacked=hybrid(page,pg,raster,chars,options.dpi,render,encode)
    if layout:
        page.regions.append(layout)
        if (getattr(options,'editable_math',False) and not scan and not hidden and not poster
                and getattr(options,'goal','faithful')=='faithful' and fast_chars is None):
            from .math_columns import detect as detect_math_columns
            detect_math_columns(page,pg,layout)
    elif getattr(options,'editable_math',False) and page.mode=='scan' and not poster and options.ocr!='off':
        from .scanmath16 import restore_scan
        restore_scan(page,visual_source if visual_source is not None else source,regions)
        if regions:
            from .scanlayout import protect_displays
            protect_displays(page,visual_source,regions)
    elif getattr(options,'editable_math',False) and not poster and not stacked:
        from .math15 import discover,inline
        from .tex_display import recover as recover_displays
        displays=recover_displays(page,pg)
        discover(page,pg)
        if displays:
            page.lines=sorted(page.lines+displays,key=lambda l:l.box.top)
            page.warnings.append(f'已恢复 {len(displays)} 个 TeX 公式，请核对上下标和算子。')
        if not hidden and not scan and fast_chars is None and options.goal=='faithful':
            from .math_columns import wide
            wide(page,pg)
        if any(r.get('type')=='editable-math' for r in page.regions):
            from .formula import restore
            restore(page,raster,render,encode)
        inline(page,pg)
    elif getattr(options,'formula_images',False) and max(page.width,page.height)<=1584:
        from .formula import restore
        restore(page,raster,render,encode)
    if not poster and not layout and (any(r.get('type')=='tex-cmap' for r in page.regions)
            or (page.mode in ('text','mixed') and len(meaningful)>140 and
                sum(t.text.isascii() and t.text.isalpha() for t in meaningful)>.55*len(meaningful))):
        space_latin(page)
    arabic_edit=(bad and getattr(options,'goal','faithful')=='editable'
                 and any(t.font=='xnsh14' for t in tokens))
    if (fast_chars is None and not scan and not hidden and not poster
            and (getattr(options,'goal','faithful')=='faithful' or arabic_edit)
            and not options.editable_math and not options.formula_images
            and options.images=='auto' and (page.tables or bad or layout or
                (len(pg.curves)>=12 and len(pg.lines)>=12))):
        from .native_zones import recover
        recover(pg,raster,page,tokens,options.dpi,render,encode,arabic_edit=arabic_edit)
    if (faithful_native and not scan and not hidden and not poster and not page.fields
            and (layout or page.tables) and not any(r['type']=='native-zones' for r in page.regions)):
        if not layout and page.tables and options.images=='auto':
            from .open_edges import extend
            extend(page,pg)
        from .layout_recovery import recover_column_words,reserve_side
        if layout:
            recover_column_words(page,layout,raster,pg)
        elif page.tables:
            reserve_side(page)
    if (faithful_native and not hidden and not scan and not poster and not layout
            and options.images=='auto' and pg.cropbox==pg.mediabox):
        from .local_details import restore as restore_details
        restore_details(pg,raster,page,chars,options.dpi,render,encode)
    fit={}
    if faithful_native and not hidden and not scan and not poster and not layout and options.images=='auto':
        from .pagefit import plan,place
        fit=plan(page,pg)
        if fit.get('route')=='band':
            place(page,fit)
        elif fit.get('route')=='notes':
            page.regions.append(dict(type='section-fit',route='notes'))
    if (fast_chars is None and (page.tables or page.pictures) and not scan and not hidden
            and not poster and options.images=='auto' and getattr(options,'goal','faithful')=='faithful'
            and not options.editable_math and not options.formula_images):
        from .series_panels import restore as recover_panels
        recover_panels(pg,raster,page,tokens,options.dpi,render,encode,axis=fit.get('route')=='axis')
    if (faithful_native and not hidden and not scan and not poster and not layout
            and options.images=='auto' and not page.labels and pg.cropbox==pg.mediabox):
        from .chart_pages import recover as recover_charts
        recover_charts(pg,raster,page,tokens,options.dpi,render,encode)
        if not page.labels and page.width<=page.height:
            from .portrait_charts import recover as recover_portrait
            recover_portrait(page,pg,raster,tokens,options.dpi,render,encode)
    if (fast_chars is None and not scan and not hidden and not poster and not page.labels
            and options.images=='auto' and not options.editable_math and not options.formula_images
            and getattr(options,'goal','faithful')=='faithful' and pg.cropbox==pg.mediabox
            and (pg.rotation==90 or len(pg.images)>=24 or len(pg.lines)>=12)):
        from .chart_rescue import recover as restore_series
        restore_series(pg,raster,page,tokens,options.dpi,render,encode)
    if (faithful_native and not scan and not poster and options.images=='auto'
            and len(page.tables)>=12 and len(pg.images)>=80 and pg.cropbox==pg.mediabox):
        from .section_guard import rebuild_bands
        rebuild_bands(pg,raster,page,tokens,options.dpi,render,encode)
    if not scan and not hidden and not poster and not pg.rotation:
        if (fast_chars is None and not dx and 0<abs(dy)<12 and pg.cropbox==pg.mediabox
                and options.images=='auto' and options.ocr!='always' and not options.editable_math
                and not options.formula_images and options.goal=='faithful' and page.tables):
            from .page_pressure import recover as crop_repair
            crop_repair(page,pg,raster,tokens,options.dpi,render,encode)
        if faithful_native and options.images=='auto' and pg.cropbox==pg.mediabox:
            from .section_guard import recover as parallel_layout
            from .page_pressure import recover as pressure_repair
            from .vector_gaps import recover as restore_paths
            restore_paths(page,pg,raster,tokens,options.dpi,render,encode)
            pressure_repair(page,pg,raster,tokens,options.dpi,render,encode)
            if page.width>page.height and page.tables:
                from .chart_data import protect_chart
                protect_chart(pg,raster,page,tokens,options.dpi,render,encode)
            parallel_layout(page,pg,raster,tokens,options.dpi,render,encode)
        if faithful_native and options.images=='auto' and not page.labels and pg.cropbox==pg.mediabox:
            from .partition import row_tracks,recover as split_flow
            row_tracks(page)
            split_flow(page,pg,raster,tokens,options.dpi,render,encode)
        from .native_faces import restore as restore_faces
        restore_faces(page,raster,chars,dx,dy)
    if faithful_native and not scan and not hidden and not poster and options.images=='auto':
        from .evidence_layout import fixed_pitch,restore as restore_evidence
        fixed_pitch(page)
        if pg.cropbox==pg.mediabox and not page.labels:
            restore_evidence(pg,raster,page,tokens,options.dpi,render,encode)
    if (faithful_native and not scan and not hidden and not poster and options.images=='auto'
            and pg.cropbox==pg.mediabox and (page.tables or pg.lines or page.labels)):
        from .fine_rules import recover as recover_rules
        recover_rules(pg,raster,page,render,encode,options.dpi)
    if (scan and not poster and options.images=='auto' and getattr(options,'goal','faithful')=='faithful'
            and not options.editable_math and not options.formula_images):
        from .page_pressure import scan_rails
        scan_rails(page)
    if (faithful_native and not hidden and not scan and not poster and options.images=='auto'
            and pg.cropbox==pg.mediabox and page.tables):
        from .long_layout import recover as restore_long
        restore_long(page,pg,raster,tokens,options.dpi,render,encode)
    if faithful_native and not scan and not hidden and not poster and options.images=='auto' and not page.tables:
        from .long_layout import reference_rows
        reference_rows(page)
    if any(r.get('reason')=='overlap-price' for r in page.review):
        page.warnings.append("金额与相邻标签重叠，已按原文书写顺序分开，请核对金额。")
    if any(r.get('reason')!='overlap-price' for r in page.review):
        page.warnings.append("请核对 OCR 数字、低置信文字或签章区域，可用 --report 查看位置")
    if (getattr(options,'inplace_charts',False) and faithful_native and not scan and not hidden
            and not poster and options.images=='auto'):
        from .cluster_chart import prepare
        from .chart_series import restore as restore_chart_series
        prepare(pg,page,encode)
        if not any(r['type']=='editable-cluster'for r in page.regions):
            restore_chart_series(pg,raster,page,tokens,options.dpi,render,encode)
    if (getattr(options,'chart_data',False) or getattr(options,'native_chart',False)) and not scan and not hidden and fast_chars is None:
        from .chart_data import collect
        collect(pg,page,native=getattr(options,'native_chart',False))
    if (fast_chars is None and not scan and not hidden and not poster and page.tables
            and options.images=='auto' and pg.cropbox==pg.mediabox and options.goal=='faithful'
            and not options.editable_math and not options.formula_images):
        from .plot_guard import recover as protect_plots
        protect_plots(page,pg,raster,tokens,options.dpi,render,encode)
    if (faithful_native and not scan and not hidden and not poster and not page.labels
            and options.images=='auto' and pg.cropbox==pg.mediabox and len(pg.rects)>=2):
        from .vector_gaps import ribbon
        ribbon(page,pg,raster,tokens,options.dpi,render,encode)
    if (faithful_native and not hidden and not poster and options.images=='auto' and pg.cropbox==pg.mediabox):
        from . import spread_layout
        if not scan:
            spread_layout.restore(page,pg,raster,tokens,options.dpi,render,encode)
        elif page.mode=='scan' and not getattr(options,'photo',False):
            spread_layout.outlined_back(page,pg,original,bounds,encode)
    if faithful_native and not scan and not hidden and not poster:
        from .flow_spacing import restore
        restore(page)
    if getattr(ocr,'hits',0)>previous_hits:
        page.regions.append(dict(type='ocr-reuse',hits=ocr.hits-previous_hits))
    if (scan and number==1 and page.mode=='scan' and options.goal=='faithful' and
            options.images=='auto' and options.ocr=='auto' and not page.tables and not page.labels
            and not page.rotation and not page.fields and not getattr(options,'photo',False)
            and not options.editable_math and not options.formula_images and not pg.chars
            and len(pg.images)==1 and coverage>.97 and 2<=len(page.lines)<=9
            and sum(len(l.text) for l in page.lines)<260 and
            sum(len(l.text) for l in page.lines if l.box.bottom>.26*page.height)<20 and
            sum(p.kind=='red-ink' for p in page.pictures)>=7):
        # Scattered red components on a continuous color photograph are not
        # independent seals. Do not discard the photograph beneath them.
        thumbnail=cv2.resize(original,(144,180),interpolation=cv2.INTER_AREA)[45:]
        if (np.mean(np.ptp(thumbnail,axis=2)>24)>.50 and
                np.mean(np.min(thumbnail,axis=2)>227)<.07 and
                np.mean(thumbnail.mean(axis=2)<190)>.75):
            page.lines=[]
            page.pictures=[Picture(bounds,encode(original),'photo-cover')]
            page.mode='image-only'
            page.regions.append(dict(type='photo-cover',bbox=list(bounds)))
            page.warnings.append("首页为整页彩色照片，已按原图保留，封面文字不可直接编辑。")
    if (scan_key and page.mode=='scan' and (page.lines or page.tables) and
        len(page.lines)<=500 and sum(len(g.cells) for g in page.tables)<=300 and
        all(not c.pictures and not c.nested for g in page.tables for c in g.cells.values()) and
        sum(len(p.data) for p in page.pictures)<=2*1024*1024):
        # Freeze before signature overlays and table stitching modify page ownership.
        ocr.scans[scan_key]=deepcopy(page)
        while len(ocr.scans)>6:ocr.scans.popitem(last=False)
    return page
