from __future__ import annotations
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import RLock

import pdfplumber
import pypdfium2

from .extract import parse_page
from .fast_text import FastText
from .ocr import LocalOCR
from . import languages
from .tables import stitch

# PDFium is not thread safe. Use separate processes to convert concurrently.
_pdf_lock = RLock()


@dataclass(frozen=True)
class Options:
    pages: str | None = None
    ocr: str = "auto"
    images: str = "auto"
    dpi: int = 200
    auto_rotate: bool = True
    merge_tables: bool = True
    cache: str | None = None
    calibrate: bool = False
    recognizer: str | None = None
    fast_text: bool = True
    word_workers: int = 3
    detector: str | None = None
    quick: bool = False
    workers: int = 1
    audit: bool = False
    stroke_bold: bool = False
    auto_style: bool = True
    efficient: bool = False
    independent: bool = False
    fast_recognizer: str | None = None
    formula_images: bool = False
    editable_math: bool = False
    photo: bool = False
    vision: bool | None = None
    reuse_scans: bool = True
    rectify_photo: bool = True
    ocr_language: str = "zh"
    goal: str = "faithful"
    gpu: bool = False
    chart_data: bool = False
    native_chart: bool = False
    cross: bool = False
    inplace_charts: bool = False

    def __post_init__(self):
        if self.goal not in ("faithful","editable"):
            raise ValueError("转换目标应为 faithful 或 editable")
        languages.validate(self.ocr_language, self.recognizer, self.fast_recognizer)
        if self.formula_images and self.editable_math:
            raise ValueError("只能选择一种公式模式")
        if self.fast_recognizer and (self.recognizer or self.cache):
            raise ValueError("智能加速使用标准模型复核，不支持指定第二个识别器或缓存")
        if sum((self.independent,self.efficient,self.cross))>1 or self.cross and self.quick:
            raise ValueError("请只选择一种校正模式")
        if self.independent or self.efficient or self.cross:
            object.__setattr__(self,'calibrate',True)
        if self.ocr not in ("auto", "off", "always") or self.images not in ("auto", "keep"):
            raise ValueError("无效的 OCR 或插图模式")
        if not 96 <= self.dpi <= 400:
            raise ValueError("分辨率应在 96 至 400 DPI 之间")
        if self.word_workers not in (1,2,3):
            raise ValueError("Word 并发数应为 1、2 或 3")
        if not 0<=self.workers<=6:
            raise ValueError("解析进程数应在 0 至 6 之间")
        if self.calibrate and self.quick:
            raise ValueError("请只选择一种校正模式")


def page_numbers(value, total):
    if value is None:
        return list(range(1,total+1))
    pages = set()
    for part in value.split(","):
        nums = part.strip().split("-")
        if not 1 <= len(nums) <= 2 or not all(n.strip().isdecimal() for n in nums):
            raise ValueError("页码格式应为 1,3-5")
        start, end = int(nums[0]),int(nums[-1])
        if not 1 <= start <= end <= total:
            raise ValueError(f"页码应在 1 至 {total} 之间且按升序填写")
        pages.update(range(start,end+1))
    return sorted(pages)


def _parse_batch(job):
    source,options=job
    return _serial(source,options)


def read_pages(source, options, progress=None, stage=None):
    """Parallelize only long digital documents. Stitch once across batch boundaries."""
    workers=options.workers or min(4,max(1,(os.cpu_count() or 2)//2))
    if workers>1 and not options.gpu and options.ocr!='always' and not options.cache and isinstance(source,(str,Path)):
        with _pdf_lock,pypdfium2.PdfDocument(source) as f:
            ids=page_numbers(options.pages,len(f))
            if len(ids)>=36:
                for index in [0,len(ids)//2,-1]:
                    pg=f[ids[index]-1]
                    tp=pg.get_textpage()
                    chars=tp.count_chars()
                    tp.close()
                    pg.close()
                    if chars<16:
                        workers=min(2,workers)
                        break
            else:
                # Bound OCR concurrency to two processes including their ONNX runtimes.
                workers=1
                if len(ids)>=6 and options.ocr=='auto' and (os.cpu_count() or 1)>=8:
                    small=[]
                    for index in (0,len(ids)//2,-1):
                        pg=f[ids[index]-1]
                        tp=pg.get_textpage()
                        small.append(tp.count_chars()<16)
                        tp.close()
                        pg.close()
                    if all(small):
                        workers=2
        if workers>1:
            from concurrent.futures import ProcessPoolExecutor
            from concurrent.futures.process import BrokenProcessPool
            from multiprocessing import get_context
            size=max(2 if len(ids)<36 else 10,(len(ids)+2*workers-1)//(2*workers))
            jobs=[(source,replace(options,workers=1,merge_tables=False,
                        pages=','.join(map(str,ids[i:i+size])))) for i in range(0,len(ids),size)]
            pages=[]
            try:
                with ProcessPoolExecutor(max_workers=workers,mp_context=get_context('spawn')) as pool:
                    for batch in pool.map(_parse_batch,jobs):
                        pages.extend(batch)
                        if progress:
                            for p in batch:
                                progress(p)
            except (OSError,BrokenProcessPool):
                # Earlier completed batches have already been reported to the client.
                reported={p.number for p in pages}
                return _serial(source,options,(lambda p:progress(p) if p.number not in reported else None)
                               if progress else None)
            if options.merge_tables:
                stitch(pages)
            return pages
    return _serial(source,options,progress,stage)


def _serial(source, options, progress=None, stage=None):
    from .form_appearance import enable_forms,preserve_signatures
    pages=[]
    ocr=LocalOCR(options.cache,options.recognizer,options.detector,options.fast_recognizer,
                 language=options.ocr_language if options.ocr!="off" else "zh")
    ocr.stage=stage
    ocr.gpu=options.gpu
    fast=FastText(source) if options.fast_text and options.ocr!="always" else None
    with _pdf_lock, pypdfium2.PdfDocument(source) as pdf:
        enable_forms(pdf)
        selected=page_numbers(options.pages,len(pdf))
        with pdfplumber.open(source,pages=selected) as doc:
            for pg in doc.pages:
                num=pg.page_number
                if stage:stage("page",num)
                image=pdf[num-1]
                try:
                    chars=fast.extract(pg,image) if fast else None
                    if chars is None and fast:
                        from .content17 import prepare
                        prepare(pg)
                    page=parse_page(pg,image,num,ocr,options,chars)
                    if page.tables:
                        from .money import review_rows
                        for grid in page.tables:
                            if grid.cols>=3:review_rows(page,grid)
                    if page.mode=='scan':
                        from .quality import script_reviews
                        script_reviews(page)
                    preserve_signatures(image,page)
                    pages.append(page)
                    if progress:
                        progress(page)
                finally:
                    image.close()
                    pg.close()
    if not pages:
        raise ValueError("没有可转换的页面")
    if options.merge_tables:
        stitch(pages)
    return pages


def _write(path, produce, overwrite):
    path.parent.mkdir(exist_ok=True,parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp=Path(f.name)
    try:
        produce(temp)
        if overwrite:
            os.replace(temp,path)
        else:
            # Atomically fail if another process created the output in the interim.
            os.link(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def convert(source, output=None, *, options=None, report=None, overwrite=False, progress=None, proof_output=None,
            office=None, stage=None):
    """Return diagnostics. Input and output are local filesystem paths, page numbers start at 1."""
    source=Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)
    output=Path(output) if output else source.with_suffix(".docx")
    files=[(output,".docx")]+([(Path(report),".json")] if report else [])
    if proof_output:
        if not options or not options.calibrate:
            raise ValueError("导出回印稿需要选用精校模式")
        files.append((Path(proof_output),'.pdf'))
    for path,suffix in files:
        if path.suffix.lower()!=suffix or source.resolve()==path.resolve() or path.is_symlink():
            raise ValueError(f"请指定独立的 {suffix} 输出文件")
        if path.exists() and not overwrite:
            raise FileExistsError(f"{path} 已存在，如需覆盖请指定 --force")
    options=options or Options()
    if office is not None:
        required='Word + LibreOffice' if options.cross else 'LibreOffice' if options.independent else 'Microsoft Word'
        if not (options.calibrate or options.quick) or getattr(office,'name',None)!=required:
            raise ValueError('排版会话与所选校正模式不匹配')
    args=source,output,options,report,overwrite,progress,proof_output,stage
    if options.cross and office is None:
        from .cross_office import CrossOffice
        with CrossOffice() as pair:
            return _convert(*args,pair)
    if options.independent and office is None:
        from .office import LibreOffice
        from concurrent.futures import ThreadPoolExecutor
        with LibreOffice() as local,ThreadPoolExecutor(max_workers=1) as pool:
            return _convert(*args,local,pool.submit(local.prepare))
    return _convert(*args,office)


def _convert(source,output,options,report,overwrite,progress,proof_output,stage,office,ready=None):
    from .writer import build
    from contextlib import nullcontext
    pages=read_pages(source, options, progress,stage)
    if stage:stage("compose")
    doc=build(pages,editable=True) if options.goal=='editable' else build(pages)
    data={"source":source.name,"output":output.name,"pages":[p.report() for p in pages],
          "goal":options.goal,"gpu_requested":options.gpu,
          "ocr_language":options.ocr_language,
          "recognizer":("auto" if options.ocr_language=="auto" else
                         languages.MODELS[options.ocr_language][0] if options.ocr_language!="zh" and options.ocr!="off" else
                         'hybrid:'+Path(options.fast_recognizer).name if options.fast_recognizer else
                         Path(options.recognizer).name if options.recognizer else "default"),
          "detector":Path(options.detector).name if options.detector else "default"}
    with TemporaryDirectory(prefix='pw-proof-') as tmp:
        # Full calibration already rendered a proof. Quick mode only exports
        # one when the caller explicitly requests visual checks.
        proof=Path(tmp)/'final.pdf' if options.calibrate or (options.quick and options.audit) else None
        if options.calibrate or options.quick:
            if stage:stage("proof")
            from .calibrate import calibrate
            if office is not None:
                if ready:ready.result()
                renderer=nullcontext(office)
            else:
                from .word import WordSession
                renderer=WordSession(options.word_workers)
            with _pdf_lock,renderer as session:
                joint=options.cross and len(session.sessions)==2
                if options.cross and not joint:
                    session=session.sessions[0]
                if joint:
                    from .cross_office import calibrate_pair
                    doc,data['calibration']=calibrate_pair(source,pages,doc,session.sessions,tmp,proof,
                                                           editable=options.goal=='editable')
                elif options.goal=='editable':
                    # Fidelity trials would put the source line breaks back.
                    result=session.render(doc,Path(tmp),'flow',len(doc.sections))
                    renders=1
                    if options.calibrate and any(b-a>1 for a,b in result.spans):
                        from .natural import fit_overflow
                        doc,result,renders=fit_overflow(doc,pages,session,Path(tmp),result)
                    data['calibration']=dict(renderer=session.name,build=result.build,
                        spans=result.spans,renders=renders,flow=True)
                    if proof:
                        import shutil
                        shutil.copyfile(result.path,proof)
                elif options.efficient or options.independent or options.cross:
                    from .efficient import fast_calibrate
                    doc,data['calibration']=fast_calibrate(source,pages,doc,session,proof)
                else:
                    doc,data["calibration"]=calibrate(source,pages,doc,session,quick=options.quick,proof=proof)
            if options.cross and not joint:
                data["calibration"].update(cross_fallback=True,renderer=session.name)
            if data["calibration"].get("restored_pages"):
                data["pages"]=[p.report() for p in pages]
        if stage:stage("audit")
        from .audit import inspect
        with _pdf_lock:
            data["audit"]=inspect(doc,source,pages,proof)
        if proof_output:
            import shutil
            _write(Path(proof_output),lambda f:shutil.copyfile(proof,f),overwrite)
            data['proof_file']=Path(proof_output).name
    if options.chart_data or options.native_chart:
        from .chart_data import append
        data['chart_data_rows']=append(doc,pages,native=options.native_chart)
        data['native_chart']=options.native_chart
    from .quality import assess,graphics_review
    graphics_review(data)
    data["quality"]=assess(data)
    if stage:stage("save")
    _write(output,doc.save,overwrite)
    if report:
        _write(Path(report),lambda file:file.write_text(
            json.dumps(data,indent=2,ensure_ascii=False),encoding="utf8"),overwrite)
    return data
