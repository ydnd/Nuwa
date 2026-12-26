"""Edit-time layout changes scoped to one source section at a time."""
from copy import deepcopy
from docx.oxml.ns import qn
from lxml import etree as ET
from .audit import groups,attr,plain
from .reflow import recover_space

def clone(doc):
    # deepcopy(Document) can detach the cached python-docx Body proxy from
    # its serialized XML. A package round trip keeps both views consistent.
    from io import BytesIO
    from docx import Document
    buf=BytesIO()
    doc.save(buf)
    buf.seek(0)
    return Document(buf)

def spacing(nodes,amount=None,recover=recover_space):
    """Run the existing spacing policy on an isolated XML copy of this section."""
    root=ET.Element(qn('w:document'),nsmap={'w':qn('w:document')[1:].split('}')[0]})
    body=ET.SubElement(root,qn('w:body'))
    for el in nodes:body.append(deepcopy(el))
    xml=ET.tostring(root)
    full,available=recover(xml,1,0)
    if not available:return 0.
    if amount is None:result,saved=full,available
    else:result,saved=recover(xml,1,max(0.,1-(amount+3)/available))
    adjusted=ET.fromstring(result).find(qn('w:body'))
    dest=[t for n in nodes for t in n.iter(qn('w:spacing'))]
    for dst,src in zip(dest,adjusted.iter(qn('w:spacing')),strict=True):
        for name in (qn('w:before'),qn('w:line')):
            if src.get(name) is not None and src.get(name)!=dst.get(name):dst.set(name,src.get(name))
    return round(saved,2)


def multi_table(nodes):
    """Try reclaiming leading whitespace and nonbinding row minima. Always print to verify."""
    tables=[n for n in nodes if n.tag==qn('w:tbl')]
    if len(tables)<2:return 0.
    skip=[qn('w:'+k) for k in ('drawing','pict','object','framePr','fldChar','textDirection','pageBreakBefore')]
    if any(next(n.iter(qn('m:oMath'),*skip),None) is not None for n in nodes):return 0.
    saved=0
    for p in nodes:
        if p.tag!=qn('w:p'):break
        fmt=p.find('w:pPr/w:spacing',p.nsmap)
        if fmt is None:continue
        if plain(p).strip():key='before'
        elif fmt.get(qn('w:lineRule'))=='exact':key='line'
        else:continue
        old=attr(fmt,key)
        if 920<old<3000:
            take=min(840,old-840)
            fmt.set(qn('w:'+key),str(old-take))
            saved+=take
        if plain(p).strip():break
    for table in tables:
        for row in table.findall(qn('w:tr'))[1:]:
            if any(next(row.iter(qn('w:'+k)),None) is not None for k in ('tbl','vMerge','tblHeader','gridSpan')):continue
            height=row.find('w:trPr/w:trHeight',row.nsmap)
            if height is None or height.get(qn('w:hRule'))!='atLeast':continue
            old=attr(height,'val')
            if not 270<=old<=960:continue
            pitch=max([attr(x,'line') for x in row.iter(qn('w:spacing'))] or [0])
            font=max([attr(x,'val') for x in row.iter(qn('w:sz'))] or [22])
            new=max(270,pitch+12,round(font*12.6),round(.85*old))
            if new<old:
                height.set(qn('w:val'),str(new))
                saved+=old-new
    return round(saved/20,2)


def leading_table_gap(nodes,growth):
    """Recover an oversized blank lead before an edited table with a short tail."""
    tables=[n for n in nodes if n.tag==qn('w:tbl')]
    if len(tables)!=1 or growth<4:return 0.
    index=nodes.index(tables[0])
    head=nodes[:index]
    tail=nodes[index+1:]
    if not head or any(n.tag!=qn('w:p') or plain(n).strip() for n in head):return 0.
    if not 1<=sum(bool(plain(n).strip()) for n in tail)<=5:return 0.
    if any(n.tag!=qn('w:p') or len(plain(n).strip())>100 for n in tail):return 0.
    if any(br.get(qn('w:type'),'textWrapping')!='textWrapping' for n in nodes for br in n.iter(qn('w:br'))):return 0.
    unsafe=[qn('w:'+k) for k in ('drawing','pict','object','framePr','pageBreakBefore',
            'fldChar','instrText','fldSimple','tblpPr','footnoteReference','textDirection','numPr')]
    if any(next(n.iter(qn('m:oMath'),*unsafe),None) is not None for n in nodes):return 0.
    gap=head[-1].find('w:pPr/w:spacing',head[-1].nsmap)
    if gap is None or gap.get(qn('w:lineRule'))!='exact':return 0.
    old=attr(gap,'line')
    # Leave at least half an inch above the table, even on borderless sections.
    take=min(old-720,960,round((growth+1)*20))
    if take<60:return 0.
    gap.set(qn('w:line'),str(old-take))
    return take/20


def isolated(doc,original,accepted):
    """Restore every section which did not benefit, including its section properties."""
    sections=list(groups(doc))
    for no,(before,after) in enumerate(zip(groups(original),sections,strict=True),1):
        if no in accepted:continue
        for old,new in zip(before,after,strict=True):
            if ET.tostring(old)!=ET.tostring(new):new.getparent().replace(new,deepcopy(old))
