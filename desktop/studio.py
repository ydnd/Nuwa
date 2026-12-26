"""Local review protocol. A session owns its private render cache, never a user's Office instance."""
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import os
from uuid import uuid4


def review_paths():
    """Only the editable Word file belongs in the user's destination.

    WPF owns this directory until its queue and review windows close. A
    standalone protocol caller can provide its own temporary directory.
    """
    from tempfile import gettempdir
    folder=Path(os.environ.get('PAPERWORD_SESSION_DIR') or gettempdir())
    folder.mkdir(parents=True,exist_ok=True)
    name='pw-'+uuid4().hex
    return tuple(folder/(name+ext) for ext in ('.json','.txt','.pdf'))

def digest(path):
    h=sha256()
    with open(path,'rb') as f:
        for part in iter(lambda:f.read(1024*1024),b''):
            h.update(part)
    return h.hexdigest()


def priority(row):
    if row.get('reason')!='number':
        return bool(row.get('reason'))
    # A numeric reminder alone is not evidence of an OCR error.
    return bool(row.get('suggested') or row.get('confidence',1)<.95)


def next_review(pages,index):
    for step in range(1,len(pages)):
        i=(index+step)%len(pages)
        if any(priority(row) for row in pages[i].get('review',[])):
            return i
    return -1


def current_prices(fields):
    """Verify unique editable cells in a single section without changing values."""
    from paperword.money import review_roles as roles,review_values as verify_row
    tables={}
    for item in fields:
        parts=item['key'].split('/')
        if len(parts)!=6 or not parts[1].startswith('T'):continue
        table=tables.setdefault(parts[1],{})
        cells=table.setdefault(int(parts[2]),{})
        col=int(parts[3])
        # Multiline cells cannot be interpreted as a single price.
        cells[col]=item if col not in cells else None
    issues=[]
    for name,table in tables.items():
        columns=None
        for number,cells in sorted(table.items()):
            if number<=3:
                header=roles((j,x['text']) for j,x in cells.items() if x)
                if header:
                    columns=header
                    continue
            if not columns:continue
            items=[cells.get(j) for j,_ in columns]
            if not all(items):continue
            values=[x['text'].strip() for x in items]
            if verify_row(values,columns) is False:
                issues.append(dict(reason='current-price',keys=[x['key'] for x in items],
                    text=f'当前表 {name[1:]} 第 {number} 行数量、单价和合计不符，请核对折扣和舍入。'))
    return issues


def mark(a,flags):
    messages=[]
    urgent=False
    suggestion=''
    value=a['text'].strip()
    for row in flags:
        why=row.get('reason')
        if why=='photo-quality':continue
        if why=='current-price':
            if a['key'] in row['keys']:
                urgent=True
                messages.append(row['text'])
            continue
        if row.get('row') and '/T' in a['key']:
            _,_,r,c,*_=a['key'].split('/')
            if int(r)!=row['row'] or (why not in ('amount-mismatch','price-split') and row.get('column',int(c))!=int(c)):
                continue
        elif row.get('row'):
            continue
        needle=str(row.get('text','')).strip()
        if not value or (needle!=value and value not in row.get('values',[]) and
                        not (len(needle)>=4 and needle in value)):
            continue
        urgent=urgent or priority(row)
        messages.append({'decimal-suspect':'疑似漏小数点','decimal-recovered':'已补小数点，请核实',
                          'link-review':'核对网址','mixed-script':'核对混用字母','toc-index':'核对目录编号','number':'核对数字','low-confidence':'识别不确定','ink-overlap':'印章附近',
                          'amount-edge':'贴近格线的金额，请核实','cross-cell-split':'跨列文字已拆分，请核实',
                          'cross-cell-review':'检查相邻单元格',
                          'overlap-price':'金额与前文重叠，请核对',
                          'cell-disagreement':'两次单元格识别结果不同，请核对',
                          'price-split':'复识拆分，请核实','amount-mismatch':row.get('text','单价和总额不符')}.get(why,'核对原件'))
        if row.get('suggested'):
            suggestion=row['suggested']
    return dict(a,risk='　'.join(dict.fromkeys(messages)),priority=urgent,suggestion=suggestion)


def locate(items,page,originals):
    """Only show unique, unwarped source readings on single-page sections."""
    from collections import Counter,defaultdict
    from paperword.model import Box
    w,h=page.get('width_pt',0),page.get('height_pt',0)
    if not w or not h or page.get('clockwise') or any(
            r.get('deskew') or r.get('type') in ('photo-rectified','photo-book')
            for r in page.get('regions',[])):
        return
    boxes=defaultdict(list)
    for row in page['review']:
        if row.get('reason') not in ('number','low-confidence','cell-disagreement','ink-overlap',
                                    'decimal-suspect','amount-edge','decimal-recovered','toc-index','link-review','mixed-script'):
            continue
        box=row.get('bbox')
        if not box or len(box)!=4:continue
        b=Box(*box)
        if 0<=b.left<b.right<=w and 0<=b.top<b.bottom<=h:
            boxes[row.get('text','').strip()].append(b)
    readings=[originals.get(f['key'],f['text']).strip() for f in items]
    counts=Counter(readings)
    for f,value in zip(items,readings):
        if not value or counts[value]!=1 or not boxes.get(value):continue
        candidates=boxes[value]
        b=min(candidates,key=lambda a:a.w*a.h)
        # The same cell may be reported by both OCR and the cell verifier.
        if any(b.overlap(a)<.6 or a.overlap(b)<.35 for a in candidates):continue
        f['anchor']=[b.left/w,b.top/h,b.right/w,b.bottom/h]


class Studio:
    def __init__(self,src,file,report,stack,render=True):
        from docx import Document
        from paperword.reflow import read_xml
        self.src,self.file,self.report=map(Path,(src,file,report))
        self.data=json.loads(self.report.read_text(encoding='utf8'))
        self.pages=self.data['pages']
        self.originals=self.data.get('original_values',{})
        self.validate()
        read_xml(self.file)
        self.stack=stack
        self.work=Path(stack.enter_context(TemporaryDirectory(prefix='pw-review-',ignore_cleanup_errors=True)))
        from desktop.photos import document
        self.original=stack.enter_context(document(self.src))
        self.mode=self.data.get('mode','local')
        self.renderer=None
        self.proof=None
        self.generation=0
        self.render=render
        self.notice=''
        self.section=[]
        self.base=self.data.get('first_name',self.file.stem)
        if Path(self.base).name!=self.base or not self.base:
            raise ValueError('成稿名称无效')
        for pg in self.pages:
            k=self.section[-1] if self.section else 0
            self.section.append(k+int(not pg.get('continuation')))
        self.load(Document(self.file))
        if render and self.data.get('proof_hash'):
            f=self.report.with_name(self.data['proof_file'])
            if f.is_file() and digest(f)==self.data['proof_hash']:
                from paperword.word import Printout
                self.proof=Printout(f,self.data['calibration']['spans'],self.data['calibration'].get('build',''))
                self.caption=self.data['calibration']['renderer']

    def validate(self):
        if self.file.name!=self.data['output'] or digest(self.file)!=self.data['output_hash']:
            raise ValueError('成稿已在外部修改，请重新转换后再对照。已保留原文件。')
        if digest(self.src)!=self.data['source_hash']:
            raise ValueError('原件已变化，请重新转换')

    def load(self,doc):
        from paperword.edit import editable
        if not self.section or not self.section[0] or self.section[-1]!=len(doc.sections):
            raise ValueError('无法准确定位成稿分节，已停止修订')
        self.fields=[[] for _ in doc.sections]
        for a,_,_ in editable(doc):
            self.fields[a['section']-1].append(a)
        # Source warnings stay immutable. Rebuild current price alerts on save
        # and on reopen using the physical table/row/column keys of this DOCX.
        self.prices=[current_prices(fields) for fields in self.fields]
        self.risks=[dict(review=page['review']+self.prices[s-1])
                    for page,s in zip(self.pages,self.section)]
        self.doc=doc

    def printer(self,initial=False):
        from paperword.word import WordSession
        from paperword.office import LibreOffice
        if not self.render or self.renderer:
            return self.renderer
        apps=[('LibreOffice',LibreOffice)] if self.mode=='independent' else [('Microsoft Word',lambda:WordSession(1))]
        if self.mode=='local':
            apps.append(('LibreOffice',LibreOffice))
        for label,app in apps:
            try:
                printer=self.stack.enter_context(app())
                if initial:
                    self.proof=printer.render(self.doc,self.work,'initial'+str(len(label)),len(self.fields))
                self.caption=label
                self.renderer=printer
                return printer
            except Exception as ex:
                self.notice='未能回印，仅显示文字。'+str(ex)[:75]
        self.render=False

    def image(self,file,number,rotation,prefix):
        import pypdfium2 as pdf
        from paperword.form_appearance import enable_forms
        dest=self.work/(prefix+'.png')
        with pdf.PdfDocument(file) as d:
            enable_forms(d)
            page=d[number]
            scale=min(3,2030/max(page.get_size()))
            page.render(scale=scale,rotation=rotation).to_pil().save(dest)
            page.close()
        return str(dest)

    def page(self,index,sheet=None):
        if not 0<=index<len(self.pages):
            raise ValueError('页码超出转换范围')
        pg=self.pages[index]
        s=self.section[index]
        if not self.proof and self.render:
            if self.printer(initial=True):
                self.notice=''
        order=index-self.section.index(s)
        flags=self.risks[index]['review']
        items=[mark(a,flags) for a in self.fields[s-1]]
        if self.section.count(s)==1 and ('parent' not in self.data or 'original_values' in self.data):
            locate(items,pg,self.originals)
        source=self.image(self.original,pg['page']-1,pg.get('clockwise') or 0,'original')
        a,b=0,1
        frame=0
        outfile=''
        notice=[self.notice] if self.notice else []
        if self.prices[s-1]:
            notice.insert(0,self.prices[s-1][0]['text'])
        if self.proof:
            a,b=self.proof.spans[s-1]
            frame=min(b-a-1,order if sheet is None else max(0,sheet))
            outfile=self.image(self.proof.path,a+frame,0,'print')
            if self.section.count(s)!=b-a:
                notice.append('分页有变化，检查本节的全部成稿页。')
        if self.section.count(s)>1:
            notice.append('跨页表按整节列出，核实所在行后再改。')
        if not self.proof:
            notice.append('文字视图无法验证分页。')
        warnings=[w for w in pg['warnings'] if not w.startswith('请核对 OCR 数字、低置信文字')]
        if warnings:notice.append(warnings[0])
        quality=next((f['text'] for f in flags if f.get('reason')=='photo-quality'),'')
        if pg.get('mode')=='image-only':
            notice.insert(0,'本页仅保留原图，正文不可编辑。')
        if quality:notice.insert(0,quality)
        return dict(source=source,output=outfile,docx=str(self.file),report=str(self.report),
                    label=self.caption if self.proof else '文字视图',index=index,physical=pg['page'],
                    sheet=frame,sheets=b-a,printed=a+frame+1 if self.proof else 0,
                    total=len(self.pages),items=items,alert=' '.join(notice),riskCount=len(flags),
                    priorityCount=sum(map(priority,flags)),nextRisk=next_review(self.risks,index))

    def save(self,changes,index):
        from docx import Document
        from paperword.edit import apply_edits,checked_save,revise,fit_after_edit
        from paperword.engine import _write
        self.validate()
        if not 0<=index<len(self.pages):
            raise ValueError('请选择原件页')
        keys={a['key'] for a in self.fields[self.section[index]-1]}
        if not changes or any(a['key'] not in keys or a['before']==a['after'] for a in changes):
            raise ValueError('请先修改本页文字')
        for i in range(1,10000):
            stem=self.base+' - 修订 '+str(i)
            target=self.file.with_name(stem+'.docx')
            if not target.exists() and not target.is_symlink():
                break
        else:
            raise ValueError('找不到可用的修订文件名')
        meta,_,proofpath=review_paths()
        self.generation+=1
        key='edit'+str(self.generation)
        printer=self.printer()
        newproof=None
        if printer:
            doc=Document(self.file)
            sections=apply_edits(doc,changes)
            raw=self.work/(key+'-raw.docx')
            checked_save(self.file,raw,doc)
            if self.proof and self.caption==getattr(printer,'name',None) and (
                    not self.data.get('proof_hash') or digest(self.proof.path)==self.data['proof_hash']):
                from paperword.partial import refit
                prior=None
                if self.data.get('proof_hash'):
                    audit=self.data.get('audit',{}).get('printed',{})
                    if audit.get('pages')==self.proof.spans[-1][1]:
                        prior=audit.get('issues')
                    elif self.data.get('refit',{}).get('partial'):
                        prior=self.data['refit'].get('issues')
                newproof,stats=refit(self.file,raw,target,printer,self.work,key,self.proof,sections,prior)
            else:
                newproof,stats=fit_after_edit(self.file,raw,target,printer,self.work,key)
        else:
            stats=revise(self.file,target,changes)
        data={k:self.data[k] for k in ('source','source_hash','pages')}
        if 'parent' not in self.data or 'original_values' in self.data:
            originals=self.originals.copy()
            for change in changes:originals.setdefault(change['key'],change['before'])
            data['original_values']=originals
        data['mode']=self.mode
        data.update(first_name=self.base,output=target.name,output_hash=digest(target),
                    parent=self.file.name,parent_hash=self.data['output_hash'],edits=changes,refit=stats)
        msg='已另存修订稿。'
        if newproof:
            _write(proofpath,lambda f:shutil.copyfile(newproof.path,f),False)
            data.update(proof_file=proofpath.name,proof_hash=digest(proofpath),
                        calibration=dict(renderer=self.caption,spans=newproof.spans,build=newproof.build))
            msg+='编辑后 %d 页，重排后 %d 页。'%(sum(stats['before']),sum(stats['after']))
            if stats.get('partial'):
                msg+='已校正修改节，并核对相邻版面。'
            if stats['issues']:
                msg+='回印有 %d 项待复核。'%len(stats['issues'])
        else:
            msg+='按可用间距估算，未核验分页。'
        _write(meta,lambda f:f.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8'),False)
        self.load(Document(target))
        self.proof=newproof
        self.data,self.file,self.report=data,target,meta
        self.originals=data.get('original_values',{})
        self.notice=msg

    def request(self,request):
        index=request.get('index',0)
        if request['op']=='save':
            self.save(request['changes'],index)
        elif request['op']!='page':
            raise ValueError('未知操作')
        return self.page(index,request.get('sheet'))


def serve(args):
    sys.stdin.reconfigure(encoding='utf-8-sig')
    sys.stdout.reconfigure(encoding='utf8')
    with ExitStack() as stack:
        studio=None
        for line in sys.stdin:
            try:
                if not studio:
                    studio=Studio(*args,stack)
                data=studio.request(json.loads(line))
            except Exception as ex:
                data={'error':str(ex)[:350]}
            print(json.dumps(data,ensure_ascii=True),flush=True)
    return 0
