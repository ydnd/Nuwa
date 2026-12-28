"""One local desktop queue. Open one renderer, process documents sequentially."""
from multiprocessing import freeze_support
from pathlib import Path
import json
import sys
from contextlib import ExitStack,contextmanager

LABELS={'local':'本地转换','efficient':'Word 快速精校','calibrate':'Word 完整精校',
        'independent':'LibreOffice 独立精校','cross':'Word + LibreOffice'}

def select_mode(requested,stack):
    if requested=='cross':
        from paperword.cross_office import CrossOffice
        try:
            pair=stack.enter_context(CrossOffice())
        except RuntimeError:
            # For desktop queues report the actual mode, even on a machine
            # that only has the built-in converter.
            return 'local',None
        if len(pair.sessions)==2:return 'cross',pair
        session=pair.sessions[0]
        return ('efficient' if session.name=='Microsoft Word' else 'independent'),session
    """Only auto may choose a different renderer, and only before conversion."""
    if requested!='auto':return requested,None
    from paperword.word import WordSession
    from paperword.office import LibreOffice
    import subprocess
    for mode,factory in [('efficient',WordSession),('independent',LibreOffice)]:
        try:return mode,stack.enter_context(factory())
        except (ImportError,OSError,ValueError,RuntimeError,subprocess.SubprocessError):continue
    return 'local',None

class QueueSession:
    """Keep the Office process, never the report, file, or parsed pages."""
    def __init__(self,requested):
        self.requested=requested
        self.stack=ExitStack()
        self.current=None

    def close(self):
        self.current=None
        self.stack.close()

    @contextmanager
    def borrow(self):
        try:
            if self.current is None:
                mode,office=select_mode(self.requested,self.stack)
                if office is None and mode in ('efficient','calibrate'):
                    from paperword.word import WordSession
                    office=self.stack.enter_context(WordSession())
                elif office is None and mode=='independent':
                    from paperword.office import LibreOffice
                    office=self.stack.enter_context(LibreOffice())
                self.current=mode,office
            yield self.current
        except Exception:
            # Do not retry an in-flight document or share a broken COM session.
            self.close()
            raise


def run():
    import argparse
    out=sys.stdout
    if out:
        out.reconfigure(encoding='utf8')
    def send(**row):
        print(json.dumps(row,ensure_ascii=True),flush=True)
    p=argparse.ArgumentParser()
    p.add_argument('input',type=Path,nargs='?')
    p.add_argument('target',type=Path,nargs='?')
    p.add_argument('--batch',action='store_true',help='通过标准输入逐份接收桌面队列')
    p.add_argument('--mode',choices=[*LABELS,'auto'],default='local')
    p.add_argument('--pages')
    p.add_argument('--goal',choices=('faithful','editable'),default='faithful')
    p.add_argument('--gpu',action='store_true')
    p.add_argument('--formula-images',action='store_true')
    p.add_argument('--editable-math',action='store_true')
    p.add_argument('--chart-data',action='store_true')
    p.add_argument('--native-chart',action='store_true')
    p.add_argument('--inplace-charts',action='store_true')
    p.add_argument('--photo',action='store_true')
    p.add_argument('--plain-images',action='store_true',help='直接导入的图片跳过纸面透视与弯曲校正')
    p.add_argument('--ocr-language',default='zh',choices=['zh','ja','ru','ko','auto'])
    p.add_argument('--ocr',default='auto',choices=['auto','off','always','draft','smart'])
    args=p.parse_args()
    if not args.batch:
        if not args.input or not args.target:p.error('请指定 PDF 或照片和输出目录')
        return job(args,send)
    if args.input or args.target:p.error('批处理路径从标准输入读取')
    sys.stdin.reconfigure(encoding='utf-8-sig')
    session=QueueSession(args.mode)
    from paperword.ocr import batch_models
    session.stack.enter_context(batch_models())
    try:
        for line in sys.stdin:
            try:
                paths=json.loads(line)
                if not (isinstance(paths,list) and len(paths)==2 and
                        all(isinstance(s,str) and s.strip() for s in paths)):
                    raise ValueError('无效的队列路径')
                source,target=map(Path,paths)
            except (ValueError,TypeError) as ex:
                send(event='error',message=str(ex)[:240])
                continue
            job(argparse.Namespace(**(vars(args)|dict(input=source,target=target))),send,session)
    finally:
        session.close()
    return 0


def job(args,send,session=None):
    from time import perf_counter
    import pypdfium2 as pdf
    from paperword import convert,Options
    from paperword.engine import page_numbers,_write
    from desktop.photos import document,EXTENSIONS
    from desktop.studio import digest,priority,review_paths
    try:
        source=args.input.resolve()
        photo=source.suffix.lower() in EXTENSIONS
        if not source.is_file() or not (photo or source.suffix.lower()=='.pdf'):
            raise ValueError('请选择存在的 PDF、JPG 或 PNG 文件')
        folder=args.target.resolve()
        folder.mkdir(parents=True,exist_ok=True)
        start=perf_counter()
        if photo:
            selected=[1]
        else:
            with pdf.PdfDocument(source) as doc:
                selected=page_numbers(args.pages,len(doc))
        for i in range(10000):
            stem=source.stem+(' ('+str(i)+')' if i else '')
            docx=folder/(stem+'.docx')
            if not docx.exists() and not docx.is_symlink():
                break
        else:
            raise FileExistsError('找不到可用的输出文件名')
        processed=0
        def stage(name,page=0,lines=0,line_count=0):
            send(event='stage',stage=name,page=page,done=processed,total=len(selected),
                 lines=lines,lineCount=line_count)
        def progress(page):
            nonlocal processed
            processed+=1
            send(event='progress',page=page.number,total=len(selected),done=processed,mode=mode,
                 scanned=page.mode=='scan',tables=len(page.tables),review=len(page.review))
        opts={}
        send(event='start',total=len(selected))
        report,notes,printed=review_paths()
        source_hash=digest(source)
        if args.ocr in ('draft','smart'):
            home=Path(sys._MEIPASS) if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]/'.lab'
            tiny=home/'models'/'PP-OCRv6_rec_tiny.onnx'
            if not tiny.is_file():
                raise ValueError('未安装可选的 PP-OCRv6 Tiny 模型，请改用“自动识别扫描页”。')
            opts['recognizer' if args.ocr=='draft' else 'fast_recognizer']=str(tiny)
        with ExitStack() as stack,document(source) as input_pdf:
            mode,office=(stack.enter_context(session.borrow()) if session else select_mode(args.mode,stack))
            if mode=='local':printed=None
            else:opts[mode]=True
            settings=Options(pages=None if photo else args.pages,workers=0,ocr='auto' if args.ocr in ('draft','smart') else args.ocr,
                             goal=getattr(args,'goal','faithful'),gpu=getattr(args,'gpu',False),
                             ocr_language=getattr(args,"ocr_language","zh"),formula_images=args.formula_images,editable_math=args.editable_math,
                             photo=photo or args.photo,rectify_photo=not (photo and args.plain_images),
                             chart_data=getattr(args,'chart_data',False),native_chart=getattr(args,'native_chart',False),
                             inplace_charts=getattr(args,'inplace_charts',False),**opts)
            data=convert(input_pdf,docx,options=settings,progress=progress,stage=stage,proof_output=printed,office=office)
        stage("review")
        data.update(source=source.name,source_hash=source_hash,output_hash=digest(docx),mode=mode,requested_mode=args.mode,ocr_mode=args.ocr,
                    proof_hash=digest(printed) if printed else None)
        profiles={'zh':'ZH/EN','en':'EN','ja':'JA','ru':'RU','ko':'KO'}
        if data.get('quality'):
            data['quality']['profiles']=sorted({profiles[r['language']] for pg in data['pages']
                for r in pg.get('regions',()) if r.get('type') in ('scan','image-ocr') and r.get('language') in profiles})
        flags=[v for pg in data['pages'] for v in pg['review']]
        urgent=sum(map(priority,flags))
        data['review_summary']=dict(priority=urgent,routine=len(flags)-urgent)
        _write(report,lambda f:f.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8'),False)
        checks=data['audit']
        rows=['女娲 复核清单',source.name,'金额、数量、技术参数、印章和表格归属请对照原件核实。','']
        calibration=data.get('calibration',{})
        conflicts=calibration.get('disagreement',[])
        if args.mode=='cross':
            if mode!='cross':rows.append('未能同时启动两款软件，本次使用'+LABELS[mode]+'。')
            else:
                rows.append('分别回印了 Word 和 LibreOffice。预览使用 Word 成稿。')
                if conflicts:rows.append('两款软件分页不同的原稿页：'+ '、'.join(map(str,conflicts)))
        if args.mode=='auto':
            rows.append('本次自动选择了'+LABELS[mode]+'。')
            if mode=='local':rows.append('未能启动桌面排版软件，本次未核验实际分页。')
        if args.ocr=='draft':
            rows.append('快速草稿。报价、金额和签章页请使用自动识别再核对。')
        elif args.ocr=='smart':
            rows.append('智能加速。对含数字或不确定的识别行使用标准模型复读，仍需核对原件。')
        rows.extend(['识别提示中优先复核 %d 项，常规数字 %d 项。常规项在清单末尾。'%(urgent,len(flags)-urgent),''])
        reasons={'photo-quality':'拍照质量','amount-edge':'复核贴近表格边线的金额','cell-end-recovered':'补回格末字符','cross-cell-split':'跨列文字已拆分','number':'数字',
                 'ink-overlap':'印章遮挡','monochrome-seal-row':'黑白印章按图保留','red-letterhead':'红头标题按图保留',
                 'cross-cell-review':'疑似串列','cell-end-review':'格末疑似漏字','recovered-code-review':'补回编码',
                 'price-split':'已复识拆分数量和金额，请核对','range-separator':'百分比连接号','low-confidence':'低置信文字',
                 'decimal-suspect':'疑似漏小数点','decimal-recovered':'复识补回小数点，请核实',
                 'heading-review':'疑似漏识标题','heading-recovered':'补回标题，请核对末字',
                 'price-suffix-review':'单价尾部有杂字，复识后请核对','amount-mismatch':'数量与金额不符',
                 'possible-seal':'疑似印章','numeric-cell-review':'请核对数字列','handwriting-review':'手写区域',
                 'diagonal-artwork':'斜向水印按图处理，请核对',
                 'formula-verify':'已还原扫描公式，请核对每个符号','formula-uncertain':'扫描公式不确定，请核对原件',
                 'column-review':'分栏复读，请核对文字或数字','line-recovered':'低置信行已复读，请核对',
                 'stamp-image-only':'印章文字仅保留原图',
                 'figure-label':'图内可编辑标签，请检查拼写和位置',
                 'graphics-review':'图形完整性待核对',
                 'overlap-price':'金额与前文重叠，已分开，请核对',
                 'decimal-confirmed':'小数点已按合计或复读校正，请核实','decimal-review':'小数点有疑问，请核实',
                 'balance-mismatch':'本行收支与前后余额不符，请对照原件',
                 'cell-recovered':'补回单元格','cell-disagreement':'两次识别不一致','unread-line':'疑似漏行','link-review':'核对网址','mixed-script':'核对混用字母','toc-index':'核对目录编号'}
        count=len(conflicts)
        appendix=[]
        for page in data['pages']:
            if not checks.get('printed') and any(r.get('estimated_overflow') for r in page.get('regions',())):
                rows.extend(['第 %d 页'%page['page'],'内容较密，建议精校确认分页。'])
                count+=1
            if page['warnings'] or page['review']:
                selected_flags=[v for v in page['review'] if priority(v)]
                warnings=[w for w in page['warnings'] if not w.startswith('请核对 OCR 数字、低置信文字')]
                if selected_flags or warnings:
                    rows.append('第 %d 页'%page['page'])
                    rows.extend(warnings)
                for v in page['review']:
                    key=v.get('reason','')
                    box=v.get('bbox')
                    location=('（左 %.0f，上 %.0f 磅）'%(box[0],box[1])) if box else ''
                    previous=('原读 '+str(v['original'])[:80]+' → ') if 'original' in v else ''
                    hint=('  候选 '+str(v['suggested'])) if v.get('suggested') else ''
                    line='  '+reasons.get(key,key)+location+'  '+previous+str(v.get('text',''))[:100]+hint
                    if priority(v):
                        rows.append(line)
                    else:
                        appendix.append('第 %d 页'%page['page']+line)
                if selected_flags or warnings:
                    rows.append('')
                    count+=len(selected_flags)+len(warnings)
        proof=checks.get('printed',{})
        if proof and proof.get('pages')!=len(selected):
            rows.append('回印页数与原稿不同，请核对跨页表格和分页。')
            count+=1
        audit_names={'source-content-review':'原稿与成稿内容有差异','fixed-row-risk':'单元格可能截字',
                     'recognized-content-review':'识别稿与成稿内容有差异',
                     'print-content-review':'回印内容可能不完整','blank-glyphs':'回印疑似截字',
                     'overlapping-glyphs':'回印文字重叠','isolated-folio':'回印仅有页码',
                     'rotation-unchecked':'旋转页未核验'}
        for group,is_print in ((checks['issues'],False),(proof.get('issues',[]),True)):
            for v in group:
                label=audit_names.get(v.get('reason'),'内容待核')
                if v.get('pages'):label='原件第 '+', '.join(map(str,v['pages']))+' 页　'+label
                elif is_print and v.get('page'):label=f"成稿第 {v['page']} 页　"+label
                elif v.get('section'):label=f"成稿第 {v['section']} 节　"+label
                if v.get('row'):label+=f"　表 {v['table']} 第 {v['row']} 行第 {v['column']} 列"
                if v.get('missing_count'):label+=f"　疑似缺少 {v['missing_count']} 字"
                if v.get('check_values'):label+='　请核对 '+', '.join(v['check_values'])
                if v.get('text'):label+='　'+v['text'][:80]
                rows.append(label)
                count+=1
        if not count:
            rows.append('未发现优先复核项，仍请核对关键内容。')
        if appendix:
            rows.extend(['','常规数字备查，重要金额和编号请逐一核对。',*appendix])
        _write(notes,lambda f:f.write_text('\n'.join(rows),encoding='utf-8-sig'),False)
        regions=[r for pg in data['pages'] for r in pg.get('regions',())]
        send(event='done',file=str(docx),notes=str(notes),report=str(report),count=count,mode=mode,renderer=LABELS[mode],
             pageConflicts=len(conflicts),crossPages=calibration.get('viewer_totals'),
             assessment=data.get('quality'),gpuUsed=any(r.get('detector_provider')=='directml' for r in regions),
             gpuFallback=any(r.get('gpu_fallback') for r in regions),
             quality=next((v['text'] for v in flags if v.get('reason')=='photo-quality'),''),
             imagesOnly=sum(pg['mode']=='image-only' for pg in data['pages']),
             total=len(selected),seconds=round(perf_counter()-start,1),
             pages=checks.get('printed',{}).get('pages',0))
    except Exception as ex:
        from paperword.diagnostics import explain
        send(event='error',message=explain(ex))
        return 1
    return 0

if __name__=='__main__':
    freeze_support()
    if sys.argv[1:2]==['--studio']:
        from desktop.studio import serve
        sys.exit(serve(sys.argv[2:]))
    sys.exit(run())
