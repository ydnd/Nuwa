"""Preserve diagonal watermark artwork and reconcile mixed-script font metrics."""
from collections import defaultdict
from statistics import median
import ctypes,math
import numpy as np
import pypdfium2 as pdf
from .model import Picture,Box

def standard_marks(pg,chars):
    """Use built-in Dingbats codes only on matching, unremapped Type 1 subsets."""
    import re
    from pdfminer.pdftypes import resolve1
    from pdfminer.psparser import literal_name
    marks={'(cid:51)':'✓','(cid:55)':'✗'}
    if not any(c.get('text') in marks for c in chars):return chars
    allowed=set()
    try:
        fonts=resolve1(pg.page_obj.resources.get('Font',{}))
        for ref in fonts.values():
            f=resolve1(ref)
            if not isinstance(f,dict) or 'Encoding' in f or 'ToUnicode' in f:continue
            if 'BaseFont' not in f or 'Subtype' not in f or literal_name(f['Subtype'])!='Type1':continue
            name=literal_name(f['BaseFont'])
            if not re.fullmatch(r'(?:[A-Z]{6}\+)?(?:Zapf)?Dingbats',name):continue
            i=51-f.get('FirstChar',256)
            widths=resolve1(f.get('Widths',[]))
            if i>=0 and list(widths[i:i+5])==[755,846,762,761,571]:allowed.add(name)
    except (TypeError,ValueError,AttributeError,KeyError):return chars
    if not allowed:return chars
    return [dict(c,text=marks[c['text']],fontname='Segoe UI Symbol')
            if c.get('fontname') in allowed and c.get('text') in marks else c for c in chars]


def tex_fonts(resources):
    """Only recover TeX roman fonts with an explicit one-byte, offset-only CMap."""
    from pdfminer.pdftypes import resolve1
    from pdfminer.psparser import literal_name
    import re
    seen=set()
    def visit(res,depth):
        if depth>6 or not isinstance(res,dict) or id(res) in seen:
            return
        seen.add(id(res))
        for f in resolve1(res.get('Font',{})).values():
            f=resolve1(f)
            if not f or 'ToUnicode' not in f or 'BaseFont' not in f or 'Encoding' in f:
                continue
            name=literal_name(f['BaseFont'])
            if not re.fullmatch(r'(?:[A-Z]{6}\+)?CM(?:R|BX|TI|SL)\d+',name):
                continue
            cmap=resolve1(f['ToUnicode']).get_data()
            match=re.search(rb'\b1\s+beginbfrange\s*<00>\s*<[fF]{2}>\s*<([0-9a-fA-F]{2})00>\s*endbfrange',cmap)
            if (match and cmap.count(b'beginbfrange')==1 and b'beginbfchar' not in cmap
                    and b'/tex-uni'+match[1].lower()+b'-0' in cmap.lower()
                    and 0x34<=int(match[1],16)<=0x9f):
                yield name,int(match[1],16)*256
        for obj in resolve1(res.get('XObject',{})).values():
            sub=resolve1(obj)
            if hasattr(sub,'get') and sub.get('Resources'):
                yield from visit(resolve1(sub.get('Resources')),depth+1)
    return dict(visit(resources,0))

def tex_recover(pg,chars,page):
    import re
    if not any(re.fullmatch(r'(?:[A-Z]{6}\+)?CM(?:R|BX|TI|SL)\d+',c.get('fontname',''))
               and '\u3400'<=(c.get('text') or '')<='\u9fff' for c in chars):
        return chars
    try:
        fonts=tex_fonts(pg.page_obj.resources)
    except (AttributeError,ValueError,KeyError,TypeError):
        return chars
    special={11:'ff',12:'fi',13:'fl',14:'ffi',15:'ffl',39:'’',60:'¡',62:'¿',92:'“',96:'‘',123:'–',124:'—'}
    fixed=0
    out=[]
    for ch in chars:
        if ch['fontname'] in fonts and len(ch['text'])==1:
            code=ord(ch['text'])-fonts[ch['fontname']]
            text=special.get(code,chr(code) if 33<=code<=122 else None)
            if text:
                ch=dict(ch,text=text,fontname='Times New Roman')
                fixed+=1
        out.append(ch)
    if fixed:
        page.regions.append(dict(type='tex-cmap',glyphs=fixed))
        page.warnings.append(f'按 TeX 字体编码修复了 {fixed} 个字符，原文字层与可见字形不同，请对照原件确认。')
    return out

def overlapping_prices(page,tokens):
    """A label and its price can be drawn in separate overlapping PDF runs."""
    import re
    for i,colon in enumerate(tokens):
        if colon.text not in (':','：') or i<2 or i+4>=len(tokens):continue
        first=tokens[i+1]
        s=colon.size
        if not (.25*s<colon.box.right-first.box.left<2.4*s):continue
        candidate=''.join(t.text for t in tokens[i+1:i+26])
        match=re.match(r'[¥￥$€£]?[+-]?(?:[0-9]{1,3}(?:[,.][0-9]{3})+|[0-9]{1,12})[.,][0-9]{2}(?![.,0-9])',candidate)
        if not match:continue
        end=i+1+len(match[0])
        start=i
        while start>0 and start>i-12:
            a,b=tokens[start-1],tokens[start]
            if abs(a.box.y-colon.box.y)>.12*s or abs(b.box.left-a.box.right)>.23*s:break
            start-=1
            if a.box.left<first.box.left-2*s:break
        run=tokens[start:end]
        if (start>=i or not any(t.text.isalpha() for t in tokens[start:i]) or
            any(t.confidence is not None or t.rotated or t.field_fill or t.inline_math or
                len(t.text)!=1 or not .85*s<=t.size<=1.15*s or t.box.w<=0 or
                abs(t.box.y-colon.box.y)>.12*s for t in run)):continue
        if any(abs(a.box.right-b.box.left)>.23*s for a,b in zip(tokens[i+1:end-1],tokens[i+2:end])):continue
        region=run[0].box.union(run[-1].box)
        if region.right<=colon.box.right or run[0].box.left>=first.box.left:continue
        if any(region.overlap(g.box)>0 for g in page.tables):continue
        if any(t.box.overlap(region)>.2 for j,t in enumerate(tokens) if not start<=j<end):continue
        # Keep the original outer bounds and digit sequence. Repack only the
        # end of the label and the number, leaving the neighbouring column alone.
        gap=.28*s
        factor=region.w/(sum(t.box.w for t in run)+gap)
        if not .70<=factor<1:continue
        x=region.left
        for t in run:
            right=x+factor*(t.box.w+(gap if t is colon else 0))
            t.box=t.box._replace(left=x,right=right)
            x=right
        colon.text+=' '
        page.review.append(dict(reason='overlap-price',text=match[0],bbox=list(region)))


def space_latin(page):
    from dataclasses import replace
    for line in page.lines:
        if line.equation or sum(t.text.isalpha() and (t.text.isascii() or
                0x400<=ord(t.text[0])<=0x52f) for t in line.tokens)<8:
            continue
        out=[]
        for t in line.tokens:
            if out and out[-1].text.strip() and t.text.strip():
                prev=out[-1]
                gap=t.box.left-prev.box.right
                if (.17*t.size<gap<1.25*t.size and all(ord(c)<256 or 0x400<=ord(c)<=0x52f
                        for c in (prev.text[-1],t.text[0]))):
                    out.append(replace(t,box=Box(prev.box.right,t.box.top,t.box.left,t.box.bottom),text=' '))
            out.append(t)
        line.tokens=out

def baseline_chars(chars):
    """Only align similar-size glyphs on an identical PDF text baseline."""
    anchors=defaultdict(list)
    # Some Korean subsets have positive descent: their reported boxes
    # START below the baseline, pushing Hangul into the following line.
    fonts={c.get('fontname') for c in chars if c.get('matrix') and
           any('가'<=k<='힣' for k in c.get('text','')) and c['bottom']>c['top'] and
           c.get('y1',float('inf'))<=c['matrix'][5]+.06*c['size']}
    if fonts:
        corrected=[]
        for ch in chars:
            m=ch.get('matrix')
            if (ch.get('fontname') in fonts and m and abs(m[1])+abs(m[2])<.001
                    and ch.get('y1',float('inf'))<=m[5]+.06*ch['size']):
                shift=m[5]+.80*ch['size']-ch['y1']
                if 0<shift<1.1*ch['size']:
                    ch=dict(ch,top=ch['top']-shift,bottom=ch['bottom']-shift)
            corrected.append(ch)
        chars=corrected
    def key(ch):
        m=ch.get('matrix')
        return (round(m[5],1),round(ch['size'])) if m and abs(m[1])+abs(m[2])<.001 else None
    for ch in chars:
        text=ch.get('text','')
        if len(text)==1 and '\u3400'<=text<='\u9fff':
            k=key(ch)
            if k is not None:
                anchors[k].append(ch['top'])
    levels={k:median(ys) for k,ys in anchors.items() if len(ys)>=5 and max(ys)-min(ys)<2}
    if not levels:
        return chars
    out=[]
    for ch in chars:
        if (ch.get('text') or '').isascii() and ch.get('matrix'):
            top=levels.get(key(ch))
            if top is not None and .42*ch['size']<abs(top-ch['top'])<.93*ch['size']:
                ch=dict(ch,top=top,bottom=top+ch['bottom']-ch['top'])
        out.append(ch)
    return out

def watermark(pg,chars,page,render,encode):
    """Render only the overlapping oblique layer. Restore all page objects before returning."""
    if pg.get_rotation() or len(chars)<200:
        return chars
    diagonal=[c for c in chars if c.get('matrix') and c['size']>34
              and .45<abs(c['matrix'][1])/max(.00001,abs(c['matrix'][0]))<2.2]
    if not 3<=len(diagonal)<=70 or len(diagonal)>.08*len(chars):
        return chars
    bounds=Box(max(0,min(c['x0'] for c in diagonal)-6),max(0,min(c['top'] for c in diagonal)-6),
               min(page.width,max(c['x1'] for c in diagonal)+6),min(page.height,max(c['bottom'] for c in diagonal)+6))
    if not (bounds.w>page.width*.24 and bounds.h>page.height*.14 and bounds.contains(page.width/2,page.height/2)
            and sum(c['size']<24 and bounds.contains(c['x0'],c['top']) for c in chars)>60):
        return chars
    raw=pdf.raw
    if not hasattr(raw,'FPDFText_GetTextObject') or not hasattr(raw,'FPDFPageObj_GetIsActive'):
        return chars
    def address(o):
        return ctypes.cast(o,ctypes.c_void_p).value
    tp=pg.get_textpage()
    try:
        ids=set()
        for i in range(tp.count_chars()):
            angle=raw.FPDFText_GetCharAngle(tp,i)
            if angle>=0 and .45<abs(math.tan(angle))<2.2:
                o=raw.FPDFText_GetTextObject(tp,i)
                if o:ids.add(address(o))
    finally:
        tp.close()
    if not ids:
        return chars
    hidden=[]
    try:
        seen=set()
        for obj in pg.get_objects():
            if obj.type==raw.FPDF_PAGEOBJ_FORM:
                continue
            if address(obj) in ids:
                seen.add(address(obj))
                continue
            active=ctypes.c_int()
            if not raw.FPDFPageObj_GetIsActive(obj,ctypes.byref(active)):
                return chars
            if active.value:
                if not raw.FPDFPageObj_SetIsActive(obj,False):
                    return chars
                hidden.append(obj)
        if seen!=ids:
            return chars
        im=render(pg,165,clip=bounds)
        coverage=np.mean(np.min(im,axis=2)<253) if im.size else 0
        if not .002<coverage<.45:
            return chars
        page.pictures.append(Picture(bounds,encode(im),'diagonal-watermark'))
    finally:
        for obj in hidden:
            raw.FPDFPageObj_SetIsActive(obj,True)
    remove={id(c) for c in diagonal}
    page.regions.append(dict(type='diagonal-watermark',bbox=list(bounds),glyphs=len(remove)))
    page.warnings.append('斜向水印按图片保留，正文可编辑。')
    return [c for c in chars if id(c) not in remove]
