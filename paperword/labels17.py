"""Keep captioned paths as artwork and put horizontal native labels back in Word."""
import re
from types import SimpleNamespace
from .model import Box,Picture,Line
from .poster import runs


def draw(page,box,labels,raster,render,encode,dpi,kind,pieces=0,*,strict=False):
    import numpy as np
    crop=render(raster,dpi,clip=box)
    if not crop.size:return False
    live=[t for t in labels if not t.rotated and 3<=t.size<=32 and not t.field_fill]
    groups=[]
    for line in runs(SimpleNamespace(lines=[Line(box,live)])):
        group=None
        for t in line.tokens:
            if group is None or t.box.left-group.box.right>.72*t.size:
                group=Line(t.box,[])
                groups.append(group)
            group.tokens.append(t)
            group.box=group.box.union(t.box)
    h,w=crop.shape[:2]
    sx,sy=w/box.w,h/box.h
    added=[]
    if 0<len(groups)<=185:
        background=render(raster,dpi,hide_text=True,clip=box,**({'strict_hide':True} if strict else {}))
        if background.shape==crop.shape:
            changed=np.any(background!=crop,axis=2)
            # Remove glyph pixels only if the corresponding Word text will be emitted.
            for line in groups:
                b=line.box
                if not line.text or b.w<1 or b.h<1 or b.w>page.width*.8:continue
                x0=max(0,round((b.left-box.left-1)*sx))
                x1=min(w,round((b.right-box.left+1)*sx))
                y0=max(0,round((b.top-box.top-1.1)*sy))
                y1=min(h,round((b.bottom-box.top+1.1)*sy))
                if x1<=x0 or y1<=y0 or not changed[y0:y1,x0:x1].any():continue
                crop[y0:y1,x0:x1]=background[y0:y1,x0:x1]
                added.append(line)
    page.pictures.append(Picture(box,encode(crop),'captioned-figure'))
    page.labels.extend(added)
    page.regions.append(dict(type=kind,bbox=list(box),pieces=pieces,labels=len(labels),
                             editable_labels=len(added),editable_chars=sum(len(l.text) for l in added)))
    if added:
        page.warnings.append(f'图内 {len(added)} 组横排标签可在 Word 文本框中编辑。旋转文字、图像内的字可能仍为图片，请核对。')
    else:page.warnings.append('插图按图保留，图内文字不可编辑。')
    return True


def chart(pg,page,images,tokens,raster,render,encode,dpi):
    """Reject false table grids only inside a confirmed full-width upper figure."""
    if (len(page.tables)<2 or page.rotation or pg.rotation or any(pg.cropbox[:2])
            or len(pg.curves)<25 or len(tokens)<500 or page.pictures):return
    from .geometry import as_lines
    lines=as_lines(tokens)
    caption=next((l for l in lines if .19*page.height<l.box.top<.41*page.height
                  and l.box.w>.52*page.width and re.match(r'^(Figure|Fig\.?|图)\s*\d+[.:：、]',l.text)),None)
    if caption is None:return
    end=caption.box.top-2
    if any(t.origin!='vector' or t.box.bottom>end or t.box.w>.49*page.width for t in page.tables):return
    if any(l.box.top<end and (len(l.text)>85 or re.match(r'^(Table|表)\s*\d',l.text)) for l in lines):return
    if any(i.top<end<i.bottom for i in images):return
    top=max(0,min((e['top'] for e in pg.curves+pg.lines+pg.rects if e['top']<end),default=end)-4)
    if top>page.height*.18:return
    box=Box(0,top,page.width,end)
    labels=[t for t in tokens if box.contains(t.box.x,t.box.y)]
    if not labels or len(labels)>900 or any(t.field_fill for t in labels):return
    if any(i.top<top<i.bottom for i in images):return
    if any(t.box.top<top or t.box.bottom>end for t in page.tables):return
    if not draw(page,box,labels,raster,render,encode,dpi,'diagram',len(images)):return
    page.tables.clear()
    page.mode='mixed'
    images[:]=[b for b in images if not box.contains(b.x,b.y)]
    ids=set(map(id,labels))
    tokens[:]=[t for t in tokens if id(t) not in ids]


def below_caption(page):
    from dataclasses import replace
    from .columns import detect
    if not any(r['type']=='diagram' for r in page.regions):return
    for i in range(1,min(len(page.lines)-18,12)):
        line=page.lines[i]
        if line.box.top-page.lines[i-1].box.bottom<line.size*.83:continue
        layout=detect(replace(page,lines=page.lines[i:]))
        if layout and layout['first']==0:
            from .native14 import space_latin
            space_latin(replace(page,lines=page.lines[:i]))
            layout.update(first=i,end=i+layout['end'],art=True)
            return layout


def write(anchor,page,*,tabs=None):
    """VML text boxes are page-anchored. Their paragraphs do not participate in body flow."""
    from lxml import etree as et
    from docx.shared import Pt
    from docx.text.paragraph import Paragraph
    from docx.oxml import OxmlElement
    from .writer import write_line
    ns='urn:schemas-microsoft-com:vml'
    slide=any(r.get('route')=='chart-slide' for r in page.regions)
    spread=any(r.get('route')=='reading-spread' for r in page.regions)
    for i,line in enumerate(page.labels):
        b,s=line.box,line.size
        row=tabs.get(id(line)) if tabs else None
        if row:b=b.union(row[-1].box)
        width=max(4,min(page.width-b.left,b.w+s*1.1+1))
        if slide and b.w>8*s and s>=12:
            # Avoid a second line over the subtitle if Writer substitutes a
            # wider display face. Never cross the next label's origin.
            edge=min((l.box.left for l in page.labels if l.box.left>b.right
                      and l.box.top<b.bottom and b.top<l.box.bottom),default=page.width)
            width=max(width,min(edge-b.left-1,b.w*1.24))
        from .chartfit import extra
        room=extra(page,line,width)
        height=max(b.h+3,s*1.65)
        if line.rtl:
            width=min(b.right,b.w*1.07+s)
            b=b._replace(left=b.right-width)
        style=(f'position:absolute;margin-left:{b.left:.2f}pt;margin-top:{max(0,b.top-.115*s):.2f}pt;'
               f'width:{width+room:.2f}pt;height:{height:.2f}pt;z-index:{2000+i};'
               'mso-position-horizontal-relative:page;mso-position-vertical-relative:page;mso-wrap-style:none')
        if line.axis_rotation:
            width=s*1.6
            height=b.h+s*1.7
            style=(f'position:absolute;margin-left:{b.x-width/2:.2f}pt;margin-top:{b.y-height/2:.2f}pt;'
                   f'width:{width:.2f}pt;height:{height:.2f}pt;z-index:{2000+i};'
                   'mso-position-horizontal-relative:page;mso-position-vertical-relative:page;mso-wrap-style:none')
        pict=OxmlElement('w:pict')
        shape=et.SubElement(pict,'{'+ns+'}rect',nsmap={'v':ns},id=f'Figure_{page.number}_{i}',style=style,filled='f',stroked='f')
        tb=et.SubElement(shape,'{'+ns+'}textbox',inset='0,0,0,0',style='mso-fit-shape-to-text:f')
        if line.axis_rotation:
            direction='bottom-to-top' if line.axis_rotation<0 else 'top-to-bottom'
            tb.set('style',f'mso-fit-shape-to-text:f;layout-flow:vertical;mso-layout-flow-alt:{direction}')
        body=OxmlElement('w:txbxContent')
        tb.append(body)
        p=OxmlElement('w:p')
        body.append(p)
        para=Paragraph(p,anchor._parent)
        para.paragraph_format.line_spacing=Pt(s*1.16)
        if row:
            for j,part in enumerate(row):
                if j:
                    para.paragraph_format.tab_stops.add_tab_stop(Pt(part.box.left-b.left))
                    para.add_run().add_tab()
                write_line(para,part,part.box.w+s,True,stretch=.98)
        elif line.axis_rotation:
            from .writer import styled
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            para.alignment=WD_ALIGN_PARAGRAPH.CENTER
            styled(para.add_run(line.text),line.tokens[0],s)
        elif line.rtl:
            from .arabic_tex import write as rtl_text
            rtl_text(para,line)
        else:
            title=spread and s>=20 and len(line.text)>=8
            write_line(para,line,width,True,shrink=.94 if title else 1.,stretch=.96 if title else .98)
        anchor.add_run()._r.append(pict)
