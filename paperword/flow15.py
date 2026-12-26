"""Use explicit paragraph gaps after an edit. Keep pictures, font sizes and tables fixed."""
from math import ceil
from docx.oxml.ns import qn
from .audit import plain,attr
from .repair import _special

def reserves(left,right,width):
    if len(left)!=len(right) or any(x.tag!=y.tag for x,y in zip(left,right)):
        return 0.
    debt=0
    saved=0
    # Anchors use page coordinates. Don't pull text across a fixed image.
    barrier=0
    for elem in right:
        for anch in elem.iter(qn('wp:anchor')):
            prop=anch.find(qn('wp:docPr'))
            if prop is not None and prop.get('descr')=='斜向水印':continue
            pos=anch.find(qn('wp:positionV'))
            size=anch.find(qn('wp:extent'))
            if pos is None or pos.get('relativeFrom')!='page' or size is None:return 0.
            barrier=max(barrier,(int(pos.findtext(qn('wp:posOffset'),'0'))+int(size.get('cy','0')))/12700)
    y=0.
    for old,p in zip(left,right):
        if p.tag!=qn('w:p'):break
        s=p.find('w:pPr/w:spacing',p.nsmap)
        if s is None:continue
        if p.find('w:pPr/w:framePr',p.nsmap) is not None:break
        before=attr(s,'before')
        line=attr(s,'line')/20 if s.get(qn('w:lineRule'))=='exact' else 13
        text=plain(p).strip()
        if debt>0 and y>=barrier and text and before>80 and not _special(p):
            take=min(debt,before-80,int(before*.68))
            s.set(qn('w:before'),str(before-take))
            saved+=take
            debt-=take
        y+=before/20+max(1,len(text.splitlines()))*line
        if _special(p) or y<barrier or not text:continue
        prev=plain(old).strip()
        if text==prev or not prev:continue
        indent=p.find('w:pPr/w:ind',p.nsmap)
        avail=width-(attr(indent,'left')+attr(indent,'right'))/20
        if avail<48:continue
        size=max([attr(e,'val')*.5 for e in p.iter(qn('w:sz'))] or [10])
        def rows(v):
            return sum(max(1,ceil(size*sum(1 if ord(c)>255 else .51 for c in t)/avail)) for t in v.splitlines())
        debt+=round(20*max(0,rows(text)-rows(prev))*line)
    return saved/20
