"""Recover painted hairlines, implicit Latin spaces and ruled captions in digital PDFs."""
from collections import defaultdict
from dataclasses import replace
import re

import cv2
import pypdfium2 as pdf

from .model import Box,Picture
from .tables import color_hex


def grid_ink(grid,curves):
    """Require two-axis evidence and local coverage before replacing Word defaults."""
    if (grid.origin!='vector' or grid.rows<3 or grid.cols<2 or len(grid.cells)>2200
            or any(c.borders is not None or c.pictures or c.nested for c in grid.cells.values())):return 0
    index=defaultdict(list)
    counts=[0,0]
    for r in curves:
        if not r.get('fill') or r.get('stroke') or not 0<min(r['width'],r['height'])<=1.2:continue
        if max(r['width'],r['height'])<4 or len(r.get('pts',()))>10:continue
        x=(r['x0']+r['x1'])/2;y=(r['top']+r['bottom'])/2
        if not grid.box.contains(x,y,1):continue
        if r['width']>r['height']:
            axis,coord,a,b,w=0,y,r['x0'],r['x1'],r['height']
        else:
            axis,coord,a,b,w=1,x,r['top'],r['bottom'],r['width']
        col=color_hex(r.get('non_stroking_color'))
        if col=='FFFFFF':continue
        index[axis,round(coord)].append((coord,a,b,(col,max(2,min(12,round(w*8))))))
        counts[axis]+=1
    if min(counts)<3:return 0
    def match(axis,xy,start,end):
        spans=[]
        for i in range(round(xy)-1,round(xy)+2):
            for mid,a,b,spec in index.get((axis,i),()):
                if abs(xy-mid)<.66 and min(b,end)>max(a,start):
                    spans.append((max(a,start),min(end,b),spec))
        if not spans:return
        covered=0
        edge=start
        for a,b,_ in sorted(spans):
            covered+=max(0,b-max(a,edge))
            edge=max(edge,b)
        if covered>=.86*(end-start):
            return max(spans,key=lambda v:v[1]-v[0])[2]
    proposed=[]
    for c in grid.cells.values():
        a,t,z,b=grid.bounds(c)
        borders=dict(top=match(0,t,a,z),bottom=match(0,b,a,z),
                     left=match(1,a,t,b),right=match(1,z,t,b))
        proposed.append((c,{k:v for k,v in borders.items() if v}))
    if sum(len(v)>=3 for _,v in proposed)<len(proposed)*.82:return 0
    for cell,edges in proposed:
        cell.borders=edges
        cell.painted_edges=True
    return len(proposed)


def restore_word_gaps(cell,source,breaks):
    """Require a visible word gap and corroboration in the independent text layer."""
    tokens=cell.tokens
    if len(tokens)<4 or len(tokens)>250 or any(len(t.text)!=1 or t.field_fill or t.inline_math
          or t.rotated or t.confidence is not None for t in tokens):return 0
    key=''.join(t.text for t in tokens if t.text.strip())
    if not re.fullmatch(r"[A-Za-z][A-Za-z(),.'&/\-]{3,}",key):return 0
    hits=[m.start() for m in re.finditer(re.escape(key),source)]
    if not 1<=len(hits)<=32:return 0
    out=[];j=0;added=0
    for t in tokens:
        if out and t.text.isalpha() and out[-1].text.isalpha():
            left=out[-1];gap=t.box.left-left.box.right;em=min(left.size,t.size)
            if (.16*em<gap<.62*em and abs(t.box.y-left.box.y)<.18*em
                    and all(h+j in breaks for h in hits)):
                box=Box(left.box.right,t.box.top,t.box.left,t.box.bottom)
                out.append(replace(t,text=' ',box=box,measured_advance=None))
                added+=1
        out.append(t)
        if t.text.strip():j+=1
    if added:cell.tokens=out
    return added


def horizontal(pg,raster,page,render,encode,dpi):
    """Copy only verified, text-free separator strips. Never paint through a grid."""
    if len(pg.lines)>90 or page.labels:return 0
    restored=0
    for line in pg.lines:
        thick=line.get('linewidth') or 0.
        if (not line.get('stroke') or not .12<=thick<=36 or line['height']>.15
                or line['width']<.26*page.width or line.get('dash') and line['dash'][0]):continue
        y=line['top'];pad=thick/2+.5
        band=Box(max(0,line['x0']-.4),max(0,y-pad),min(page.width,line['x1']+.4),min(page.height,y+pad))
        if band.w<=0 or band.h<.3 or any(band.overlap(obj.box)>.03 for obj in page.tables+page.pictures):continue
        if page.footer and band.overlap(page.footer.box)>.15:continue
        live=[t for l in page.lines if l.box.top<band.bottom and l.box.bottom>band.top
              for t in l.tokens if t.text.strip() and band.contains(t.box.x,t.box.y)]
        if thick>4 and not live:continue
        if thick<=4 and live:continue
        image=render(raster,min(216,max(144,dpi)),clip=band,hide_text=True,strict_hide=True)
        if not image.size or (image.min(axis=2)<235).mean()<.05:continue
        if thick>4:
            if image[image.shape[0]//2].mean()>175:continue
            # Foreground is the source's original white text when the old
            # visibility fallback changed it to dark blue for a white page.
            light={(round(c['x0'],2),round(c['top'],2)) for c in pg.chars
                   if color_hex(c.get('non_stroking_color'))=='FFFFFF'}
            if not all((round(t.box.left,2),round(t.box.top,2)) in light for t in live):continue
            for t in live:
                t.color='FFFFFF'
                if t.font.startswith('Neuzeit'):t.font='Arial'
        page.pictures.append(Picture(band,encode(image),'header-rule' if thick<=4 else 'caption-band'))
        restored+=1
    return restored


def face_metrics(page):
    """Map common embedded Latin family names to a locally measurable typeface."""
    from .native_zones import _measure,_em
    from .native_faces import _lines
    count=0
    for group in _lines(page):
        for t in group:
            if (t.rotated or t.inline_math or t.confidence is not None or t.field_fill
                    or len(t.text)!=1 or not t.text.isascii() or t.size<4):continue
            old=t.font
            if (re.fullmatch(r'SFRM\d+|CMR\d+',old) or old in ('SabonMTStd','AGaramondPro','FreightTextProBook')):
                t.font='Times New Roman'
                _measure(t)
            elif old in ('NeuzeitSLTStd','SourceSansPro','MyriadPro','Arial'):
                face='arial'+('bi' if t.bold and t.italic else 'bd' if t.bold else 'i' if t.italic else '')+'.ttf'
                advance=_em(face,t.text)
                if not advance:continue
                t.font='Arial'
                t.measured_advance=advance*(round(t.size*2)*.5)
            else:continue
            count+=1
    return count


def recover(pg,raster,page,render,encode,dpi):
    if (page.mode in ('text','mixed') and not page.fields and not page.rotation
            and not any(r['type'] in ('reading-columns','editable-math','vision-frames') for r in page.regions)
            and (any(r.get('route') in ('paired-plots','sloped-lines','cover-art') for r in page.regions)
                 or any(t.font.startswith(('SabonMTStd','SFRM','NeuzeitSLTStd')) for l in page.lines+page.labels for t in l.tokens))):
        count=face_metrics(page)
        if count:page.regions.append(dict(type='type-style',measured=count))
    if (page.rotation or pg.rotation or page.fields or any(pg.cropbox[:2]) or page.labels
            or page.mode not in ('text','mixed') or max(page.width,page.height)>1400
            or any(r['type'] in ('source-panel','native-zones','native-details','image-ocr','flow-fallback',
                                  'reading-columns','editable-math','section-fit','open-edges') for r in page.regions)):return
    cells=gaps=0
    try:
        if page.tables and 8<=len(pg.curves)<=5000:
            from .native_zones import _boundaries
            info=None
            for grid in page.tables:
                touched=grid_ink(grid,pg.curves)
                if not touched:continue
                cells+=touched
                if info is None:
                    text=raster.get_textpage()
                    try:info=_boundaries(text.get_text_bounded())
                    finally:text.close()
                gaps+=sum(restore_word_gaps(c,*info) for c in grid.cells.values())
                from .native_zones import _em
                for cell in grid.cells.values():
                    for t in cell.tokens:
                        if (t.font=='Arial' and len(t.text)==1 and t.text.isascii()
                                and t.confidence is None and not t.field_fill and not t.inline_math):
                            family='arial'+('bi' if t.bold and t.italic else 'bd' if t.bold else 'i' if t.italic else '')+'.ttf'
                            em=_em(family,t.text)
                            if em:t.measured_advance=em*round(2*t.size)*.5
        strips=horizontal(pg,raster,page,render,encode,dpi) if 0<len(pg.lines)<=18 else 0
        if cells or strips:page.regions.append(dict(type='open-rules',cells=cells,spaces=gaps,strips=strips))
    except (ValueError,RuntimeError,OverflowError,pdf.PdfiumError,cv2.error):
        page.warnings.append('部分装饰线无法确认，请核对表格边框和图题。')
