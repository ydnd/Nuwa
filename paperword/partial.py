"""Incremental proofs for one edited section of a generated document."""
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
import pypdfium2 as pdf
from lxml import etree as ET
from docx import Document
from docx.oxml.ns import qn
from . import edit
from .audit import groups,printed_check
from .word import Printout

def eligible(doc):
    body=doc._element.body
    forbidden=('fldChar','fldSimple','instrText','headerReference','numPr','footnoteReference',
               'endnoteReference','bookmarkStart','framePr','altChunk','hyperlink','ins','del',
               'object','pgBorders','pgNum','titlePg','lineNumbering')
    if any(True for _ in body.iter(*(qn('w:'+k) for k in forbidden))):return False
    if doc.settings.element.find(qn('w:mirrorMargins')) is not None:return False
    footers=list(body.iter(qn('w:footerReference')))
    for section in doc.sections:
        pr=section._sectPr
        kind=pr.find(qn('w:type'))
        if kind is not None and kind.get(qn('w:val'))!='nextPage':return False
        if footers:
            refs=pr.findall(qn('w:footerReference'))
            if len(refs)!=1 or refs[0].get(qn('w:type'))!='default':return False
            part=doc.part.related_parts[refs[0].get(qn('r:id'))]
            if b'fldChar' in part.blob or b'instrText' in part.blob:return False
            for field in part.element.iter(qn('w:fldSimple')):
                numbering=pr.find(qn('w:pgNumType'))
                if (field.get(qn('w:instr'),'').strip().upper()!='PAGE' or numbering is None
                    or not numbering.get(qn('w:start'),'').isdigit()):return False
    return True

def crop(doc,lo,hi,path):
    """Keep the preceding and following section as layout controls."""
    seq=list(groups(doc))
    body=doc._element.body
    final=body.find(qn('w:sectPr'))
    nodes=[n for section in seq[lo:hi] for n in section]
    if hi<len(seq):
        final=nodes[-1].find('w:pPr/w:sectPr',body.nsmap)
    if final is None:raise ValueError('section boundary')
    body.clear()
    body.extend(nodes)
    body.append(final)
    doc.save(path)

def same(a,b):
    """Word occasionally moves individual glyphs a fraction of a point on export."""
    if a.get_size()!=b.get_size():return False
    import numpy as np
    def raster(p):
        canvas=p.render(scale=1.5)
        try:return canvas.to_numpy().copy()
        finally:canvas.close()
    x,y=raster(a),raster(b)
    if x.shape!=y.shape:return False
    changes=np.any(x!=y,axis=-1)
    if not changes.any():return True
    if changes.mean()>.001:return False
    # Require identical character order, no shifted baselines or changed art.
    # Only differences under the few shifted glyphs can be disregarded.
    left,right=a.get_textpage(),b.get_textpage()
    try:
        n=left.count_chars()
        if not n or n!=right.count_chars() or left.get_text_bounded()!=right.get_text_bounded():
            return False
        for i in range(n):
            if pdf.raw.FPDFText_GetUnicode(left,i)!=pdf.raw.FPDFText_GetUnicode(right,i):
                return False
            src,dst=left.get_charbox(i),right.get_charbox(i)
            if src==dst:continue
            if max(abs(u-v) for u,v in zip(src,dst))>.25:return False
            l,bot,r,top=src
            if r<=l or top<=bot:continue
            h=a.get_height()
            changes[max(0,int((h-top)*1.5)-2):max(0,int((h-bot)*1.5)+3),
                    max(0,int(l*1.5)-2):max(0,int(r*1.5)+3)]=False
        return not changes.any()
    finally:
        left.close()
        right.close()

def combine(previous,fresh,lo,index,path):
    """Reject a local render if either untouched neighbour changed."""
    spans=[tuple(s) for s in previous.spans]
    with pdf.PdfDocument(previous.path) as old,pdf.PdfDocument(fresh.path) as new:
        if spans[-1][1]!=len(old) or fresh.spans[-1][1]!=len(new):raise ValueError('truncated proof')
        for j,(x,y) in enumerate(fresh.spans,lo):
            if j==index:continue
            a,b=spans[j]
            if b-a!=y-x or not all(same(old[a+i],new[x+i]) for i in range(b-a)):
                raise ValueError('changed neighbour')
        x,y=fresh.spans[index-lo]
        a,b=spans[index]
        if y-x!=b-a:raise ValueError('changed pagination')
        with pdf.PdfDocument.new() as result:
            if a:result.import_pages(old,pages=list(range(a)))
            result.import_pages(new,pages=list(range(x,y)))
            if b<len(old):result.import_pages(old,pages=list(range(b,len(old))))
            result.save(path)
    return Printout(path,spans,fresh.build)

def refit(base,raw,target,office,folder,stem,previous,ids,prior_issues=None):
    """Attempt a bounded reproof. Always fall back before publishing a doubtful result."""
    def full():
        return edit.fit_after_edit(base,raw,target,office,folder,stem)
    if (getattr(office,'name',None) not in ('LibreOffice','Microsoft Word') or previous is None or len(ids)!=1 or
            len(previous.spans)<8 or not previous.build or previous.build!=office.build):
        return full()
    try:
        original=Document(base)
        updated=Document(raw)
        n=len(original.sections)
        index=ids[0]-1
        if n!=len(updated.sections) or n!=len(previous.spans) or not 0<=index<n or not eligible(original):
            raise ValueError('dependent sections')
        end=0
        for a,b in previous.spans:
            if a!=end or b<=a:raise ValueError('proof spans')
            end=b
        before=list(groups(original))
        after=list(groups(updated))
        if any(len(u)!=len(v) or any(ET.tostring(a)!=ET.tostring(b) for a,b in zip(u,v))
               for j,(u,v) in enumerate(zip(before,after,strict=True)) if j!=index):
            raise ValueError('unexpected change')
        lo=max(0,index-1)
        hi=min(n,index+2)
        with TemporaryDirectory(dir=folder) as t:
            tmp=Path(t)
            crop(original,lo,hi,tmp/'original.docx')
            crop(updated,lo,hi,tmp/'raw.docx')
            proof,stats=edit.fit_after_edit(tmp/'original.docx',tmp/'raw.docx',tmp/'local.docx',office,tmp,'region')
            if stats['sections']!=[index-lo+1]:raise ValueError('wrong local edit')
            result=Document(raw)
            source=list(groups(Document(tmp/'local.docx')))[index-lo]
            dest=list(groups(result))[index]
            snapshot=edit.signature(result)
            for node,replacement in zip(dest,source,strict=True):
                node.getparent().replace(node,deepcopy(replacement))
            if edit.signature(result)!=snapshot:raise ValueError('lost content')
            combined=combine(previous,proof,lo,index,Path(folder)/(stem+'-partial.pdf'))
            counts=[b-a for a,b in combined.spans]
            for key in ('before','after'):
                local=stats[key][index-lo]
                stats[key]=counts.copy()
                stats[key][index]=local
            for key in ('space_pt','body_space_pt','section_choices','line_allowance_pt',
                        'row_allowance_pt','additional_space_pt','leading_space_pt'):
                if key in stats:stats[key]={int(k)+lo:v for k,v in stats[key].items()}
            for change in stats.get('released',()):
                change['section']+=lo
            reuse={}
            if prior_issues is not None:
                a,b=combined.spans[index]
                reuse={i:[] for i in range(1,sum(counts)+1) if not a<i<=b}
                for issue in prior_issues:
                    if issue.get('page') in reuse:
                        reuse[issue['page']].append(issue)
            stats.update(partial=True,sections=ids,rendered_sections=hi-lo,
                         reused_ink_pages=len(reuse),
                         issues=printed_check(combined.path,result,reuse=reuse)['issues'])
    except Exception as exc:
        proof,stats=full()
        stats.update(partial=False,partial_fallback=type(exc).__name__)
        return proof,stats
    edit.checked_save(raw,target,result)
    return combined,stats
