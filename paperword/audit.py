"""Local checks. A printed PDF is optional. No office automation or network calls."""
from __future__ import annotations
import argparse, json, re, unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from docx import Document
from docx.oxml.ns import qn
import pypdfium2 as pdf
import numpy as np


def norm(s):
    return unicodedata.normalize('NFKC',s)


def tokens(s):
    return Counter(c for c in norm(s) if c.isalnum())


def numbers(s):
    s=re.sub(r'(?<=\d)\s+(?=%)','',norm(s))
    # Preserve punctuation in amounts. Comparing these as characters alone misses 8.50 -> 850.
    return Counter(re.findall(r'(?<![0-9.])[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d+(?:%)?|[−-]\d+(?![.\d])',norm(s)))


def difference(expected,actual):
    missing=tokens(expected)-tokens(actual)
    amounts=numbers(expected)-numbers(actual)
    if amounts and any(k.startswith('-') for k in amounts):
        # PDF text extraction can insert spaces into a tightly fitted serial number.
        # Join only a complete alphanumeric code known to exist in the reference.
        # Never merge two arbitrary numbers or infer a missing dash or decimal.
        identifiers=set(re.findall(r'(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]{1,28}(?:-[A-Za-z0-9]{1,20}){1,6}(?![A-Za-z0-9]|\.\d)',norm(expected)))
        if identifiers:
            fixed=norm(actual)
            for code in sorted(identifiers,key=lambda k:(-len(k),k)):
                if not numbers(code).keys() & amounts.keys():
                    continue
                pattern=r'(?<![A-Za-z0-9])'+r'\s*'.join(map(re.escape,code))+r'(?![A-Za-z0-9]|\.\d)'
                fixed=re.sub(pattern,code,fixed)
            amounts=numbers(expected)-numbers(fixed)
    if missing or amounts:
        return dict(missing_count=sum(missing.values()),missing=dict(missing.most_common(30)),
                    check_values=dict(amounts.most_common(20)))


def groups(document):
    """Body XML grouped on actual section breaks, including the final body sectPr."""
    group=[]
    for el in document._element.body:
        if el.tag==qn('w:sectPr'):
            break
        group.append(el)
        if el.tag==qn('w:p') and el.find('w:pPr/w:sectPr',el.nsmap) is not None:
            yield group
            group=[]
    yield group


def plain(node):
    # Word stores legacy text boxes twice in mc:Choice and mc:Fallback.
    mc='{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback'
    out=[]
    def visit(n):
        if n.tag==mc:
            return
        if n.tag in (qn('w:t'),qn('m:t')):
            out.append(n.text or '')
        elif n.tag in (qn('w:br'),qn('w:p'),qn('w:tab')):
            out.append('\n')
        for child in n:
            visit(child)
    if next(node.iter(mc),None) is not None:
        visit(node)
        return ''.join(out)
    text_tags=(qn('w:t'),qn('m:t'))
    return ''.join((t.text or '') if t.tag in text_tags else '\n'
                   for t in node.iter(qn('w:t'),qn('m:t'),qn('w:br'),qn('w:p'),qn('w:tab')))


def attr(node,name,default=0):
    if node is None:
        return default
    try:
        return int(node.get(qn('w:'+name),default))
    except ValueError:
        return default


def row_warnings(nodes):
    idx=0
    for el in nodes:
        for table in el.iter(qn('w:tbl')):
            idx+=1
            for i,row in enumerate(table.findall(qn('w:tr')),1):
                h=row.find('w:trPr/w:trHeight',row.nsmap)
                if h is None or h.get(qn('w:hRule'))!='exact':
                    continue
                for j,cell in enumerate(row.findall(qn('w:tc')),1):
                    width=attr(cell.find('w:tcPr/w:tcW',cell.nsmap),'w')
                    if width<=0 or cell.find('w:tcPr/w:vMerge',cell.nsmap) is not None:
                        continue
                    lines=0
                    for p in cell.findall(qn('w:p')):
                        text=plain(p)
                        if not text:
                            continue
                        size=max([attr(a,'val') for a in p.iter(qn('w:sz'))] or [21])*10
                        advance=sum(1 if unicodedata.east_asian_width(c) in 'WF' else .5 for c in text)
                        lines+=max(1,int(np.ceil(advance*size/width)),1+len(list(p.iter(qn('w:br')))))*size
                    if lines>attr(h,'val')*1.15:
                        yield dict(reason='fixed-row-risk',table=idx,row=i,column=j,
                                   text=plain(cell)[:50],height_pt=attr(h,'val')/20)


def repeated_layer(pg):
    """Only discount a repeat at exactly the same painted location, not a repeated word."""
    t=pg.get_textpage()
    found=defaultdict(list)
    duplicates=Counter()
    try:
        for i in range(t.count_chars()):
            c=chr(pdf.raw.FPDFText_GetUnicode(t,i))
            if not any(ch.isalnum() for ch in norm(c)):
                continue
            box=t.get_charbox(i)
            if box[2]-box[0]<.1 or box[3]-box[1]<.1:
                continue
            if any(all(abs(a-b)<=.45 for a,b in zip(q,box)) for q in found[c]):
                duplicates.update(tokens(c))
            else:
                found[c].append(box)
    finally:
        t.close()
    return duplicates


def recognized_body(page):
    """Post-recognition text expected in the DOCX, independent of raw image quality."""
    def cells(grid):
        for cell in grid.cells.values():
            yield cell.text
            if cell.nested:yield from cells(cell.nested)
    from .writer import parts
    for line in page.lines:
        if not line.equation:
            # Tab-separated columns can share a baseline. A page number in
            # one column and a year in the next are separate numeric values.
            for group in parts(line):yield ''.join(t.text for t in group)
    for grid in page.tables:yield from cells(grid)


def scan_difference(page,actual):
    # Compare only the text promised by layout. The OCR may itself have missed words.
    parts=list(recognized_body(page))
    missing=tokens(''.join(parts))-tokens(actual)
    # A permutation of digits can evade a character multiset check.
    ids=Counter(re.findall(r'(?<![\d.,])\d{4,}(?![\d.,])',norm('\n'.join(parts))))
    written=norm(actual)
    values=Counter({s:n-written.count(s) for s,n in ids.items() if written.count(s)<n})
    values.update(numbers('\n'.join(parts))-numbers(written))
    if missing or values:
        return dict(reason='recognized-content-review',pages=[page.number],missing_count=missing.total(),
                    missing=dict(missing.most_common(30)),check_values=dict(values.most_common(20)))


def structure(doc,source=None,sections=None,recognized=None):
    """PaperWord knows how each section maps to the original pages, including joined tables."""
    groups_list=list(groups(doc))
    result={'sections':len(groups_list),'checked_pages':0,'issues':[],'no_text_layer':[]}
    for i,nodes in enumerate(groups_list,1):
        result['issues'].extend(dict(section=i,**r) for r in row_warnings(nodes))
    if source is None:
        return result
    with pdf.PdfDocument(source) as src:
        if sections is None:
            sections=[[i+1] for i in range(len(src))]
        if len(sections)!=len(groups_list):
            # External DOCX files often consist of one continuous section.
            groups_list=[[e for g in groups_list for e in g]]
            sections=[[n for g in sections for n in g]]
            result['whole_document']=True
        footers=[]
        last=''
        for sect in doc.sections:
            for ref in sect._sectPr.findall(qn('w:footerReference')):
                if ref.get(qn('w:type'))=='default':
                    last=plain(doc.part.related_parts[ref.get(qn('r:id'))].element)
            footers.append(last)
        for i,(nodes,ids) in enumerate(zip(groups_list,sections)):
            original=[]
            for n in ids:
                pg=src[n-1]
                t=pg.get_textpage()
                text=t.get_text_bounded()
                t.close()
                pg.close()
                if not any(c.isalnum() for c in text):
                    result['no_text_layer'].append(n)
                else:
                    result['checked_pages']+=1
                    original.append(text)
            body='\n'.join(plain(e) for e in nodes)
            footer='\n'.join(footers) if result.get('whole_document') else footers[i]
            raw='\n'.join(original)
            actual=body+'\n'+footer
            if (not original and recognized and len(ids)==1 and ids[0] in recognized
                    and not result.get('whole_document')):
                page=recognized[ids[0]]
                if page.mode=='scan' and (page.lines or page.tables):
                    result.setdefault('recognized_pages',[]).append(page.number)
                    discrepancy=scan_difference(page,body)
                    if discrepancy:result['issues'].append(discrepancy)
            delta=difference(raw,actual) if original else None
            if delta and delta['missing_count'] and not result.get('whole_document'):
                repeats=Counter()
                for n in ids:
                    pg=src[n-1]
                    try:
                        repeats.update(repeated_layer(pg))
                    finally:
                        pg.close()
                missing=tokens(raw)-tokens(actual)
                ignored=missing & repeats
                if ignored:
                    result.setdefault('overprinted',[]).append(dict(pages=ids,count=ignored.total()))
                    missing-=ignored
                    delta.update(missing_count=missing.total(),missing=dict(missing.most_common(30)))
                    if not missing and not delta['check_values']:
                        delta=None
            if delta:
                result['issues'].append(dict(reason='source-content-review',pages=ids,**delta))
    return result


def check_ink(page,tp,scale=1.8):
    """Find runs of invisible glyphs and successive baselines occupying the same line."""
    bitmap=page.render(scale=scale,grayscale=True)
    try:
        gray=bitmap.to_numpy().squeeze()
        height=page.get_height()
        bad=[]
        prior=[]
        runs=[]
        for i in range(tp.count_chars()):
            c=chr(pdf.raw.FPDFText_GetUnicode(tp,i))
            if not c.isalnum():
                continue
            l,b,r,t=tp.get_charbox(i)
            y=height-t
            w,h=r-l,t-b
            if w<1 or h<3:
                continue
            glyph=(i,c,l,y,r,y+h)
            crop=gray[max(0,round(y*scale)):max(0,round((y+h)*scale)),
                      max(0,round(l*scale)):max(0,round(r*scale))]
            if not crop.size or int(crop.max())-int(crop.min())<22:
                bad.append(('blank-glyphs',glyph))
            elif any((min(r,q[4])-max(l,q[2]))>.65*w and (min(y+h,q[5])-max(y,q[3]))>.6*h
                     and (abs(q[3]-y)>.08*h or q[1]!=c) for q in prior[-22:]):
                bad.append(('overlapping-glyphs',glyph))
            prior.append(glyph)
        for reason,(i,c,l,y,r,b) in bad:
            if runs and runs[-1]['reason']==reason and i-runs[-1]['last']<=3:
                d=runs[-1]
                a=d['bbox']
                d.update(last=i,text=d['text']+c,bbox=[min(a[0],l),min(a[1],y),max(a[2],r),max(a[3],b)])
            else:
                runs.append(dict(reason=reason,text=c,bbox=[l,y,r,b],last=i))
        for d in runs:
            if len(d['text'])>=3 or (d['reason']=='blank-glyphs' and d['text'].isdecimal()):
                del d['last']
                d['bbox']=[round(x,1) for x in d['bbox']]
                yield d
    finally:
        bitmap.close()


def printed_check(printed,doc=None,*,only=None,reuse=None):
    items=[]
    output=[]
    with pdf.PdfDocument(printed) as source:
        n=len(source)
        for i,page in enumerate(source,1):
            if only and i not in only:
                page.close()
                continue
            tp=page.get_textpage()
            text=tp.get_text_bounded()
            output.append(text)
            if i>1 and re.fullmatch(r'(?:第)?\d{1,5}(?:页)?(?:共\d+页)?',''.join(text.split())):
                items.append(dict(page=i,reason='isolated-folio'))
            if reuse is not None and i in reuse:
                # These PDF pages were imported verbatim from a verified earlier proof.
                items.extend(item for item in reuse[i] if item.get('reason')!='isolated-folio')
            elif page.get_rotation()==0:
                items.extend(dict(page=i,**it) for it in check_ink(page,tp))
            else:
                items.append(dict(page=i,reason='rotation-unchecked'))
            tp.close()
            page.close()
    if doc is not None and not only:
        delta=difference('\n'.join(plain(n) for n in doc._element.body),'\n'.join(output))
        if delta:
            items.append(dict(reason='print-content-review',**delta))
    return dict(pages=n,issues=items)


def inspect(doc,source,pages,printed=None):
    sections=[]
    for p in pages:
        if not p.absorbed:
            sections.append([])
        sections[-1].append(p.number)
    result=structure(doc,source,sections,recognized={p.number:p for p in pages})
    # A continued table shares one cached footer field. Its other page numbers
    # are calculated by Word and are not repeated in the stored document XML.
    for issue in result['issues'][:]:
        ids=issue.get('pages',[])
        if len(ids)<2 or issue.get('check_values') or not issue.get('missing_count'):
            continue
        group=[p for p in pages if p.number in ids]
        if not group[0].before_join:
            continue
        folios=[q.footer.text for q in group[0].before_join if q.footer]
        if (len(folios)==len(ids) and all(s.isdecimal() for s in folios)
                and all(int(b)==int(a)+1 for a,b in zip(folios,folios[1:]))
                and tokens(''.join(folios[1:]))==Counter(issue['missing'])):
            result.setdefault('dynamic_folios',[]).append(dict(pages=ids,expected=folios))
            result['issues'].remove(issue)
    if printed:
        result['printed']=printed_check(printed,doc)
    return result


def main():
    p=argparse.ArgumentParser(description='只读检查 DOCX。可对照原 PDF 和另行导出的打印 PDF。')
    p.add_argument('docx',type=Path)
    p.add_argument('--source',type=Path)
    p.add_argument('--printed',type=Path)
    p.add_argument('--report',type=Path)
    args=p.parse_args()
    doc=Document(args.docx)
    data=structure(doc,args.source)
    if args.printed:
        data['printed']=printed_check(args.printed,doc)
    text=json.dumps(data,ensure_ascii=False,indent=2)
    if args.report:
        from .engine import _write
        if args.report.suffix.lower()!='.json':
            p.error('报告需使用独立 JSON 路径')
        _write(args.report,lambda f:f.write_text(text,encoding='utf8'),False)
    else:
        print(text)


if __name__=='__main__':
    main()
