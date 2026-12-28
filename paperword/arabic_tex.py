"""Decode a supported subset of ArabTeX xnsh14 skeletons and detached dots.

A partial or ambiguous match leaves the original visual representation intact.
Only the explicit editing goal requests transcription.
"""
from collections import Counter,defaultdict
from statistics import median
import re
from .model import Box,Line,Token

_MARK={9,10,13,16,17,46}
_BODY={64:'ا',65:'ا',66:'لا',67:'لا',80:'ر',81:'ر',88:'د',89:'د',103:'ح',
       104:'ح',105:'ح',106:'ح',107:'ح',108:'ح',109:'ح',128:'س',129:'س',130:'س',131:'س',
       144:'ص',145:'ص',146:'ص',147:'ص',149:'ص',168:'ع',169:'ع',170:'ع',171:'ع',
       200:'ل',201:'ل',202:'ل',203:'ل',204:'ل',207:'ل',208:'م',209:'م',210:'م',
       211:'م',213:'م',214:'م',232:'ه',233:'ه',234:'ه',240:'و',241:'و',
       248:'ى',249:'ى',250:'ى'}
_DOTTED={('د',9):'ذ',('ر',9):'ز',('ح',46):'ج',('ح',9):'خ',('س',17):'ش',
         ('ص',9):'ض',('ع',9):'غ',('ه',16):'ة',('ى',10):'ي',('و',13):'ؤ'}
_TEETH={26,28,72,73,74,75,223,230}
_DOTS={9:'ن',10:'ي',16:'ت',17:'ث',46:'ب',13:'ئ'}

def glyph(code,mark=None,below=False):
    if code in _TEETH:
        return _DOTS[mark] if mark else 'ٮ'
    if code in (134,174,175):
        return {16:'ق',9:'ف'}[mark]
    base=_BODY[code]
    if mark==13 and base in ('ا','لا'):
        return base[:-1]+('إ' if below else 'أ')
    return _DOTTED[base,mark] if mark else base

def transcribe(pg):
    chars=[]
    for ch in pg.chars:
        if ch['fontname'].split('+')[-1]!='xnsh14':continue
        m=re.fullmatch(r'\(cid:(\d+)\)',ch['text'])
        if not m or not ch.get('upright') or not ch.get('matrix'):return []
        chars.append((int(m[1]),ch['x0'],ch['x1'],float(pg.height)-ch['matrix'][5],ch['size']))
    if not 8<=len(chars)<=1500:return []
    size=median(c[4] for c in chars)
    if not 8<=size<=35 or any(abs(c[4]-size)>.1*size for c in chars):return []
    primary=[c for c in chars if c[0] not in _MARK]
    if not primary:return []
    # Most letters sit directly on the baseline. Ligature pieces may be raised.
    bases=[]
    for y,count in Counter(round(c[3],1) for c in primary).most_common():
        if count>=3 and all(abs(y-b)>.45*size for b in bases):
            bases.append(y)
    if not bases:return []
    lines=defaultdict(list)
    for c in primary:
        y=min(bases,key=lambda b:abs(b-c[3]))
        if abs(y-c[3])>.23*size:return []
        lines[y].append(c)
    marks={}
    for code,x,r,y,_ in chars:
        if code not in _MARK:continue
        center=(x+r)/2
        candidates=[]
        for base,items in lines.items():
            delta=(y-base)/size
            if code in (9,16,17) and not -.52<delta<-.12:continue
            if code in (10,46) and not .08<delta<.52:continue
            if code==13 and not -.70<delta<.38:continue
            for c in items:
                if c in marks or c[0]==39 or not c[1]-.025*size<=center<=c[2]+.025*size:continue
                try:glyph(c[0],code,delta>0)
                except KeyError:continue
                if code==13 and delta>0 and c[0] not in (64,65,66,67):continue
                candidates.append((abs(center-(c[1]+c[2])/2),c,delta>0))
        if not candidates:return []
        candidates.sort()
        if len(candidates)>1 and candidates[1][0]-candidates[0][0]<.03*size:return []
        _,base,below=candidates[0]
        marks[base]=(code,below)
    result=[]
    for y,items in sorted(lines.items()):
        items.sort(key=lambda c:-(c[1]+c[2]))
        out=[]
        prev=None
        for c in items:
            if c[0]==39:
                prev=c  # connector occupies advance but carries no letter
                continue
            if prev and prev[1]-c[2]>.18*size:out.append(' ')
            if prev and prev[1]-c[2]>1.1*size:return []
            try:letter=glyph(c[0],*marks.get(c,(None,False)))
            except KeyError:return []
            if c[0] in (249,250) and out and out[-1]=='ٮ' and prev[0] in (75,230):
                out.pop()
            out.append(letter)
            prev=c
        if not out:return []
        box=Box(min(c[1] for c in items),y-.80*size,max(c[2] for c in items),y+.20*size)
        result.append(Line(box,[Token(box,''.join(out),size*.78,'Times New Roman')],rtl=True))
    return result

def write(p,line):
    from docx.shared import Pt
    from .writer import tag
    from docx.oxml.ns import qn
    pr=p._p.get_or_add_pPr()
    pr.append(tag('bidi',val=1))
    pr.append(tag('jc',val='left'))
    run=p.add_run(line.text)
    run.font.name='Times New Roman'
    run.font.size=Pt(line.size)
    r=run._r.get_or_add_rPr()
    r.rFonts.set(qn('w:cs'),'Times New Roman')
    r.append(tag('szCs',val=round(line.size*2)))
    r.append(tag('rtl',val=1))
    r.append(tag('lang',bidi='ar-SA'))
