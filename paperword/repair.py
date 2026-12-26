"""Restore known omissions in generated files, and release clipping Word constraints.
A separately edited file is never given text without an explicit reference.
"""
from __future__ import annotations
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json

from docx import Document
from docx.oxml.ns import qn
from .audit import attr, groups, plain, printed_check, row_warnings
from .engine import Options, _write, read_pages
from .reflow import read_xml, save_copy, recover_space, same_other_sections


def _size(p):
    return max([attr(n,'val') for n in p.iter(qn('w:sz'))] or [21])*10


def _special(p):
    skip=('fldSimple','instrText','fldChar','drawing','pict','hyperlink','sdt','del',
          'ins','vanish','object','footnoteReference','endnoteReference')
    return next(p.iter(qn('m:oMath'),*(qn('w:'+t) for t in skip)),None) is not None


def constraints(doc,apply=False,sections=None):
    """Locate exact heights likely to crop ink. Leave merges, empty rows and font sizes alone."""
    changes=[]
    for si,nodes in enumerate(groups(doc),1):
        if sections is not None and si not in sections:continue
        bad={(r['table'],r['row'],r['column']) for r in row_warnings(nodes)}
        tables=[t for node in nodes for t in node.iter(qn('w:tbl'))]
        for ti,table in enumerate(tables,1):
            for ri,row in enumerate(table.findall(qn('w:tr')),1):
                height=row.find('w:trPr/w:trHeight',row.nsmap)
                release=False
                for ci,cell in enumerate(row.findall(qn('w:tc')),1):
                    if (cell.find('w:tcPr/w:vMerge',cell.nsmap) is not None or
                            cell.find('w:tcPr/w:textDirection',cell.nsmap) is not None or
                            cell.find(qn('w:tbl')) is not None):
                        continue
                    loc=dict(section=si,table=ti,row=ri,column=ci)
                    for pi,p in enumerate(cell.findall(qn('w:p')),1):
                        if not plain(p).strip() or _special(p):
                            continue
                        release |= (ti,ri,ci) in bad
                        gap=p.find('w:pPr/w:spacing',p.nsmap)
                        if gap is None or gap.get(qn('w:lineRule'))!='exact':
                            continue
                        old=attr(gap,'line')
                        size=_size(p)
                        if 0<old<.67*size:
                            value=round(size*1.12)
                            changes.append(dict(**loc,paragraph=pi,reason='compressed-line',
                                                before_pt=old/20,after_min_pt=value/20))
                            release=True
                            if apply:
                                gap.set(qn('w:lineRule'),'atLeast')
                                gap.set(qn('w:line'),str(value))
                if release and height is not None and height.get(qn('w:hRule'))=='exact':
                    changes.append(dict(section=si,table=ti,row=ri,reason='fixed-row',
                                        before_pt=attr(height,'val')/20))
                    if apply:
                        height.set(qn('w:hRule'),'atLeast')
    return changes


def _shape(nodes,cell_lines=False):
    """Match the sequence of paragraphs, cells and spans, regardless of style and run splitting."""
    tags={qn('w:'+s) for s in ('tbl','tr','tc','p','vMerge','gridSpan','gridCol')}
    return [(x.tag,x.get(qn('w:val'))) for e in nodes for x in e.iter() if x.tag in tags
            and not (cell_lines and x.tag==qn('w:p') and x.getparent().tag==qn('w:tc'))]


def _paragraphs(nodes,cell_lines=False):
    if cell_lines:
        return [p for e in nodes for p in e.iter(qn('w:p'),qn('w:tc'))
                if p.tag==qn('w:tc') or p.getparent().tag!=qn('w:tc')]
    return [p for e in nodes for p in e.iter(qn('w:p'))]


def _stops(node):
    """Normalize soft breaks and cell paragraphs at the same text offset only."""
    offset=0
    seen=False
    for t in node.iter(qn('w:t'),qn('w:br'),qn('w:tab'),qn('w:p')):
        if t.tag==qn('w:t'):
            offset+=len(t.text or '')
        elif t.tag==qn('w:p'):
            if seen:
                yield qn('w:br'),offset
            seen=True
        else:
            yield t.tag,offset


def _gap(original,actual):
    if not original or len(actual)>=len(original):
        return
    i=0
    while i<len(actual) and original[i]==actual[i]:
        i+=1
    length=len(original)-len(actual)
    if original[i+length:]!=actual[i:] or not original[i:i+length].strip():
        return
    return i,original[i:i+length]


def _simple_text(p):
    return ''.join(t.text or '' for t in p.iter(qn('w:t')))


def restore(doc,reference):
    """Apply only isolated deletions with a matching structure and surrounding evidence.

    The reference must be independently supplied by the caller. Any replacement,
    addition or unrelated edit blocks all recovery in that section.
    """
    target=list(groups(doc))
    original=list(groups(reference))
    result=dict(restored=[],skipped=[])
    if len(target)!=len(original):
        result['skipped'].append(dict(reason='section-count'))
        return result
    for si,(to,ref) in enumerate(zip(target,original),1):
        cells=_shape(to)!=_shape(ref)
        if cells and (_shape(to,True)!=_shape(ref,True) or any(
                next(t.iterancestors(qn('w:tc')),None) is not None
                for e in to+ref for t in e.iter(qn('w:tbl')))):
            result['skipped'].append(dict(section=si,reason='table-or-paragraph-structure'))
            continue
        current,expected=_paragraphs(to,cells),_paragraphs(ref,cells)
        if len(current)!=len(expected):
            result['skipped'].append(dict(section=si,reason='cell-count'))
            continue
        pairs=list(zip(current,expected))
        pending=[]
        stable=0
        mismatch=None
        for pi,(p,r) in enumerate(pairs,1):
            old,now=_simple_text(r),_simple_text(p)
            if old==now:
                if cells and list(_stops(r))!=list(_stops(p)):
                    mismatch='line-break-mismatch'
                    break
                stable+=len(old.strip())
                continue
            gap=_gap(old,now)
            if not gap or _special(r) or _special(p):
                mismatch='edit-or-special-content'
                break
            i,missing=gap
            # Word can split a paragraph at different run boundaries after a save.
            # Do not move the restored string across a manual tab or break.
            want=list(_stops(r))
            if any(i<pos<i+len(missing) for tag,pos in want):
                mismatch='crosses-break'
                break
            if [(tag,pos-len(missing) if pos>i else pos) for tag,pos in want]!=list(_stops(p)):
                mismatch='break-structure'
                break
            runs=list(p.iter(qn('w:t')))
            offset=0
            chosen=None
            # Use the original run when a whole run's text was removed.
            ref_runs=list(r.iter(qn('w:t')))
            if len(runs)==len(ref_runs):
                different=[(a,b) for a,b in zip(runs,ref_runs) if a.text!=b.text]
                if len(different)==1:
                    chosen,origin=different[0]
                    proposed=origin.text or ''
            if (not runs and len(ref_runs)==1 and p.tag==qn('w:p') and not want
                    and p.getparent().tag==qn('w:tc') and len(old)<=40):
                # A cleared table field may have no remaining run to hold text.
                # Do not copy styles, objects or references from a different package.
                chosen,proposed=p,old
            if chosen is None:
                if any(pos==i for tag,pos in _stops(p)):
                    mismatch='ambiguous-boundary'
                    break
                for run in runs:
                    text=run.text or ''
                    if offset<=i<=offset+len(text):
                        chosen=run
                        proposed=text[:i-offset]+missing+text[i-offset:]
                        break
                    offset+=len(text)
            if chosen is None or len(missing)>160 or not now.strip() and len(old)>80:
                mismatch='ambiguous-deletion'
                break
            pending.append((pi,chosen,proposed,missing))
            stable+=len(now.strip())
        if pending and not mismatch and (stable<24 or sum(len(m) for _,_,_,m in pending)>max(16,stable*.12)):
            mismatch='insufficient-context'
        if mismatch:
            result['skipped'].append(dict(section=si,reason=mismatch))
            continue
        for pi,run,value,missing in pending:
            if run.tag==qn('w:p'):
                run=run.add_r().add_t(value)
            run.text=value
            if value!=value.strip():
                run.set(qn('xml:space'),'preserve')
            result['restored'].append(dict(section=si,paragraph=pi,text=missing))
    return result


def _reference(path):
    if path.suffix.lower()=='.docx':
        read_xml(path)
        return Document(path)
    if path.suffix.lower()=='.pdf':
        from .writer import build
        # Never recognize obscured text to refill existing Word fields.
        pages=read_pages(path,Options(ocr='off'))
        if any(p.mode in ('scan','image-only','drawing') or any('隐形文字层' in w for w in p.warnings)
               for p in pages):
            raise ValueError('图片页缺乏可靠的原生文字，请提供已核对的 DOCX 参照稿')
        return build(pages)
    raise ValueError('修复依据应为原 PDF 或可信 DOCX')


def _proof(session,path,dest):
    doc=session.app.Documents.Open(FileName=str(path.resolve()),ReadOnly=True,Visible=False,
            ConfirmConversions=False,AddToRecentFiles=False,NoEncodingDialog=True)
    try:
        doc.Repaginate()
        doc.ExportAsFixedFormat(str(dest.resolve()),17,OpenAfterExport=False)
    finally:
        doc.Close(0)
    return printed_check(dest,Document(path))


def _risks(r):
    result=Counter()
    for item in r['issues']:
        if item['reason']=='print-content-review':
            result.update({('missing',k):v for k,v in item.get('missing',{}).items()})
            result.update({('amount',k):v for k,v in item.get('check_values',{}).items()})
            result[('total','')]+=item.get('missing_count',0)
        elif item['reason'] in ('blank-glyphs','overlapping-glyphs','isolated-folio'):
            result[item['reason'],item.get('text','')]+=1
    return +result


def _refit(session,source,candidate,after,repairs):
    """Try to recover a sheet lost when the corrected row expands, never shrink type."""
    from .refit import proof
    tmp=candidate.parent
    for section in sorted({c['section'] for c in repairs}):
        xml=read_xml(candidate)
        if not recover_space(xml,section,0)[1]:
            continue
        try:
            old=proof(session,source,section,tmp/f'original-{section}.pdf')
            expanded=proof(session,candidate,section,tmp/f'expanded-{section}.pdf')
        except ValueError:
            continue
        if old[0][section-1]!=1 or expanded[0][section-1]!=2:
            continue
        for step,ratio in enumerate((.75,.50,.25,0)):
            trial=tmp/f'fit-{section}-{step}.docx'
            fitted,saved=recover_space(xml,section,ratio)
            save_copy(candidate,trial,fitted)
            printed=trial.with_suffix('.pdf')
            try:
                result=proof(session,trial,section,printed)
            except ValueError:
                continue
            if not same_other_sections(expanded,result,section):
                continue
            checked=printed_check(printed,Document(trial))
            if not _risks(checked)-_risks(after):
                return trial,checked,dict(section=section,saved_pt=saved)
    return candidate,after,None


def repair(path,target,*,restore_from=None,verify=False,report=None):
    """Only process trusted local forms. Never replace originals or existing outputs."""
    path,target=Path(path),Path(target)
    if any(p.suffix.lower()!='.docx' for p in [path,target]) or target.is_symlink() or target.exists():
        raise ValueError('指定 DOCX 输入和新的 DOCX 副本路径')
    if report and (Path(report).exists() or Path(report).is_symlink() or Path(report).suffix.lower()!='.json'):
        raise ValueError('请指定全新的 JSON 报告路径')
    read_xml(path)
    d=Document(path)
    data=restore(d,_reference(Path(restore_from))) if restore_from else dict(restored=[],skipped=[])
    body=plain(d._element.body)
    data['repairs']=constraints(d,True)
    data['printed']=False
    changed=bool(data['restored'] or data['repairs'])
    with TemporaryDirectory(prefix='pw-repair-') as tmp:
        candidate=Path(tmp)/'after.docx'
        if changed:
            save_copy(path,candidate,d._element.xml.encode('utf-8'))
            if plain(Document(candidate)._element.body)!=body:
                raise ValueError('修复后正文发生意外变化')
            if verify:
                from .word import WordSession
                with WordSession(1) as session:
                    before=_proof(session,path,Path(tmp)/'before.pdf')
                    after=_proof(session,candidate,Path(tmp)/'after.pdf')
                    if after['pages']>before['pages'] and data['repairs']:
                        data['expanded_pages']=after['pages']
                        candidate,after,data['refit']=_refit(session,path,candidate,after,data['repairs'])
                data.update(printed=True,before=before,after=after)
                if _risks(after)-_risks(before) or (data['repairs'] and _risks(after) and _risks(after)==_risks(before)):
                    data['rejected']='新增打印风险或打印问题未改善，保留输入内容'
                    changed=False
        data['changed']=changed
        from shutil import copyfile
        _write(target,lambda f:copyfile(candidate if changed else path,f),False)
    if report:
        _write(Path(report),lambda f:f.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf8'),False)
    return data


def main():
    p=argparse.ArgumentParser(description='为可信 DOCX 另存修复副本。默认只修正可能截字的表格行高或行距。')
    p.add_argument('input',type=Path)
    p.add_argument('-o','--output',required=True,type=Path)
    p.add_argument('--verify',action='store_true',help='使用本机 Word 比较修复前后的实际打印情况')
    p.add_argument('--restore-from',type=Path,help='只用于确认发生漏文的文件，从同版原生 PDF 或可信 DOCX 补回删除片段。请勿对主动删改的表单使用。')
    p.add_argument('--report',type=Path)
    a=p.parse_args()
    try:
        r=repair(a.input,a.output,verify=a.verify,restore_from=a.restore_from,report=a.report)
    except Exception as ex:
        p.exit(1,str(ex)+'\n')
    if r['changed']:
        print(f"已修复 {len(r['repairs'])} 处表格限制，补回 {len(r['restored'])} 处文字。请核对分页与字段。")
    else:
        print(r.get('rejected','未找到可安全修复的内容，副本与原文件一致'))
    if r['printed']:
        print('打印页数',r['before']['pages'],'→',r['after']['pages'])
    if r['skipped']:
        print('无法可靠对齐的节数',len(r['skipped']))


if __name__=='__main__':
    main()
