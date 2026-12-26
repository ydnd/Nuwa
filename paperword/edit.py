"""Local, exact-run editing and space recovery in copies of PaperWord DOCX files."""
from pathlib import Path
from difflib import SequenceMatcher
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from .audit import plain,groups,attr,printed_check
from .engine import _write
from .reflow import recover_space,read_xml,save_copy,edited_growth
from .repair import constraints,_special


def blocks(doc):
    """Stable IDs address a physical table cell or a paragraph, never repeated text."""
    for s,nodes in enumerate(groups(doc),1):
        t=para=0
        for n in nodes:
            if n.tag==qn('w:tbl'):
                t+=1
                for r,tr in enumerate(n.findall(qn('w:tr')),1):
                    j=1
                    for tc in tr.findall(qn('w:tc')):
                        merge=tc.find('w:tcPr/w:vMerge',tc.nsmap)
                        run=merge is None or merge.get(qn('w:val'))=='restart'
                        if run and tc.find(qn('w:tbl')) is None:
                            for k,p in enumerate(tc.findall(qn('w:p')),1):
                                if not _special(p):
                                    yield s,f'{s}/T{t}/{r}/{j}/{k}',f'表 {t}　{r} 行 {j} 列',p
                        j+=max(1,attr(tc.find('w:tcPr/w:gridSpan',tc.nsmap),'val'))
            elif n.tag==qn('w:p') and not _special(n) and plain(n).strip():
                para+=1
                # Index by physical paragraph to keep IDs stable after deletion.
                yield s,f'{s}/P{nodes.index(n)}',f'正文 {para}',n


def parts(p):
    lines=[[]]
    for el in p.iter(qn('w:t'),qn('w:br'),qn('w:tab')):
        if el.tag==qn('w:t'):
            lines[-1].append(el)
        else:
            lines.append([])
    return lines


def text_part(nodes):
    return ''.join(n.text or '' for n in nodes)


def editable(doc):
    for s,key,label,p in blocks(doc):
        lines=parts(p)
        for i,items in enumerate(lines):
            if len(lines)>1 and not items:
                continue
            text=text_part(items)
            if text and not text.strip():
                continue
            yield dict(section=s,key=key+'/'+str(i),label=label+('  第%d段'%(i+1) if len(lines)>1 else ''),text=text),p,items


def put(el,s):
    el.text=s
    if s!=s.strip():
        el.set(qn('xml:space'),'preserve')


def rewrite(p,items,value):
    if not items:
        r=OxmlElement('w:r')
        el=OxmlElement('w:t')
        r.append(el)
        p.append(r)
        put(el,value)
        return
    old=text_part(items)
    owners=[i for i,n in enumerate(items) for _ in (n.text or '')]
    result=['']*len(items)
    # Unchanged spans stay in their existing runs. Insertions inherit the following style.
    matcher=SequenceMatcher(None,old,value,autojunk=len(old)>2000)
    for op,a,b,x,y in matcher.get_opcodes():
        if op=='equal':
            for j in range(a,b):
                result[owners[j]]+=old[j]
        elif op in ('replace','insert'):
            idx=owners[min(a,len(owners)-1)] if owners else 0
            result[idx]+=value[x:y]
    for el,s in zip(items,result):
        put(el,s)
    if text_part(items)!=value:
        raise ValueError('修订后文字复核失败')


def apply_edits(doc,changes):
    edits={row['key']:row for row in changes}
    if not edits or len(edits)!=len(changes):
        raise ValueError('未提交修订或修订项重复')
    affected=set()
    for info,p,items in list(editable(doc)):
        change=edits.pop(info['key'],None)
        if change is None:
            continue
        if info['text']!=change['before']:
            raise ValueError('原值已经变化，请重新加载成稿')
        value=change['after']
        if not isinstance(value,str) or len(value)>18000 or any(ord(c)<32 for c in value):
            raise ValueError('每次仅修改一段文字，不能插入换行或制表符')
        rewrite(p,items,value)
        affected.add(info['section'])
    if edits:
        raise ValueError('成稿缺少待修订的单元格或段落')
    return sorted(affected)


def signature(doc):
    return [(x.tag,plain(x) if x.tag==qn('w:p') else x.get(qn('w:val')))
            for x in doc._element.body.iter(*[qn('w:'+n) for n in
                ['p','tbl','tc','tr','vMerge','gridSpan','drawing','sectPr']])]


def length_by_section(doc):
    return [sum(len(plain(n)) for n in g) for g in groups(doc)]


def layout(old,doc,sections):
    """Release clipping constraints and reclaim actual spacing, without scaling fonts."""
    prev,next_=list(groups(old)),list(groups(doc))
    if len(prev)!=len(next_):
        raise ValueError('编辑改变了分节，无法逐页对齐')
    changes=constraints(doc,True,sections=sections)
    original=signature(doc)
    recovered={}
    body={}
    from .flow15 import reserves
    for no in sections:
        left,right=prev[no-1],next_[no-1]
        sec=doc.sections[no-1]
        if sec.page_width:
            delta=reserves(left,right,sec.page_width.pt-sum(v.pt if v else 0 for v in (sec.left_margin,sec.right_margin)))
            if delta:body[no]=round(delta,2)
        amount=edited_growth(left,right) if any(x.tag==qn('w:tbl') for x in right) else 0
        if amount>1:
            from .fit18 import spacing
            saved=spacing(right,amount,recover_space)
            if saved:recovered[no]=saved
    if signature(doc)!=original:
        raise ValueError('自动排版改变了内容或表格结构')
    return dict(released=changes,space_pt=recovered,body_space_pt=body)


def checked_save(original,target,doc):
    original,target=Path(original),Path(target)
    if target.exists() or target.is_symlink() or target.suffix.lower()!='.docx':
        raise ValueError('请另存为新的 DOCX 文件')
    sig=signature(doc)
    def produce(file):
        save_copy(original,file,doc._element.xml.encode('utf8'))
        if signature(Document(file))!=sig:
            raise ValueError('写入后核对失败')
    _write(target,produce,False)


def revise(original,target,changes):
    read_xml(original)
    old,doc=Document(original),Document(original)
    affected=apply_edits(doc,changes)
    result=layout(old,doc,affected)
    checked_save(original,target,doc)
    return dict(result,sections=affected,count=len(changes))


def relax_rows(doc,ids):
    """Offer a print trial for simple body rows only. Never bound their maximum height."""
    freed={}
    for no,nodes in enumerate(groups(doc),1):
        if no not in ids:
            continue
        tables=[n for n in nodes if n.tag==qn('w:tbl')]
        if len(tables)!=1:
            continue
        for r in tables[0].findall(qn('w:tr'))[1:]:
            h=r.find('w:trPr/w:trHeight',r.nsmap)
            if h is None or h.get(qn('w:hRule'))!='atLeast' or r.find('w:trPr/w:tblHeader',r.nsmap) is not None:
                continue
            if any(True for _ in r.iter(*[qn('w:'+x) for x in
                        ('drawing','pict','tbl','vMerge','gridSpan','textDirection','br','object')])):
                continue
            if any(len(c.findall(qn('w:p')))!=1 for c in r.findall(qn('w:tc'))):
                continue
            old=attr(h,'val')
            minimum=max(380,round(old*.66),max([attr(e,'val')*15 for e in r.iter(qn('w:sz'))] or [330]))
            if old>minimum and old<=920:
                h.set(qn('w:val'),str(minimum))
                freed[no]=round(freed.get(no,0)+(old-minimum)/20,2)
    return freed


def fit_after_edit(base,edited,target,office,folder,stem='fit'):
    """Verify edited sections and reprint a mixed selection before accepting it."""
    from .reflow import changed
    from .repair import _risks
    base,edited,target=map(Path,(base,edited,target))
    read_xml(base)
    read_xml(edited)
    prev,doc=Document(base),Document(edited)
    groups_a,groups_b=list(groups(prev)),list(groups(doc))
    if len(groups_a)!=len(groups_b):
        raise ValueError('编辑改变了分节，无法对齐原稿')
    ids=[i for i,(a,b) in enumerate(zip(groups_a,groups_b),1) if changed(a,b)
         or ''.join(plain(n) for n in a)!=''.join(plain(n) for n in b)]
    if not ids:
        raise ValueError('没有检测到正文或表格文字变化')
    snapshot=signature(doc)
    n=len(groups_b)
    before=office.render(doc,folder,stem+'-edited',n)
    counts=[b-a for a,b in before.spans]
    baseline=printed_check(before.path,doc)
    result=layout(prev,doc,ids)
    current=before
    chosen=Document(edited)
    trials=0
    choices={}
    if (result['space_pt'] or result['body_space_pt'] or result['released'] or any(counts[s-1]>1 for s in ids)):
        for k in range(2):
            if k==1:
                # A second try uses the rest of the available gap, while keeping the minimum.
                from .fit18 import spacing,multi_table,leading_table_gap
                more={}
                leads={}
                remaining=[i for i in ids if current.spans[i-1][1]-current.spans[i-1][0]>1]
                # Work on a distinct copy, preserving the last accepted layout.
                from .fit18 import clone
                doc=clone(doc)
                for i,nodes in enumerate(groups(doc),1):
                    if i in remaining and any(x.tag==qn('w:tbl') for x in nodes):
                        more[i]=spacing(nodes)+multi_table(nodes)
                        saved=leading_table_gap(nodes,edited_growth(groups_a[i-1],groups_b[i-1]))
                        if saved:
                            more[i]+=saved
                            leads[i]=saved
                freed=sum(more.values())
                rows=relax_rows(doc,remaining)
                from .fit16 import tighten
                reclaimed=tighten(doc,remaining)
                if not freed and not rows and not reclaimed:
                    break
            elif not result['space_pt'] and not result['body_space_pt'] and not result['released']:
                continue
            if signature(doc)!=snapshot:
                raise ValueError('重排后表格内容变化，未保存')
            draft=office.render(doc,folder,stem+'-fit'+str(k),n)
            trials+=1
            sizes=[b-a for a,b in draft.spans]
            if k and len(sizes)==n:
                from .fit18 import isolated
                best=[b-a for a,b in current.spans]
                wins={i for i in remaining if sizes[i-1]<best[i-1]}
                if not wins:continue
                if len(wins)<len(remaining) or any(b!=a and j not in wins for j,(a,b) in enumerate(zip(best,sizes),1)):
                    isolated(doc,chosen,wins)
                    if signature(doc)!=snapshot:raise ValueError('选取分节后内容发生变化')
                    draft=office.render(doc,folder,stem+'-combined',n)
                    trials+=1
                    sizes=[b-a for a,b in draft.spans]
                    if len(sizes)!=n or any(a!=b for j,(a,b) in enumerate(zip(best,sizes),1) if j not in wins):continue
            if len(sizes)!=n or any(v>current.spans[j][1]-current.spans[j][0] or (j+1 not in ids and v!=counts[j]) for j,v in enumerate(sizes)):
                continue
            check=printed_check(draft.path,doc)
            if _risks(check)-_risks(baseline):
                continue
            if sum(sizes)<sum(b-a for a,b in current.spans) or (current is before and not k and (result['released'] or result['body_space_pt'])):
                for no,(start,end) in enumerate(current.spans,1):
                    if sizes[no-1]<end-start:choices[no]='compact' if k else 'spacing'
                current,chosen=draft,doc
                if k:
                    result['additional_space_pt']={i:v for i,v in more.items() if i in wins}
                    result['leading_space_pt']={i:v for i,v in leads.items() if i in wins}
                    result['row_allowance_pt']=rows
                    result['line_allowance_pt']=reclaimed
            if not any(sizes[i-1]>1 for i in ids):
                break
    checked_save(edited,target,chosen)
    return current,dict(result,sections=ids,before=counts,after=[b-a for a,b in current.spans],
                   trials=trials,section_choices=choices,selected=current is not before,issues=printed_check(current.path,chosen)['issues'])
