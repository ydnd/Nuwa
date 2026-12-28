"""Opt-in native Word data tables for labelled, unstacked annual percentage bars."""
from collections import defaultdict
from statistics import median
import re

YEAR=re.compile(r'(?:19|20)[0-9]{2}')
PERCENT=re.compile(r'([+−-]?[0-9]{1,3}(?:\.[0-9]{1,3})?)%')


def series(rectangles,words):
    """Use printed values only. Bar lengths check sign and scale, never infer a missing number."""
    years=[v for v in words if YEAR.fullmatch(v['text'])]
    printed=[v for v in words if PERCENT.fullmatch(v['text'])]
    if min(len(printed),len(years))<4 or max(len(printed),len(years))>300:return []
    groups=defaultdict(list)
    for r in rectangles:
        if (not r.get('fill') or not 3<=r['width']<=65 or r['height']<3
                or r.get('non_stroking_color') is None):continue
        for key in ('top','bottom'):
            groups[(str(r['non_stroking_color']),round(r['width']),round(r[key]))].append(r)
    runs=[]
    for (_,width,zero),bars in groups.items():
        if not 4<=len(bars)<=40:continue
        bars=sorted(bars,key=lambda r:r['x0'])
        if any(u['x1']>=v['x0'] for u,v in zip(bars,bars[1:])):continue
        # Reject stacked or overlaid bars where two series share an abscissa.
        data=[]
        for r in bars:
            mid=(r['x0']+r['x1'])/2
            if any(v is not r and v.get('fill') and abs(v['width']-width)<1 and abs(v['x0']-r['x0'])<1
                   and min(abs(v['top']-r['bottom']),abs(v['bottom']-r['top']))<1 for v in rectangles):
                continue
            close=lambda v:abs((v['x0']+v['x1'])/2-mid)<=max(3,width*.41)
            category=[v for v in years if close(v) and v['top']>=max(zero,r['bottom'])-1
                      and v['top']-max(zero,r['bottom'])<180]
            pos=abs(r['bottom']-zero)<1
            amount=[v for v in printed if close(v) and -.49*(v['bottom']-v['top'])<(
                r['top']-v['bottom'] if pos else v['top']-r['bottom'])<max(9,.55*width)]
            if len(category)!=1 or len(amount)!=1:continue
            year=category[0];raw=amount[0]['text']
            x=float(raw[:-1].replace('−','-'))
            if not x or pos!=(x>0):continue
            data.append((year['text'],raw,year['top'],r['height']/abs(x)))
        if len(data)<4 or len(data)<.75*len(bars):continue
        scale=median(v[3] for v in data)
        if (max(v[2] for v in data)-min(v[2] for v in data)>3 or
                any(abs(v[3]/scale-1)>.065 for v in data)
                or any(int(v[0])-int(u[0])!=1 for u,v in zip(data,data[1:]))):continue
        runs.append([[v[0],v[1]] for v in data])
    return runs[0] if len(runs)==1 else []


def vertical_series(rects,words):
    """Rotated years, mixed signs and an outlined terminal period.

    Match all categories before accepting the series. Summary columns
    without a year are not part of the time series.
    """
    def mid(w):return (w['x0']+w['x1'])*.5
    years=sorted([w for w in words if not w.get('upright',True) and YEAR.fullmatch(w['text'])],key=mid)
    if not 5<=len(years)<=40:return []
    if any(int(b['text'])!=int(a['text'])+1 for a,b in zip(years,years[1:])):return []
    steps=[mid(b)-mid(a)for a,b in zip(years,years[1:])]
    pitch=median(steps)
    if pitch<7 or any(abs(x-pitch)>.18*pitch for x in steps):return []
    if max(w['top']for w in years[:-1])-min(w['top']for w in years[:-1])>2:return []
    bars=[r for r in rects if (r.get('fill') or r.get('stroke')) and .21*pitch<r['width']<.94*pitch
          and r['height']>1.1 and r.get('non_stroking_color') is not None]
    matches=[]
    for w in years:
        group=[r for r in bars if abs(mid(w)-mid(r))<.31*pitch]
        if len(group)==2 and sum(bool(r.get('fill')) for r in group)==1:
            a,b=group
            if all(abs(a[k]-b[k])<.15 for k in ('x0','x1','top','bottom')):
                group=[r for r in group if r.get('fill')]
        if len(group)!=1:return []
        matches.append(group[0])
    width=median(v['width'] for v in matches)
    if (any(abs(v['width']-width)>.45 for v in matches)
            or any(not v.get('fill') for v in matches[:-1])
            or len({str(v['non_stroking_color']) for v in matches})!=1):return []
    bases=[y for y in [matches[0]['top'],matches[0]['bottom']]
           if all(min(abs(v[z]-y) for z in ('top','bottom'))<.65 for v in matches)]
    if len(bases)!=1:return []
    zero=bases[0]
    if not -.5<=years[0]['top']-zero<=pitch:return []
    labels=[w for w in words if w.get('upright',True) and PERCENT.fullmatch(w['text'])]
    rows=[];scales=[]
    for yr,r in zip(years,matches):
        positive=abs(r['bottom']-zero)<.65
        options=[v for v in labels if abs(mid(v)-mid(r))<pitch*.35 and
                 -1.5<=(r['top']-v['bottom'] if positive else v['top']-r['bottom'])<min(30,1.5*pitch)]
        if len(options)!=1:return []
        num=options[0]['text']
        value=float(num[:-1].replace('−','-'))
        if not value or positive!=(value>0):return []
        scales.append(r['height']/abs(value))
        rows.append([yr['text'],num])
    ref=median(scales)
    if any(abs(k/ref-1)>.055 for k in scales):return []
    return rows


def rotated_data(pg):
    vertical=[ch for ch in pg.chars if not ch.get('upright',True) and (ch.get('text') or '').isdecimal()]
    if len(vertical)<20 or not all(c.get('matrix') and c['matrix'][1]>0 and c['matrix'][2]<0
                            and abs(c['matrix'][0])+abs(c['matrix'][3])<.01 for c in vertical):return []
    return vertical_series(pg.rects,pg.extract_words(line_dir_rotated='ltr',char_dir_rotated='btt'))


def protect_chart(pg,raster,page,tokens,dpi,render,encode):
    if (page.fields or page.labels or page.width<=page.height or len(tokens)>3000
            or not 8<=len(pg.rects)<=800 or any(t.confidence is not None or t.inline_math for t in tokens)
            or any(c.nested or c.pictures for g in page.tables for c in g.cells.values())):return
    from .series_panels import _apply
    import cv2
    import pypdfium2 as pdf
    try:
        rows=rotated_data(pg)
        if not rows:return
        # A genuine, unrelated table must survive even on a chart slide.
        for g in page.tables:
            hits=sum(r['height']>3 and r.get('fill') and 3<r['width']<60
                     and g.box.contains((r['x0']+r['x1'])/2,(r['top']+r['bottom'])/2,2)
                     for r in pg.rects)
            if hits<4 or any(len(c.text)>110 for c in g.cells.values()):return
        _apply(pg,raster,page,tokens,dpi,render,encode,('partition',[]),sheet=True,retained=[])
        if page.labels:
            from .fine_rules import face_metrics
            from .model import Line
            face_metrics(page)
            # Prevent Writer from breaking a bold heading across chart
            # axes. Keep the inter-word spaces in the DOCX text inventory.
            labels=[]
            for line in page.labels:
                if line.size<16 or line.box.top>.18*page.height or line.axis_rotation:
                    labels.append(line)
                    continue
                group=[]
                for t in line.tokens:
                    group.append(t)
                    if t.text.isspace() or t is line.tokens[-1]:
                        box=group[0].box
                        for x in group[1:]:box=box.union(x.box)
                        labels.append(Line(box,group))
                        group=[]
            page.labels=labels
            page.regions.append(dict(type='verified-series',years=len(rows)))
    except (ValueError,RuntimeError,pdf.PdfiumError,cv2.error,OverflowError):
        page.warnings.append('年度柱形与表格难以区分，请核对原图。')


def collect(pg,page,*,native=False):
    if (pg.rotation or any(pg.cropbox[:2]) or not 4<=len(pg.rects)<=2500
            or len(pg.chars)>4000 or page.fields):return
    data=series(pg.rects,pg.extract_words())
    rotated=False
    if not data:
        data=rotated_data(pg)
        rotated=bool(data)
    if data:
        page.regions.append(dict(type='chart-values',values=data,rotated_years=rotated))
        page.warnings.append('已在文末附加独立的 Word 柱形图，请核对年份和标注值。' if native else
                             '已在文末附加可编辑数据表。仅含已核对的年份与百分比，修改表格不会改变原图。')


def append(doc,pages,*,native=False):
    from docx.shared import Pt
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from .writer import spacer
    from docx.text.paragraph import Paragraph
    records=[(p.number,r['values']) for p in pages for r in p.regions if r.get('type')=='chart-values']
    if not records:return 0
    sec=doc.add_section()
    spacer(Paragraph(sec._sectPr.getprevious(),doc._body),1)
    sec.orientation=WD_ORIENT.PORTRAIT
    sec.page_width=Pt(595);sec.page_height=Pt(842)
    sec.left_margin=sec.right_margin=Pt(64)
    sec.top_margin=sec.bottom_margin=Pt(56)
    sec.footer.is_linked_to_previous=False
    sec.header.is_linked_to_previous=False
    doc.add_heading('图表数据',0)
    p=doc.add_paragraph('仅收录年份、百分比标签与柱高一致的项目。未识别的年份和其他系列未列入。'+
                        ('在图表上选择“编辑数据”可修改本页柱形。原稿图形保持不变。' if native else '修改本表不会更新原图。'))
    p.paragraph_format.space_after=Pt(12)
    count=0
    for num,rows in records:
        doc.add_heading(f'原稿第 {num} 页 · 年度柱形数据',level=2)
        if any(r.get('rotated_years') for page in pages if page.number==num for r in page.regions):
            doc.add_paragraph('仅列有明确年份与百分比的年度数据。汇总柱未列入，末年口径和审计状态请对照原稿脚注。')
        if native:
            from .native_chart import insert
            insert(doc,rows)
            count+=len(rows)
            continue
        table=doc.add_table(rows=0,cols=2)
        table.style='Table Grid'
        for i,values in enumerate([['年份','标注值（%）'],*rows]):
            for cell,value in zip(table.add_row().cells,values):
                p=cell.paragraphs[0]
                p.paragraph_format.space_before=p.paragraph_format.space_after=Pt(4)
                p.alignment=WD_ALIGN_PARAGRAPH.CENTER
                run=p.add_run(value);run.font.size=Pt(11);run.bold=i==0
        count+=len(rows)
    return count
