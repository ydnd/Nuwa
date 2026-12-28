"""Editable OOXML charts with a self-contained two-column numeric workbook.

No formulas or links are obtained from input PDFs. Only verified years and
finite numeric amounts enter the workbook and the cached chart series.
"""
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile,ZIP_DEFLATED
from docx.opc.part import Part
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.shared import Pt
from .chart_data import YEAR,PERCENT

BASE='http://schemas.openxmlformats.org/'
REL=BASE+'officeDocument/2006/relationships'
SHEET=BASE+'spreadsheetml/2006/main'
C=BASE+'drawingml/2006/chart'
A=BASE+'drawingml/2006/main'
WP=BASE+'drawingml/2006/wordprocessingDrawing'
MIME='application/vnd.openxmlformats-officedocument.'
XLSX=MIME+'spreadsheetml.sheet'
CHART=MIME+'drawingml.chart+xml'


def checked(rows):
    valid=[]
    if not 4<=len(rows)<=40:raise ValueError('invalid number of categories')
    for year,text in rows:
        if not YEAR.fullmatch(year) or not PERCENT.fullmatch(text):raise ValueError('unverified series value')
        if valid and int(year)!=int(valid[-1][0])+1:raise ValueError('ambiguous period')
        value=Decimal(text[:-1].replace('−','-'))/100
        valid.append((year,format(value,'f')))
    return valid


def package(series):
    # Plain inline strings are confined to fixed column headings and year labels.
    types=f'<Types xmlns="{BASE}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{XLSX}.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="{MIME}spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="{MIME}spreadsheetml.styles+xml"/></Types>'
    def links(items):
        refs=''.join(f'<Relationship Id="rId{i}" Type="{REL}/{kind}" Target="{target}"/>' for i,(kind,target) in enumerate(items,1))
        return f'<Relationships xmlns="{BASE}package/2006/relationships">{refs}</Relationships>'
    book=f'<workbook xmlns="{SHEET}" xmlns:r="{REL}"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'
    style=f'<styleSheet xmlns="{SHEET}"><numFmts count="1"><numFmt numFmtId="164" formatCode="0.0##%"/></numFmts><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
    values='<row r="1"><c r="A1" t="inlineStr"><is><t>Year</t></is></c><c r="B1" t="inlineStr"><is><t>Rate</t></is></c></row>'
    values+=''.join(f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{yr}</t></is></c><c r="B{i}" s="1"><v>{num}</v></c></row>'
                    for i,(yr,num) in enumerate(series,2))
    sheet=f'<worksheet xmlns="{SHEET}"><dimension ref="A1:B{len(series)+1}"/><cols><col min="1" max="2" width="14" customWidth="1"/></cols><sheetData>{values}</sheetData></worksheet>'
    buffer=BytesIO()
    with ZipFile(buffer,'w',ZIP_DEFLATED) as z:
        for name,body in [('[Content_Types].xml',types),('_rels/.rels',links([('officeDocument','xl/workbook.xml')])),
                ('xl/workbook.xml',book),('xl/_rels/workbook.xml.rels',links([('worksheet','worksheets/sheet1.xml'),('styles','styles.xml')])),
                ('xl/styles.xml',style),('xl/worksheets/sheet1.xml',sheet)]:
            z.writestr(name,body.encode('utf8'))
    return buffer.getvalue()


def chart_xml(series):
    n=len(series)
    def points(col):
        return f'<c:ptCount val="{n}"/>'+''.join(f'<c:pt idx="{i}"><c:v>{p[col]}</c:v></c:pt>' for i,p in enumerate(series))
    return f"""<c:chartSpace xmlns:c="{C}" xmlns:a="{A}" xmlns:r="{REL}">
<c:lang val="zh-CN"/><c:chart><c:autoTitleDeleted val="1"/><c:plotArea><c:layout/>
<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>
<c:ser><c:idx val="0"/><c:order val="0"/><c:tx><c:strRef><c:f>Data!$B$1</c:f><c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>Rate</c:v></c:pt></c:strCache></c:strRef></c:tx>
<c:spPr><a:solidFill><a:srgbClr val="3485B7"/></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr><c:invertIfNegative val="0"/>
<c:cat><c:strRef><c:f>Data!$A$2:$A${n+1}</c:f><c:strCache>{points(0)}</c:strCache></c:strRef></c:cat>
<c:val><c:numRef><c:f>Data!$B$2:$B${n+1}</c:f><c:numCache><c:formatCode>0.0##%</c:formatCode>{points(1)}</c:numCache></c:numRef></c:val></c:ser>
<c:dLbls><c:numFmt formatCode="0.0##%" sourceLinked="0"/><c:dLblPos val="outEnd"/><c:showLegendKey val="0"/><c:showVal val="{int(n<=12)}"/><c:showCatName val="0"/><c:showSerName val="0"/></c:dLbls>
<c:gapWidth val="72"/><c:axId val="10"/><c:axId val="20"/></c:barChart>
<c:catAx><c:axId val="10"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/><c:tickLblPos val="low"/><c:crossAx val="20"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/></c:catAx>
<c:valAx><c:axId val="20"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/><c:majorGridlines/><c:numFmt formatCode="0%" sourceLinked="0"/><c:tickLblPos val="nextTo"/><c:crossAx val="10"/><c:crosses val="autoZero"/><c:crossBetween val="between"/></c:valAx>
</c:plotArea><c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>
<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>""".encode('utf8')


def insert(doc,rows):
    values=checked(rows)
    pkg=doc.part.package
    chart=Part(pkg.next_partname('/word/charts/chart%d.xml'),CHART,chart_xml(values),pkg)
    data=Part(pkg.next_partname('/word/embeddings/ChartData%d.xlsx'),XLSX,package(values),pkg)
    if chart.relate_to(data,RT.PACKAGE)!='rId1':raise ValueError('chart relationship conflict')
    ref=doc.part.relate_to(chart,RT.CHART)
    index=doc.part.next_id
    paragraph=doc.add_paragraph()
    paragraph.paragraph_format.line_spacing=1.
    run=paragraph.add_run()
    run._r.append(parse_xml(f"""<w:drawing xmlns:w="{BASE}wordprocessingml/2006/main" xmlns:wp="{WP}" xmlns:c="{C}" xmlns:a="{A}" xmlns:r="{REL}">
<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{int(Pt(456))}" cy="{int(Pt(246))}"/>
<wp:docPr id="{index}" name="Annual series {index}" descr="可编辑年度百分比"/><wp:cNvGraphicFramePr/>
<a:graphic><a:graphicData uri="{C}"><c:chart r:id="{ref}"/></a:graphicData></a:graphic></wp:inline></w:drawing>"""))
