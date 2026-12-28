import argparse
from pathlib import Path

from .diagnostics import doctor,explain


def main(argv=None):
    p=argparse.ArgumentParser(prog="paperword",description="将本地 PDF 转为可编辑的 Word 文档")
    p.add_argument("pdf",type=Path,nargs="?")
    p.add_argument("--doctor",action="store_true",help="检查依赖、基础 OCR 和可选模型，不打开用户文件")
    p.add_argument("-o","--output",type=Path,help="默认输出到同名 .docx")
    p.add_argument("--pages",help="从 1 开始，如 1,3-5")
    p.add_argument("--ocr-language",choices=["auto","zh","ja","ru","ko"],default="zh",help="自动判断、中英通用、日文、俄文或韩文识别")
    p.add_argument("--goal",choices=["faithful","editable"],default="faithful",help="高保真或自由编辑")
    p.add_argument("--gpu",action="store_true",help="优先使用 DirectML 进行 OCR 文字检测")
    p.add_argument("--ocr",choices=["auto","off","always"],default="auto",help="自动分区、关闭或整页识别")
    p.add_argument("--images",choices=["auto","keep"],default="auto",help="电子页内插图自动分区或保留为图片")
    p.add_argument("--dpi",type=int,default=200)
    p.add_argument("--no-rotate",action="store_true")
    p.add_argument("--no-join",action="store_true",help="关闭跨页续表拼接")
    p.add_argument("--no-fast-text",action="store_true",help="关闭可选的 PDF Oxide 纯文字加速")
    p.add_argument("--calibrate",action="store_true",help="在本机使用桌面 Word 回印、校正并复验")
    p.add_argument("--efficient",action="store_true",help="用桌面 Word 合并试印，减少精校轮次")
    p.add_argument("--independent",action="store_true",help="仅用本机 LibreOffice 试印和校正，无需微软 Word")
    p.add_argument("--cross",action="store_true",help="用 Word 和 LibreOffice 交叉精校，只有一种可用时使用该软件")
    p.add_argument("--quick",action="store_true",help="Word 快速分页检查，有溢出时转入完整校正")
    p.add_argument("--word-workers",type=int,choices=(1,2,3),default=3,help="临时回印的 Word 实例上限，1 表示关闭并行")
    p.add_argument("--workers",type=int,choices=range(7),default=0,help="电子稿解析进程数，0 自动，1 串行")
    p.add_argument("--audit",action="store_true",help="快速模式也导出打印稿检查墨迹。完整校正已包含此项。")
    p.add_argument("--stroke-bold",action="store_true",help="尝试把填充并描边的电子文字还原成粗体，建议核对换行")
    p.add_argument("--no-auto-style",action="store_true",help="完整校正时跳过描边与单元格位置的额外打印试验")
    p.add_argument("--recognizer",help="可选的本地 RapidOCR 中文识别 ONNX 模型路径")
    p.add_argument("--fast-recognizer",help="可选的轻量识别模型，数字行和低置信行由标准模型复读")
    p.add_argument("--formula-images",action="store_true",help="保留部分独立 TeX 公式原图，图内不可编辑")
    p.add_argument("--editable-math",action="store_true",help="把可解析的电子公式及部分独立扫描等式转为 Word 公式")
    p.add_argument("--chart-data",action="store_true",help="在文末附加核对后的年度柱形图百分比表，不改变原图。预览只包含原稿页。")
    p.add_argument("--native-chart",action="store_true",help="在文末生成可编辑的年度百分比柱形图。仅含已确认数据，优先于 --chart-data。")
    p.add_argument("--inplace-charts",action="store_true",help="高保真模式下原位生成标签完整且可核对的柱图、折线图和组合图。")
    p.add_argument("--photo",action="store_true",help="尝试校正拍照页的纸面透视和不均匀照明")
    p.add_argument("--vision",action=argparse.BooleanOptionalAction,default=None,
                   help="扫描页使用本地增强模型，默认在已安装模型且启用拍照或公式模式时使用")
    p.add_argument("--detector",help="可选的本地 RapidOCR 文字检测 ONNX 模型路径")
    p.add_argument("--report",type=Path,help="写入含复核文字及位置的 JSON 文件")
    p.add_argument("--proof",type=Path,help="保留精校后的实际回印 PDF")
    p.add_argument("--force",action="store_true",help="允许覆盖指定输出文件")
    a=p.parse_args(argv)
    if a.doctor:
        if a.pdf:p.error("环境检查无需指定 PDF")
        raise SystemExit(doctor())
    if not a.pdf:p.error("请提供 PDF 文件或使用 --doctor")
    if sum([a.quick,a.calibrate,a.efficient,a.independent,a.cross])>1:
        p.error("请只选择一种校正模式")
    def log(page):
        print(f"第 {page.number} 页  {page.mode}  表格 {len(page.tables)}  待核对 {len(page.review)}",flush=True)
        for warning in page.warnings:
            print("  "+warning)
    try:
        from .engine import convert,Options
        opts=Options(a.pages,a.ocr,a.images,a.dpi,not a.no_rotate,not a.no_join,
                     calibrate=a.calibrate,ocr_language=a.ocr_language,recognizer=a.recognizer,fast_text=not a.no_fast_text,
                     goal=a.goal,gpu=a.gpu,
                     word_workers=a.word_workers,detector=a.detector,quick=a.quick,
                     workers=a.workers,audit=a.audit,stroke_bold=a.stroke_bold,auto_style=not a.no_auto_style,
                     efficient=a.efficient,independent=a.independent,cross=a.cross,fast_recognizer=a.fast_recognizer,
                     formula_images=a.formula_images,editable_math=a.editable_math,photo=a.photo,vision=a.vision,chart_data=a.chart_data,native_chart=a.native_chart,inplace_charts=a.inplace_charts)
        data=convert(a.pdf,a.output,options=opts,report=a.report,overwrite=a.force,progress=log,proof_output=a.proof)
    except Exception as e:
        p.exit(1,f"转换失败  {explain(e)}\n")
    if "audit" in data:
        check=data['audit']
        print(f"原文与表格待核 {len(check['issues'])} 处，无文字层 {len(check['no_text_layer'])} 页")
        if 'printed' in check:
            print(f"打印待核 {len(check['printed']['issues'])} 处")
        if not a.report:
            for r in (check['issues']+check.get('printed',{}).get('issues',[]))[:12]:
                print(r)
    if "calibration" in data:
        result=data["calibration"]
        if result.get("verification")=="pagination":
            print("快速模式仅检查了分页，未执行逐页视觉校正")
        print(f"{result['renderer']} 回印 {result['renders']} 轮，采纳 {result['corrected']} 页的校正，"
              f"其中精细方案 {result.get('fine_selected',0)} 页，成稿 {result['spans'][-1][1]} 页")
        if result.get('viewer_totals'):
            print("Word %d 页，LibreOffice %d 页"%tuple(result['viewer_totals']))
            if result['disagreement']:print("分页不同的原稿页",result['disagreement'])
        if result.get('cross_fallback'):
            print("仅有一种软件可用，本次没有进行双软件复核。")
        if result.get("parallel_error"):
            print("并行回印不可用，已改用单实例")
        if result.get("rollback"):
            print("合并复验未通过，已保留校正前的版本")
    print(f"已生成 {a.output or a.pdf.with_suffix('.docx')}，共处理 {len(data['pages'])} 页")
