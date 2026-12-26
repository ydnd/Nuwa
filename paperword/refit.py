"""Opt-in post-edit spacing recovery for a single 女娲 table section."""
from __future__ import annotations
import argparse
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from shutil import copyfileobj
from lxml import etree as ET
import pypdfium2 as pdf
from docx.oxml.ns import qn
from .word import WordSession

def compact(text):
    return ''.join(text.split())

def squeeze(xml, section, ratio):
    """Change only explicit paragraph gaps after a table, never font or row heights."""
    root=ET.fromstring(xml,parser=ET.XMLParser(resolve_entities=False,no_network=True))
    current,seen,amount=1,False,0
    for node in root.find(qn('w:body')):
        if node.tag==qn('w:tbl'):
            seen=True
        if node.tag!=qn('w:p'):
            continue
        prop=node.find(qn('w:pPr'))
        if prop is None:
            continue
        spacing=prop.find(qn('w:spacing'))
        if current==section and seen and spacing is not None and node.find('.//'+qn('w:t')) is not None:
            before=int(spacing.get(qn('w:before'),'0'))
            if before>60:
                gap=60+round((before-60)*ratio)
                spacing.set(qn('w:before'),str(gap))
                amount+=before-gap
        if prop.find(qn('w:sectPr')) is not None:
            current+=1
            seen=False
    return ET.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True),amount/20

def proof(session,path,section,printed):
    doc=session.app.Documents.Open(FileName=str(path.resolve()),ReadOnly=True,Visible=False,
          ConfirmConversions=False,AddToRecentFiles=False,NoEncodingDialog=True)
    try:
        doc.Repaginate()
        doc.ExportAsFixedFormat(str(printed.resolve()),17,OpenAfterExport=False)
        n=doc.ComputeStatistics(2)
        starts=[]
        for i in range(1,doc.Sections.Count+1):
            r=doc.Sections(i).Range
            r.Collapse(1)
            starts.append(int(r.Information(3))-1)
        if not 1<=section<=len(starts):
            raise ValueError("节号超出范围")
        sizes=[b-a for a,b in zip(starts,starts[1:]+[n])]
        footer_range=doc.Sections(section).Footers(1).Range
        footer=compact(footer_range.Text)
        dynamic=(footer.isdecimal() and footer_range.Fields.Count==1
                 and compact(footer_range.Fields(1).Code.Text).upper()=='PAGE')
    finally:
        doc.Close(0)
    with pdf.PdfDocument(printed) as pages:
        if n!=len(pages):
            raise ValueError(f'Word 回印与分页不一致 {len(pages)} / {n}')
        texts=[]
        for i,page in enumerate(pages):
            tp=page.get_textpage()
            text=compact(tp.get_text_bounded())
            if footer and starts[section-1]<=i<starts[section-1]+sizes[section-1]:
                if dynamic:
                    # Page numbers can be repeated elsewhere in the body.
                    # Only discount an incrementing number in the footer band.
                    band=compact(tp.get_text_bounded(top=page.get_height()*.105))
                    marker=str(int(footer)+i-starts[section-1])
                    if not (band.startswith(marker) or band.endswith(marker)):
                        raise ValueError('无法核实页脚的自动页码')
                    if text.startswith(marker):
                        text=text[len(marker):]
                    elif text.endswith(marker):
                        text=text[:-len(marker)]
                    else:
                        raise ValueError('动态页码位置不明确')
                else:
                    if text.count(footer)!=1:
                        raise ValueError('页脚不固定，跳过自动压缩')
                    text=text.replace(footer,'',1)
            texts.append(text)
            tp.close()
            page.close()
    return sizes,[''.join(texts[j:j+k]) for j,k in zip(starts,sizes)]

def refit(path,target,section,prepare=False):
    path,target=Path(path),Path(target)
    if any(p.suffix.lower()!='.docx' for p in [path,target]) or target.exists():
        raise ValueError('请指定 DOCX 输入和一个尚不存在的 DOCX 输出路径')
    with ZipFile(path) as src, TemporaryDirectory() as tmp:
        if any('vbaproject' in item.lower() or item.startswith('_xmlsignatures/') for item in src.namelist()):
            raise ValueError('不处理含宏或数字签名的文档')
        original=src.read('word/document.xml')
        if not squeeze(original,section,0)[1]:
            raise ValueError('本节表格后没有可收紧的段前间距')
        with WordSession(1) as session:
            sizes,body=proof(session,path,section,Path(tmp)/'base.pdf')
            if prepare and sizes[section-1]!=1:
                raise ValueError('预留填写空间要求当前节只有一页')
            if not prepare and sizes[section-1]!=2:
                raise ValueError('仅适用于由一页溢出至两页的表单节')
            goal=sizes.copy()
            goal[section-1]=1
            # The same verification also works before editing. Leave space
            # for one new form row instead of compressing after every paste.
            ratios=(.25,.5,.75) if prepare else (.75,.5,.25,0)
            for step,ratio in enumerate(ratios):
                candidate=Path(tmp)/f'try{step}.docx'
                xml,amount=squeeze(original,section,ratio)
                with ZipFile(candidate,'w') as out:
                    for item in src.infolist():
                        data=src.read(item)
                        out.writestr(copy(item),xml if item.filename=='word/document.xml' else data)
                result=proof(session,candidate,section,candidate.with_suffix('.pdf'))
                if result==(goal,body):
                    with candidate.open('rb') as inp,target.open('xb') as dest:
                        copyfileobj(inp,dest)
                    return amount
    raise ValueError('未找到保持回印正文和其他节页数的单页方案，已保留原稿')

if __name__=='__main__':
    p=argparse.ArgumentParser(description='仅用于可信的本地 女娲 文档。尝试收紧表格后的段前距，保留原稿。')
    p.add_argument('input',type=Path)
    p.add_argument('--section',required=True,type=int,help='需回收一页的节号，从 1 开始')
    p.add_argument('--prepare',action='store_true',help='填写前为单页表单留出空间，不改字号或行高')
    p.add_argument('-o','--output',type=Path,required=True)
    args=p.parse_args()
    try:
        saved=refit(args.input,args.output,args.section,prepare=args.prepare)
    except Exception as ex:
        p.exit(1,str(ex)+'\n')
    action='已预留填写空间' if args.prepare else '已回收一页'
    print(f'{action}，合计收紧 {saved:.1f} 磅，已生成 {args.output}。请复核浮动图片位置。')
