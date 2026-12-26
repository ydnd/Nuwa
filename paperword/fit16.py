"""Last, print-verified attempt for an edited section still spanning multiple sheets."""
from docx.oxml.ns import qn
from .audit import plain,attr,groups
from .repair import _special

def tighten(doc,ids):
    """Do not touch an unchanged section, floating frames, inline artwork or equation lines."""
    saved={}
    for i,nodes in enumerate(groups(doc),1):
        if i not in ids:continue
        # Changes must never pull later text behind a page-positioned figure.
        start=0
        for j,n in enumerate(nodes):
            for a in n.iter(qn('wp:anchor')):
                prop=a.find(qn('wp:docPr'))
                if prop is None or prop.get('descr')!='斜向水印':
                    start=j+1
        points=0
        for n in nodes[start:]:
            if n.tag!=qn('w:p') or _special(n) or not plain(n).strip():continue
            prop=n.find(qn('w:pPr'))
            if prop is None or any(prop.find(qn('w:'+s)) is not None for s in ('framePr','sectPr','numPr','pageBreakBefore')):continue
            if any(b.get(qn('w:type'),'textWrapping')!='textWrapping' for b in n.iter(qn('w:br'))):continue
            fmt=prop.find(qn('w:spacing'))
            if fmt is None or fmt.get(qn('w:lineRule'))!='exact':continue
            sizes=[attr(sz,'val') for sz in n.iter(qn('w:sz'))]
            if not sizes or max(sizes)>32:continue
            old=attr(fmt,'line')
            # Keep at least 114% of the largest visible font and 94% of current leading.
            new=max(200,round(max(sizes)*11.4),round(old*.94))
            if old>new and old<=480:
                fmt.set(qn('w:line'),str(new))
                points+=(old-new)*(1+len(list(n.iter(qn('w:br')))))
            if start==0 and n is nodes[0]:continue
            before=attr(fmt,'before')
            if 80<before<=680:
                take=min(round(before*.38),before-60)
                fmt.set(qn('w:before'),str(before-take))
                points+=take
        if points:saved[i]=round(points/20,2)
    return saved
