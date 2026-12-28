"""Independent high-fidelity repairs for narrow marginal text and damaged symbol maps."""
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import median
from ctypes import create_string_buffer
import re
import cv2
import pypdfium2 as pdf

from .model import Box,Line
from .geometry import as_lines
from .layout_recovery import HAN
from .native_zones import _islands,_parts,_measure,_boundaries


def numbered_page(page):
    """Combine a separated folio with two layout dashes only on a verified page."""
    if not page.lines:return
    for line in page.lines:
        visible=[t for t in line.tokens if t.text.strip()]
        # Fangzheng Heiti subset names do not contain a literal Bold suffix.
        if (2<=len(visible)<=50 and sum(t.font=='FZHTK' for t in visible)>=.8*len(visible)
                and all(t.font=='FZHTK' or re.fullmatch('[、.，。:：]',t.text) for t in visible)):
            for token in visible:
                token.font='黑体'
                token.bold=True
            line.outline_level=0
    rule=page.lines[-1];folio=page.footer
    if not folio or not folio.text.isdecimal() or rule.box.top<.87*page.height:return
    pair=[t for t in rule.tokens if t.text.strip()]
    if (len(pair)!=2 or any(t.text not in '—–-' for t in pair)
            or not pair[0].box.right<=folio.box.left<folio.box.right<=pair[1].box.left
            or abs(rule.box.y-folio.box.y)>folio.size*1.2
            or abs(rule.box.x-folio.box.x)>folio.size*.4):return
    fixed=[replace(t,box=t.box._replace(top=rule.box.top,bottom=rule.box.bottom)) for t in folio.tokens]
    page.footer=Line(rule.box,[pair[0],*fixed,pair[1]])
    page.lines.pop()


def displaced_numbers(chars,raster):
    """Admit larger offsets only where an independent printed glyph fits the row."""
    if not 100<=len(chars)<=16000:return chars,0
    rows=defaultdict(list)
    digits=[]
    for i,c in enumerate(chars):
        m=c.get('matrix')
        if not m or abs(m[1])+abs(m[2])>.001 or not 6<=c.get('size',0)<=26:continue
        x=c.get('text','')
        if HAN.fullmatch(x):
            rows[round(m[5],1)].append(c)
        elif re.fullmatch('[0-9０-９%％]',x):
            digits.append((i,c,m[5]))
    if len(digits)<4 or len(rows)<3:return chars,0
    anchors={key:(median(c['top'] for c in cs),median(c['size'] for c in cs),
                  min(c['x0'] for c in cs),max(c['x1'] for c in cs))
             for key,cs in rows.items() if len(cs)>=4 and max(c['top'] for c in cs)-min(c['top'] for c in cs)<1.5}
    proposals=defaultdict(list)
    for i,c,y in digits:
        em=c['size']
        if abs(c['top']-(raster.get_height()-y))>.20*em:continue
        matches=[k for k in anchors if abs(k-y)<.19*em]
        if len(matches)!=1:continue
        k=matches[0]
        top,s,x0,x1=anchors[k]
        if (.94*em<=s<=1.06*em and .42*em<c['top']-top<1.12*em
                and x0-4*em<c['x0']<x1+4*em):
            proposals[c.get('fontname'),round(em,1)].append((i,k,top))
    groups=[g for g in proposals.values() if len(g)>=4 and len({a[1] for a in g})>=2]
    if not groups:return chars,0
    height=raster.get_height()
    out=chars.copy()
    layer=raster.get_textpage()
    try:
        raw=pdf.raw
        count=0
        for g in groups:
            hits=0
            for i,k,top in g:
                c=chars[i];em=c['size']
                probe=layer.get_index(c['x0']+c['width']*.42,height-top-em*.5,em*.16,em*.13)
                if probe is None or raw.FPDFText_GetUnicode(layer,probe)!=ord(c['text']):continue
                a,b,x,y=layer.get_charbox(probe)
                if abs(height-(b+y)/2-(top+em*.5))<em*.28 and abs((a+x)/2-(c['x0']+c['width']/2))<.48*em:
                    hits+=1
            if hits<len(g)*.72:continue
            for i,k,top in g:
                c=chars[i]
                out[i]=dict(c,top=top,bottom=top+c['bottom']-c['top'])
            count+=len(g)
        return out,count
    finally:layer.close()


def _vertical(page,chars):
    """Collect 90-degree runs by column, splitting disjoint labels on the same axis."""
    coords={(round(c['x0'],2),round(c['top'],2)):c.get('matrix') for c in chars}
    groups=defaultdict(list)
    for l in page.lines:
        for t in l.tokens:
            m=coords.get((round(t.box.left,2),round(t.box.top,2)))
            if not m or abs(m[0])+abs(m[3])>.005 or abs(m[1])<.9 or m[1]*m[2]>=0:continue
            groups[round(t.box.x,1),-90 if m[1]>0 else 90].append(t)
    labels=[];owned=set()
    for (_,angle),g in groups.items():
        bands=[]
        for t in sorted(g,key=lambda a:a.box.y,reverse=angle<0):
            if not bands or abs(t.box.y-bands[-1][-1].box.y)>1.45*t.box.w:bands.append([])
            bands[-1].append(t)
        for band in bands:
            if not 3<=len(band)<=100:continue
            box=band[0].box
            for t in band:box=box.union(t.box)
            if box.h<1.55*box.w or box.w<4 or box.w>35:continue
            value=''
            last=None
            for t in band:
                if last and not (t.text.isspace() or last.text.isspace()):
                    gap=abs(t.box.y-last.box.y)-(t.box.h+last.box.h)/2
                    if gap>.15*box.w:value+=' '
                value+=t.text
                last=t
            if not value.strip():continue
            size=median(t.box.w for t in band)
            name=band[0].font
            if name in ('NotesEsa','TheSansOsF'):
                name='Calibri'
                size=min(size,box.h/(.60*max(1,len(value))))
            tok=replace(band[0],box=box,text=value.strip(),size=size,font=name,
                        rotated=False,measured_advance=None)
            labels.append(Line(box,[tok],axis_rotation=angle))
            owned.update(map(id,band))
    return labels,owned


def _split_data_rows(pg,grid):
    """Intersect independent rules on both sides of a swallowed horizontal grid."""
    if (grid.origin!='vector' or grid.cols!=2 or grid.rows!=2 or
        any(c.nested or c.pictures for c in grid.cells.values()) or
        (1,0) not in grid.cells or (1,1) not in grid.cells or
        grid.ys[-1]-grid.ys[1]<110):return None
    rule_sets=[]
    for col in range(2):
        cell=grid.cells[1,col]
        if cell.across!=1 or cell.down!=1:return None
        b=grid.bounds(cell)
        rule_sets.append([r['top'] for r in pg.rects+pg.lines if r['height']<2 and
            b.top+5<r['top']<b.bottom-5 and min(b.right,r['x1'])-max(b.left,r['x0'])>.88*b.w])
    edges=[]
    for y in sorted(rule_sets[0]):
        if any(abs(y-v)<1.5 for v in rule_sets[1]) and (not edges or y-edges[-1]>3):
            edges.append(y)
    if len(edges)<3:return None
    ys=grid.ys[:2]+edges+[grid.ys[-1]]
    if min(b-a for a,b in zip(ys,ys[1:]))<9:return None
    cells={k:c for k,c in grid.cells.items() if k[0]==0}
    if any(c.down!=1 for c in cells.values()):return None
    for col in range(2):
        old=grid.cells[1,col]
        for i in range(1,len(ys)-1):
            tokens=[t for t in old.tokens if ys[i]<=t.box.y<ys[i+1]]
            if not any(t.text.strip() for t in tokens):return None
            cells[i,col]=replace(old,row=i,tokens=tokens)
        if sum(len(cells[i,col].tokens) for i in range(1,len(ys)-1))!=len(old.tokens):return None
    return replace(grid,ys=ys,cells=cells)


def _sheet(page,pg):
    if page.tables or page.pictures or len(pg.curves)<12 or not page.footer:return False
    return (any(l.text.isdecimal() and l.box.y>page.height*.92 for l in page.lines)
            and sum(l.text.count('•')>=2 for l in page.lines)>=3)


def _math_faces(page):
    counts=Counter(t.font for l in page.lines for t in l.tokens)
    doubled=sum(t.font=='CambriaMath' and len(t.text)==2 and t.text[0]==t.text[1]
                and ord(t.text[0])>65535 for l in page.lines for t in l.tokens)
    if doubled>=3 and counts['CambriaMath']<.28*sum(counts.values()):
        return {'CambriaMath'}
    if (counts['CMEX10']>=10 and sum(v for f,v in counts.items() if f.startswith('NimbusRom'))>.47*sum(counts.values())
            and any(t.font=='CMEX10' and t.text.startswith('(cid:') for l in page.lines for t in l.tokens)):
        return {f for f in counts if f.startswith(('CMR','CMMI','CMEX','CMSY','MSBM'))}
    return set()


def _restore(pg,raster,page,chars,dpi,render,encode,*,displays=()):
    from .extract import font_name
    from .layout_recovery import reserve_side
    from .native_zones import _layout
    vertical,ids=_vertical(page,chars)
    opaque=_math_faces(page)
    sheet=_sheet(page,pg)
    if not (vertical or opaque or sheet):return
    if page.tables and (not opaque or len(page.tables)!=1):return
    found=set()
    def keep(obj):
        buf=create_string_buffer(256)
        if not 0<pdf.raw.FPDFFont_GetBaseFontName(pdf.raw.FPDFTextObj_GetFont(obj),buf,len(buf))<=len(buf):
            raise ValueError('missing face')
        name=font_name(buf.value.decode('latin1'))
        if name not in opaque:return False
        found.add(name)
        return True
    grids=[]
    if page.tables:
        grid=_split_data_rows(pg,page.tables[0])
        if grid is None:return
        grids=[grid]
    layer=render(raster,min(dpi,216),hide_text=True,strict_hide=True,keep_text=keep if opaque else None)
    if found!=opaque:return
    for display in displays:
        # Do not erase a neighbouring drawing or any unidentified glyph.
        h,w=layer.shape[:2]
        b=display.box
        y0,y1=round(h*b.top/page.height),round(h*b.bottom/page.height)
        x0,x1=round(w*(b.left-2)/page.width),round(w*(b.right+2)/page.width)
        if not (0<y0<y1<h and 0<x0<x1<w):return
        if (layer[y0-1:y1+1,:x0].min()<246 or layer[y0-1:y1+1,x1:].min()<246
                or layer[y0-1:y0+2].min()<246 or layer[y1-1:y1+2].min()<246):return
        layer[y0:y1,x0:x1]=255
    for g in grids:
        h,w=layer.shape[:2];b=g.box
        layer[max(0,round((b.top-1)*h/page.height)):round((b.bottom+1)*h/page.height),
              max(0,round((b.left-1)*w/page.width)):round((b.right+1)*w/page.width)]=255
    pictures=_islands(layer,page,encode)
    if not pictures:return
    labels=list(vertical);flow=[]
    live=[];painted=[]
    for line in page.lines:
        part=[]
        for t in line.tokens:
            if id(t) in ids:continue
            if t.font in opaque:
                painted.append(t)
                continue
            if t.text.startswith('(cid:') or '�' in t.text:return
            if t.font in ('TheSansOsF','NotesEsa','GoodDogNew'):
                t=replace(t,font='Calibri')
            part.append(t)
        if not any(t.text.strip() for t in part):continue
        if opaque:
            live.extend(part)
        elif sheet and line.text.isdecimal() and line.box.y>.92*page.height:
            labels.extend(as_lines(part))
        elif sheet and line.text.count('•')>=2:
            # A bullet is a new item even when the previous column ends
            # within a single em of it.
            cuts=[i for i,t in enumerate(part) if t.text=='•']
            if not cuts or cuts[0]!=0:return
            for i,j in zip(cuts,cuts[1:]+[len(part)]):
                labels.extend(as_lines(part[i:j]))
        elif vertical and len(pg.lines)>=10 and len(part)>10 and line.size<=9.3:
            labels.extend(_parts(part,split=.9))
        else:flow.extend(as_lines(part))
    if opaque:
        # Keep interruptions around symbols out of line reflow. Determine their
        # positions from actual rendered ink, not the broken glyph boxes.
        text=raster.get_textpage()
        try:ref=_boundaries(text.get_text_bounded())
        finally:text.close()
        interrupted=[]
        for pic in pictures:
            b=pic.box
            if b.w>.65*page.width and b.h<5:continue
            if b.h>.16*page.height:continue
            interrupted.append(Box(0,b.top,page.width,b.bottom))
        if not interrupted or not painted:return
        flow,placed=_layout(live,None,ref,interrupted)
        if displays:
            # A narrow inline variable may sit in a gap smaller than a space.
            # Separate the runs on its two sides at the original glyph centre.
            from .native_zones import _line
            pieces=[]
            for line in placed:
                centers=sorted(t.box.x for t in painted if line.box.contains(t.box.x,t.box.y))
                cuts=[0]+[i for i,(left,right) in enumerate(zip(line.tokens,line.tokens[1:]),1)
                          if any(left.box.x<x<right.box.x for x in centers)]+[len(line.tokens)]
                for a,z in zip(cuts,cuts[1:]):
                    part=line.tokens[a:z]
                    if any(t.text.strip() for t in part):pieces.append(_line(part,None))
            placed=pieces
        labels.extend(placed)
        if len(flow)<4 and len(labels)<10:return
    if len(labels)>300 or not (flow or labels):return
    if any(t.box.h<=0 for t in painted):return
    # Keep light text over confirmed dark regions. Other pale text remains
    # legible even when a PDF uses a nonstandard colour mapping.
    h,w=layer.shape[:2]
    reverse={(round(c['x0'],2),round(c['top'],2)) for c in chars
             if c.get('non_stroking_color') in (1.0,(1.,),(1.,1.,1.),(0.,0.,0.,0.))}
    for line in labels+flow:
        for t in line.tokens:
            if t.font in ('Times New Roman','Calibri','Consolas'):_measure(t)
            if t.color=='182943' and ((round(t.box.left,2),round(t.box.top,2)) in reverse or line.axis_rotation):
                if layer[min(h-1,int(t.box.y*h/page.height)),min(w-1,int(t.box.x*w/page.width))].mean()<165:
                    t.color='FFFFFF'
    item=replace(page,lines=flow,labels=[],pictures=[],tables=grids,regions=[],warnings=[])
    if grids:
        reserve_side(item,edge=4)
        if not item.labels:return
        labels.extend(item.labels)
    if sheet:
        labels.append(page.footer)
        page.footer=None
    page.lines=item.lines
    page.tables=grids
    page.labels=labels
    page.pictures=pictures
    page.regions=[r for r in page.regions if r['type'] not in ('image','vector-background')]
    page.regions.extend(item.regions)
    page.regions.append(dict(type='native-details',vertical=len(vertical),symbols=len(painted),
                             worksheet=sheet,table_rows=grids[0].rows if grids else 0))
    if painted:
        page.warnings.append('公式字体映射异常，部分符号已按原稿图形保留，不可直接编辑。请核对公式。')
        page.review.append(dict(reason='formula-verify',text='公式原图，请对照 PDF 核对',bbox=list(painted[0].box)))
    if vertical:
        page.warnings.append('已恢复竖排标注，修改图表后请检查方向及位置。')
    page.warnings.extend(item.warnings)


def restore(pg,raster,page,chars,dpi,render,encode):
    if any(r['type']=='verified-numbers' for r in page.regions):
        numbered_page(page)
    if (page.mode not in ('text','mixed') or page.labels or page.fields or page.rotation or
            not 4<=len(page.lines)<=185 or len(chars)>10000 or max(page.width,page.height)>1584
            or any(r['type'] in ('reading-columns','native-zones','image-ocr','flow-fallback') for r in page.regions)
            or any(p.kind not in ('header-rule','image','vector-background') for p in page.pictures)
            or any(l.equation or any(t.inline_math or t.field_fill or t.confidence is not None for t in l.tokens)
                   for l in page.lines)):
        return
    try:
        _restore(pg,raster,page,chars,dpi,render,encode)
    except (ValueError,OverflowError,RuntimeError,pdf.PdfiumError,cv2.error):
        page.warnings.append('局部标注或公式未能安全分离，已保留常规排版。')
