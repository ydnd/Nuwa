"""Fit native Word text to measured glyph origins on a disposable proof."""
from collections import defaultdict
from copy import deepcopy
from ctypes import c_double
from io import BytesIO
from itertools import groupby
from statistics import median

from docx import Document
from docx.oxml.ns import qn
import pypdfium2 as pdf

from .audit import groups,numbers,printed_check
from .calibrate import Glyphs,compact,better,evaluate,style_guards
from .edit import editable,put
from .writer import tag


def origins(glyphs,key):
    """Reject ambiguities, rotated pages, ligatures, wrapped lines and reverse order."""
    if not glyphs.can_match or len(key)<3:
        return
    start=glyphs.text.find(key)
    if start<0 or glyphs.text.find(key,start+1)>=0:
        return
    x,y=c_double(),c_double()
    result=[]
    for i in glyphs.idx[start:start+len(key)]:
        if not pdf.raw.FPDFText_GetCharOrigin(glyphs.textpage,i,x,y):
            return
        if result and (x.value<=result[-1][0] or abs(y.value-result[0][1])>2):
            return
        result.append((x.value,y.value))
    return result


def fit(text,src,out,step=.6):
    chars=[(i,compact(c)) for i,c in enumerate(text) if c.isalnum()]
    key=''.join(k for _,k in chars)
    if len(chars)!=len(key) or not 3<=len(key)<=170 or not any('\u3400'<=c<='\u9fff' for c in key):
        return
    a,b=origins(src,key),origins(out,key)
    if not a or not b:
        return
    dx=[x[0]-y[0] for x,y in zip(a,b)]
    offset=median((out.h-y[1])-(src.h-x[1]) for x,y in zip(a,b))
    if abs(dx[0])>12 or abs(offset)>10:
        return
    # Quantize cumulative displacement, not individual advances. Word rounds
    # short CJK tracking increments on the printer's grid. Leave numbers intact.
    track=[0]*len(text)
    moved=0
    for (i,_),(j,_),delta in zip(chars,chars[1:],dx[1:]):
        if j-i>3 or ord(text[i])<256 and ord(text[j])<256:
            continue
        k=j-1 if j-i>1 else i
        adj=max(-2,min(2,round((delta-moved*step)/step)))
        track[k]=adj*round(step*20)
        moved+=adj
    return offset,track


def format_runs(nodes,shift,track):
    """Split only at style changes. No extra spaces, text boxes or paragraph breaks."""
    count=0
    for node in nodes:
        text=node.text or ''
        portion,track=track[:len(text)],track[len(text):]
        if not text or not (shift or any(portion)):
            continue
        run=node.getparent()
        for width,indices in groupby(zip(portion,text),key=lambda pair:pair[0]):
            clone=deepcopy(run)
            put(clone.find(qn('w:t')),''.join(ch for _,ch in indices))
            props=clone.get_or_add_rPr()
            if width:
                props.insert_element_before(tag('spacing',val=width),'w:w','w:sz','w:shd')
            if shift:
                props.insert_element_before(tag('position',val=shift),'w:sz','w:shd')
            run.addprevious(clone)
        run.getparent().remove(run)
        count+=1
    return count


def tune(lines,src,out):
    by_para=defaultdict(list)
    for it,p,nodes in lines:
        if not nodes or not it['text'] or any(
                len(r.findall(qn('w:t')))!=1 or any(c.tag not in (qn('w:t'),qn('w:rPr')) for c in r)
                or any(r.find('w:rPr/w:'+name,r.nsmap) is not None for name in ('u','position','spacing'))
                for r in (node.getparent() for node in nodes)):
            continue
        result=fit(it['text'],src,out)
        if result and '/T' in it['key'] and sum(result[1])>0:
            # A longer line can push one character over a grid boundary, adding
            # a whole line of height. Preserve the tested cell width.
            result=result[0],[0]*len(it['text'])
        by_para[p].append((nodes,result))
    count=0
    for p,items in by_para.items():
        offsets=[result[0] for _,result in items if result]
        if not offsets:
            continue
        spacing=p.find('w:pPr/w:spacing',p.nsmap)
        if spacing is None or spacing.get(qn('w:lineRule'))!='exact':
            continue
        lead=int(spacing.get(qn('w:line'),'0'))/20
        common=median(offsets) if len(offsets)>1 and max(offsets)-min(offsets)<1.4 else 0
        for nodes,result in items:
            if not result and not common:
                continue
            shift,track=result or (common,[0]*sum(len(t.text or '') for t in nodes))
            size=max([int(r.get(qn('w:val')))/2 for r in
                      (n.getparent().find('w:rPr/w:sz',n.nsmap) for n in nodes) if r is not None] or [lead])
            limit=min(5,max(.5,lead-1.18*size))
            half=round(max(-min(1.,limit),min(limit,shift))*2)
            if format_runs(nodes,half,track):
                count+=1
    return count


def candidate(source,active,doc,render):
    stream=BytesIO()
    doc.save(stream)
    alt=Document(stream)
    sections=defaultdict(list)
    for it,p,nodes in editable(alt):
        sections[it['section']].append((it,p,nodes))
    changed={}
    with pdf.PdfDocument(source) as a, pdf.PdfDocument(render.path) as b:
        for i,(page,(start,end)) in enumerate(zip(active,render.spans),1):
            if (end-start!=1 or page.mode not in ('text','mixed') or page.rotation
                    or page.before_join or any(t.continued for t in page.tables)):
                continue
            left,right=a[page.number-1],b[start]
            src,out=Glyphs(left),Glyphs(right)
            try:
                count=tune(sections[i],src,out)
                if count:
                    changed[page.number]=count
            finally:
                src.close()
                out.close()
                left.close()
                right.close()
    return alt,changed


def revert(doc,alt,active,rejected):
    # The trial is a byte-for-byte clone before run edits. Relationship IDs and
    # media references remain valid between the two copies.
    for pg,before,after in zip(active,groups(doc),list(groups(alt))):
        if pg.number in rejected:
            for a,b in zip(before,after,strict=True):
                b.getparent().replace(b,deepcopy(a))


def rejected_pages(active,old,new,accepted):
    """Keep decimal points, signs and percentages verifiable in the printed copy."""
    mapping={end:p.number for p,(_,end) in zip(active,new.spans) if p.number in accepted}
    rejected=set()
    if not mapping:
        return rejected
    for issue in printed_check(new.path,only=set(mapping))['issues']:
        rejected.add(mapping[issue['page']])
    with pdf.PdfDocument(old.path) as a, pdf.PdfDocument(new.path) as b:
        for p,(first,_),(second,_) in zip(active,old.spans,new.spans):
            if p.number not in accepted:
                continue
            left,right=a[first],b[second]
            src,out=left.get_textpage(),right.get_textpage()
            try:
                if numbers(src.get_text_bounded())!=numbers(out.get_text_bounded()):
                    rejected.add(p.number)
            finally:
                src.close()
                out.close()
                left.close()
                right.close()
    return rejected


def refine(source,active,doc,render,scores,session,folder,reference,lanes,decisions):
    """Accept sections only after proofreading the assembled, printable document."""
    alt,counts=candidate(source,active,doc,render)
    original=doc,render,scores,[]
    if not counts:
        return original
    def measure(label):
        check=session.render(alt,folder,label,len(active))
        lanes.append(check.lanes)
        results,_=evaluate(source,active,check,reference=reference)
        return check,results
    trial,metrics=measure('glyphs')
    eligible={n for n in counts if better(scores[n],metrics[n])}
    eligible-=rejected_pages(active,render,trial,eligible)
    for n,count in counts.items():
        decisions.setdefault(n,{})['glyphs']=dict(**metrics[n].summary(),lines=count,eligible=n in eligible)
    if not eligible:
        return original
    if eligible!=counts.keys():
        revert(doc,alt,active,counts.keys()-eligible)
        trial,metrics=measure('glyphs-verified')
        if rejected_pages(active,render,trial,eligible):
            return original
    if style_guards(active,doc,alt,trial,scores,metrics,eligible,ink_checked=True):
        return original
    return alt,trial,metrics,sorted(eligible)
