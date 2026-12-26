"""Recover table edits in a copy. Supports standalone estimates and Word-verified refitting."""
import argparse
from copy import copy
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import east_asian_width
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from lxml import etree as ET
from .audit import attr, groups, plain, printed_check, row_warnings
from .engine import _write
from .refit import squeeze, proof
from .word import WordSession


def read_xml(path):
    with ZipFile(path) as src:
        if any('vbaproject' in k.lower() or k.startswith('_xmlsignatures/') for k in src.namelist()):
            raise ValueError('不处理含宏或数字签名的文档')
        return src.read('word/document.xml')


def save_copy(src,target,xml):
    with ZipFile(src) as before, ZipFile(target,'w') as after:
        for e in before.infolist():
            after.writestr(copy(e),xml if e.filename=='word/document.xml' else before.read(e))


def height(nodes):
    """Approximate growth in points. Only a delta between two versions is used."""
    total=0
    for t in nodes:
        if t.tag!=qn('w:tbl'):
            continue
        for row in t.findall(qn('w:tr')):
            h=attr(row.find('w:trPr/w:trHeight',row.nsmap),'val')/20
            for c in row.findall(qn('w:tc')):
                if c.find('w:tcPr/w:vMerge',c.nsmap) is not None:
                    continue
                width=attr(c.find('w:tcPr/w:tcW',c.nsmap),'w')/20
                required=0
                for p in c.findall(qn('w:p')):
                    font=max([attr(s,'val') for s in p.iter(qn('w:sz'))] or [21])/2
                    step=max(font*1.26,attr(p.find('w:pPr/w:spacing',p.nsmap),'line')/20)
                    for line in plain(p).strip().split('\n'):
                        units=sum(1 if east_asian_width(x) in 'WF' else .55 for x in line)
                        required+=max(1,ceil(units*font/max(1,width-4)))*step
                h=max(h,required)
            total+=h
    return total


def changed(before,after):
    def tables(nodes):
        return [[plain(c).strip() for c in t.iter(qn('w:tc'))] for t in nodes if t.tag==qn('w:tbl')]
    return tables(before)!=tables(after)


def edited_growth(before,after):
    """Ignore Word's style normalization in untouched neighbouring tables."""
    def tables(nodes):
        return [el for el in nodes if el.tag==qn('w:tbl')]
    old,new=tables(before),tables(after)
    if len(old)!=len(new):
        return height(new)-height(old)
    return sum(height([b])-height([a]) for a,b in zip(old,new) if changed([a],[b]))


def same_other_sections(base,trial,section):
    i=section-1
    sizes,texts=base
    new_sizes,new_texts=trial
    goal=sizes.copy()
    goal[i]=1
    return goal==new_sizes and texts==new_texts


def recover_space(xml,section,ratio):
    """Prefer gaps below the table. For a terminal table only, try gaps above it."""
    result,amount=squeeze(xml,section,ratio)
    if amount or squeeze(xml,section,0)[1]:
        return result,amount
    root=ET.fromstring(xml,ET.XMLParser(resolve_entities=False,no_network=True))
    group=[]
    current=1
    for el in root.find(qn('w:body')):
        if current==section:
            group.append(el)
        if el.find('w:pPr/w:sectPr',el.nsmap) is not None:
            current+=1
    tables=[i for i,e in enumerate(group) if e.tag==qn('w:tbl')]
    if len(tables)!=1 or any(plain(e).strip() for e in group[tables[0]+1:]):
        return xml,0
    header_line=False
    for el in group:
        for pic in el.iter(qn('w:drawing'),qn('w:pict')):
            anchor=pic.find(qn('wp:anchor'))
            if anchor is None or anchor.get('behindDoc')!='1' or el is not group[0]:
                return xml,0
            size=anchor.find(qn('wp:extent'))
            v=anchor.find(qn('wp:positionV'))
            if (size is None or v is None or v.get('relativeFrom')!='page'
                or int(size.get('cy','0')) not in range(1,25401)
                or int(size.get('cx','0'))<1270000
                or not 0<=int(v.findtext(qn('wp:posOffset'),'-1'))<=1270000):
                return xml,0
            header_line=True
    first=True
    saved=0
    for e in group[:tables[0]]:
        if e.tag!=qn('w:p'):
            continue
        gap=e.find('w:pPr/w:spacing',e.nsmap)
        if gap is None:
            continue
        if plain(e).strip():
            key,minimum='before',480 if first else 80
            if first and header_line:
                first=False
                continue  # Preserve the position of the text above a page-anchored rule.
            first=False
        elif not first and gap.get(qn('w:lineRule'))=='exact':
            key,minimum='line',60
        else:
            continue
        old=attr(gap,key)
        if old>minimum:
            new=minimum+round((old-minimum)*ratio)
            gap.set(qn('w:'+key),str(new))
            saved+=old-new
    return ET.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True),saved/20


def reflow(path,target,*,baseline=None,local=False):
    path,target=Path(path),Path(target)
    if any(p.suffix.lower()!='.docx' for p in [path,target]) or target.exists() or target.is_symlink():
        raise ValueError('需要 DOCX 输入和全新 DOCX 输出路径')
    if local and not baseline:
        raise ValueError('本地估算需要 --baseline 指定编辑前成稿')
    xml=read_xml(path)
    now=list(groups(Document(path)))
    old=None
    if baseline:
        read_xml(baseline)
        old=list(groups(Document(baseline)))
        if len(now)!=len(old):
            raise ValueError('分节数已改变，请手动复核')
    changed_ids=[i for i,nodes in enumerate(now,1) if any(n.tag==qn('w:tbl') for n in nodes)
                 and (old is None or changed(old[i-1],nodes))]
    result=dict(mode='local-estimate' if local else 'word-verified',adjusted={},skipped={})
    eligible=[]
    for i in changed_ids:
        if list(row_warnings(now[i-1])):
            result['skipped'][i]='固定行高可能截字，请先检查表格'
        elif not recover_space(xml,i,0)[1]:
            result['skipped'][i]='没有可安全收紧的段落空白'
        else:
            eligible.append(i)
    if local:
        for i in eligible:
            growth=edited_growth(old[i-1],now[i-1])
            if growth<1:
                result['skipped'][i]='未检测到表格增高'
                continue
            available=recover_space(xml,i,0)[1]
            if growth>available*1.5:
                result['skipped'][i]='预估增高超过空白，保留分页'
                continue
            if growth>available:
                result.setdefault('shortfall_pt',{})[i]=round(growth-available,2)
            xml,amount=recover_space(xml,i,max(0,1-(growth+5)/available))
            result['adjusted'][i]=round(amount,2)
    elif eligible:
        with WordSession(1) as session,TemporaryDirectory() as tmp:
            current=path
            for i in eligible:
                try:
                    before=proof(session,current,i,Path(tmp)/f'start{i}.pdf')
                except ValueError as exc:
                    result['skipped'][i]=str(exc)
                    continue
                if before[0][i-1]!=2:
                    result['skipped'][i]='非单页溢出情形'
                    continue
                for step,r in enumerate((.75,.5,.25,0)):
                    trial,amount=recover_space(xml,i,r)
                    candidate=Path(tmp)/f'candidate{i}-{step}.docx'
                    save_copy(path,candidate,trial)
                    printed=candidate.with_suffix('.pdf')
                    try:
                        check=proof(session,candidate,i,printed)
                    except ValueError:
                        continue
                    if not same_other_sections(before,check,i):
                        continue
                    sheet=sum(check[0][:i])
                    if any(issue.get('page')==sheet and issue['reason'] in ('blank-glyphs','overlapping-glyphs')
                           for issue in printed_check(printed,only={sheet})['issues']):
                        continue
                    xml,current=trial,candidate
                    result['adjusted'][i]=amount
                    break
                else:
                    result['skipped'][i]='未通过分页、文字或墨迹检查'
    if not result['adjusted']:
        result['unchanged']=True
    _write(target,lambda f:save_copy(path,f,xml),False)
    return result


def main():
    p=argparse.ArgumentParser(description='为可信的 女娲 表单自动查找溢出节，另存副本。')
    p.add_argument('input',type=Path)
    p.add_argument('-o','--output',type=Path,required=True)
    p.add_argument('--baseline',type=Path,help='填写前的 DOCX，限制为表格文字已改变的节')
    p.add_argument('--local',action='store_true',help='按表格增高估算，无需 Word，不验证实际分页')
    a=p.parse_args()
    try:
        r=reflow(a.input,a.output,baseline=a.baseline,local=a.local)
    except Exception as exc:
        p.exit(1,str(exc)+'\n')
    print('本地估算，请复核打印结果' if a.local else '已检查 Word 打印分页，仍需核对图片位置')
    print('收紧的节及磅数',r['adjusted'],'跳过的节',r['skipped'])
    if r.get('shortfall_pt'):
        print('收紧空白仍不足以完全抵消增高，请核对这些节的页底余量',r['shortfall_pt'])


if __name__=='__main__':
    main()
