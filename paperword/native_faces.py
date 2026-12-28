"""Recover PDF face information before writing Word run properties."""
from __future__ import annotations
from collections import defaultdict
from functools import lru_cache
from statistics import median
import re
import pypdfium2 as pdf

# Interpret the full PostScript name. Only strip an actual subset prefix.
_PREFIX=re.compile(r'^[A-Z]{6}\+')
_SECTION=re.compile(r'^(?:[A-Z]|\d{1,3})(?:\.\d{1,3}){0,3}\.?$')
_CJK_HEADING=re.compile(r'^第[一二三四五六七八九十百零〇\d]+[章节篇部]')


@lru_cache(maxsize=1024)
def face(name):
    key=_PREFIX.sub('',name).casefold().replace(' ','')
    weight=bool(re.search(r'(?:bold|heavy|demi|(?:-|,)black|^cmbx\d|^cmbxti\d|^simhei$)',key))
    slant=bool(re.search(r'italic|oblique|(?:regu|medi|bold|-)ital(?:mt)?$|^cm(?:ti|sl|bxti)\d',key))
    family=None
    if key.startswith(('nimbusromno9l-','nimbusroman-')):
        family='Times New Roman'
        weight=weight or key.startswith(('nimbusromno9l-medi','nimbusroman-bold'))
    elif re.fullmatch(r'(?:sftt|cmtt)\d+',key):
        family='Courier New'
    elif key.startswith('nimbussanl-'):
        family='Arial'
    elif key.startswith('nimbusmonl-'):
        family='Courier New'
    return family,weight,slant


def _lines(page):
    for line in (*page.lines,*page.labels):
        if not line.equation and not line.rtl:
            yield line.tokens
    for g in page.tables:
        for cell in g.cells.values():
            yield cell.tokens


def _sample(text,token,height):
    if len(token.text)!=1 or not token.text.isalpha():return None
    i=text.get_index(token.box.x,height-token.box.y,.65,.65)
    if i is None or pdf.raw.FPDFText_GetUnicode(text,i)!=ord(token.text):
        return None
    weight=pdf.raw.FPDFText_GetFontWeight(text,i)
    return weight if 100<=weight<=1000 else None


def _outline(page):
    if len(page.lines)<4 or any(r.get('type')=='reading-columns' for r in page.regions):
        return
    prose=[l.size for l in page.lines if len(l.text)>=20 and not l.equation]
    if not prose:return
    normal=median(prose)
    for i,line in enumerate(page.lines):
        if (line.equation or line.rtl or not 2<=len(line.text)<=105
                or line.box.y>page.height*.94 or line.text.endswith(('。',';','；','?','？',','))):
            continue
        visible=[t for t in line.tokens if t.text.strip()]
        if not visible or any(t.inline_math or t.field_fill or t.rotated or t.confidence is not None
                              or not t.bold for t in visible):
            continue
        if i and line.box.top-page.lines[i-1].box.bottom<.42*line.size:
            continue
        prefix=line.text.split(maxsplit=1)
        marker=prefix[0] if len(prefix)==2 and _SECTION.fullmatch(prefix[0]) else ''
        if not marker and line.size<1.13*normal and not _CJK_HEADING.match(line.text):
            continue
        if line.size<normal*.94:continue
        line.outline_level=min(3,marker.rstrip('.').count('.')) if marker else 0
        if marker:
            first=''
            for j,t in enumerate(line.tokens):
                if t.text.isspace() and first==marker and t.box.w>=line.size*.58:
                    line.section_gap=j
                    break
                first+=t.text


def measure_open_sans(page):
    """Match the printed advance in dense Latin paragraphs on both renderers."""
    if page.labels:return
    columns=any(r['type']=='reading-columns' for r in page.regions)
    if (not page.tables and not getattr(page,'pictures',None) and len(page.lines)>=35
            and sum(t.font=='MyriadPro' and t.text.isascii() for l in page.lines for t in l.tokens)>=2100):
        family='MyriadPro'
    else:
        if columns:return
        family='OpenSans'
        wide=[l for l in page.lines if not l.equation and not l.rtl and l.box.w>.72*page.width and
              sum(t.font==family and t.text.isascii() for t in l.tokens)>=50]
        if len(wide)<3:return
    from .native_zones import _em
    count=0
    for group in _lines(page):
        for t in group:
            if (t.font!=family or t.rotated or t.inline_math or t.field_fill
                    or t.confidence is not None or len(t.text)!=1
                    or not (ord(t.text)<0x250 or 0x2000<=ord(t.text)<=0x206f or 0xfb00<=ord(t.text)<=0xfb06)):continue
            face='calibri'+('z' if t.bold and t.italic else 'b' if t.bold else 'i' if t.italic else '')+'.ttf'
            em=_em(face,t.text)
            if not em:continue
            t.font='Calibri'
            t.measured_advance=em*round(2*t.size)*.5
            count+=1
    if count:page.regions.append(dict(type='measured-body',characters=count))


def restore(page,raster,chars,dx=0,dy=0):
    """Use coordinates, never guessed title keywords, for character ownership."""
    if page.mode not in ('text','mixed') or page.rotation or page.fields or not chars:
        return
    charts=any(r.get('route') in ('horizontal-plots','line-plots','plot-panel') for r in page.regions)
    tags={}
    for ch in chars:
        raw=ch.get('fontname') or ''
        rgb=ch.get('non_stroking_color')
        cmyk=tuple(rgb) if isinstance(rgb,(tuple,list)) and len(rgb)==4 else None
        if not (charts or cmyk or any(face(raw)) or re.search(r'(?:medium|[-,]medi|[-,]bd(?:mt)?$)',raw,re.I)):
            continue
        pos=(round(ch['x0']-dx,2),round(ch['top']-dy,2),ch.get('text'))
        tags[pos]=(raw,cmyk)
    if not tags:return measure_open_sans(page)
    groups=defaultdict(list)
    for tokens in _lines(page):
        for t in tokens:
            if t.confidence is not None or t.rotated or t.field_fill or t.inline_math:
                continue
            key=tags.get((round(t.box.left,2),round(t.box.top,2),t.text))
            if key:groups[key].append(t)
    if not groups:return measure_open_sans(page)
    from .native_zones import _measure
    from .vector_background import glyph_color
    text=None
    changed=0
    try:
        if not dx and not dy and (charts or any(c or re.search(r'[-,](?:medi|bd)',n,re.I)
                                                 for n,c in groups)):
            try:
                text=raster.get_textpage()
            except pdf.PdfiumError:
                # Optional decoration evidence cannot block text export.
                text=None
        for (name,cmyk),tokens in groups.items():
            family,bold,italic=face(name)
            if text is not None and re.search(r'[-,](?:medi|bd)',name,re.I):
                evidence=[]
                for t in tokens[:12]:
                    value=_sample(text,t,page.height)
                    if value:evidence.append(value)
                    if len(evidence)==3:break
                if len(evidence)>=2 and median(evidence)>=650:
                    bold=True
            colour=None
            if not charts and cmyk and text is not None and max(cmyk[:3])-min(cmyk[:3])>.03:
                for t in tokens[:10]:
                    if len(t.text)!=1 or not t.text.strip():continue
                    colour=glyph_color(text,t,page.height)
                    if colour and min(bytes.fromhex(colour))<210:break
                    colour=None
            for t in tokens:
                old=t.font,t.bold,t.italic,t.color
                t.bold=t.bold or bold
                t.italic=t.italic or italic
                if charts and text is not None and len(t.text)==1 and t.text.strip() and not t.highlight:
                    rgb=glyph_color(text,t,page.height)
                    if rgb and min(bytes.fromhex(rgb))<220:
                        t.color=rgb
                elif colour and not t.highlight and t.color not in ('182943','FFFFFF'):
                    t.color=colour
                if family and t.font.startswith(('Nimbus','SFTT','CMTT')):
                    t.font=family
                if old!=(t.font,t.bold,t.italic,t.color):
                    if family or t.measured_advance is not None:
                        _measure(t)
                    changed+=1
    finally:
        if text is not None:text.close()
    # Inferred word spaces have no painted PDF glyph. Use their neighbours
    # so selecting an entire bold heading does not report mixed formatting.
    for tokens in _lines(page):
        for i,t in enumerate(tokens):
            if not t.text.isspace() or not 0<i<len(tokens)-1:continue
            a,z=tokens[i-1],tokens[i+1]
            if (a.font,a.bold,a.italic,a.color)==(z.font,z.bold,z.italic,z.color):
                t.font,t.bold,t.italic,t.color=a.font,a.bold,a.italic,a.color
                if a.measured_advance is not None:_measure(t)
    measure_open_sans(page)
    _outline(page)
    count=sum(l.outline_level is not None for l in page.lines)
    if changed or count:page.regions.append(dict(type='native-faces',characters=changed,headings=count))
