"""Native grouped percentage bars in the original chart frame."""
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile,ZIP_DEFLATED
from lxml import etree as ET
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.part import Part
from docx.shared import Pt
from docx.oxml import parse_xml
from . import native_chart as c
from .cluster_chart import safe,require
from .model import Box
import re

def tag(name,**attrs):
    return ET.Element('{'+c.C+'}'+name,**{k:str(v) for k,v in attrs.items()})

def checked(d):
    m=len(d['categories']);k=len(d['names'])
    require(3<=m<=16 and 2<=k<=6 and len(d['values'])==len(d['footnotes'])==m)
    require(len(d['colors'])==k and all(re.fullmatch('[A-F0-9]{6}',a)for a in d['colors']))
    for s in d['names']+d['categories']:safe(s)
    require(0<d['maximum']<=100 and 0<=d['gap']<=500)
    kind=d.get('kind','columns')
    require(kind in ('columns','lines','stacked','combo','share'))
    require(d.get('line_ids',[])==list(range(0 if kind=='lines' else 1 if kind=='combo' else k,k)))
    for row,notes in zip(d['values'],d['footnotes']):
        require(len(row)==len(notes)==k)
        require(all(re.fullmatch(r'[0-9]{1,3}\.[0-9]',v) and 0<float(v)<=d['maximum'] for v in row))
        if kind=='stacked':require(sum(map(float,row))<=d['maximum']+.01)
        if kind=='share':require(d['maximum']==100 and abs(sum(map(float,row))-100)<=.051*k)
        require(all(re.fullmatch('[⁰¹²³⁴⁵⁶⁷⁸⁹˒]{0,7}',s)for s in notes))

def workbook(d):
    checked(d)
    table=[['Category',*d['names']]]+[[s,*row]for s,row in zip(d['categories'],d['values'])]
    x='{'+c.SHEET+'}'
    root=ET.Element(x+'worksheet',nsmap={None:c.SHEET})
    ET.SubElement(root,x+'dimension',ref='A1:'+chr(64+len(table[0]))+str(len(table)))
    body=ET.SubElement(root,x+'sheetData')
    for i,values in enumerate(table):
        row=ET.SubElement(body,x+'row',r=str(i+1))
        for j,v in enumerate(values):
            a=ET.SubElement(row,x+'c',r=chr(65+j)+str(i+1))
            if i and j:
                ET.SubElement(a,x+'v').text=v
            else:
                a.set('t','inlineStr')
                ET.SubElement(ET.SubElement(a,x+'is'),x+'t').text=v
    out=BytesIO()
    with ZipFile(BytesIO(c.package([]))) as src,ZipFile(out,'w',ZIP_DEFLATED)as dst:
        for key in src.namelist():
            dst.writestr(key,ET.tostring(root,encoding='utf-8') if key=='xl/worksheets/sheet1.xml' else src.read(key))
    return out.getvalue()

def text_style(pt):
    return parse_xml(f'<c:txPr xmlns:c="{c.C}" xmlns:a="{c.A}"><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{int(pt*100)}"><a:solidFill><a:srgbClr val="222222"/></a:solidFill><a:latin typeface="Arial"/></a:defRPr></a:pPr><a:endParaRPr lang="en-US"/></a:p></c:txPr>')

def xml(d):
    checked(d)
    ns={'c':c.C,'a':c.A}
    base=ET.fromstring(c.chart_xml(list(zip(d['categories'],[r[0]for r in d['values']]))))
    def get(elem,key):
        return elem.find('.//'+key,ns)
    cat=get(base,'c:catAx')
    val=get(base,'c:valAx')
    bars=get(base,'c:barChart')
    series=get(bars,'c:ser')
    bars.remove(series);bars.remove(get(bars,'c:dLbls'))
    get(bars,'c:gapWidth').set('val',str(d['gap']))
    for j,heading in enumerate(d['names']):
        r=deepcopy(series);col=chr(66+j)
        get(r,'c:idx').set('val',str(j));get(r,'c:order').set('val',str(j))
        get(r,'c:tx/c:strRef/c:f').text='Data!$'+col+'$1'
        get(r,'c:tx/c:strRef/c:strCache/c:pt/c:v').text=heading
        get(r,'a:srgbClr').set('val',d['colors'][j])
        f=get(r,'c:val/c:numRef/c:f');f.text=f.text.replace('$B','$'+col)
        get(r,'c:val/c:numRef/c:numCache/c:formatCode').text='0.0'
        for v,row in zip(r.findall('.//c:numCache/c:pt/c:v',ns),d['values']):v.text=row[j]
        labels=tag('dLbls')
        for i,row in enumerate(d['footnotes']):
            if not row[j]:continue
            item=tag('dLbl')
            item.extend([tag('idx',val=i),tag('numFmt',formatCode='"'+row[j]+'"0.0',sourceLinked=0),
                         text_style(6),tag('dLblPos',val='outEnd'),tag('showLegendKey',val=0),
                         tag('showVal',val=1),tag('showCatName',val=0),tag('showSerName',val=0),
                         tag('showPercent',val=0),tag('showBubbleSize',val=0)])
            labels.append(item)
        labels.extend([tag('numFmt',formatCode='0.0',sourceLinked=0),text_style(6.5),tag('dLblPos',val='outEnd'),
                       tag('showLegendKey',val=0),tag('showVal',val=1),tag('showCatName',val=0),tag('showSerName',val=0)])
        get(r,'c:cat').addprevious(labels)
        bars.insert(2+j,r)
    get(val,'c:scaling').extend([tag('max',val=d['maximum']),tag('min',val=0)])
    get(val,'c:numFmt').set('formatCode','0"%"')
    for ax in [cat,val]:
        get(ax,'c:tickLblPos').addprevious(tag('majorTickMark',val='none'))
        get(ax,'c:tickLblPos').addprevious(tag('minorTickMark',val='none'))
    val.remove(get(val,'c:majorGridlines'))
    for ax in [cat,val]:
        get(ax,'c:crossAx').addprevious(text_style(8))
    legend=tag('legend')
    legend.extend([tag('legendPos',val='t'),tag('layout'),tag('overlay',val=0),text_style(8)])
    get(base,'c:plotArea').addnext(legend)
    if d.get('kind') in ('stacked','share'):
        share=d['kind']=='share'
        get(bars,'c:grouping').set('val','percentStacked'if share else 'stacked')
        if share:
            base.find('c:chart',ns).remove(legend)
            get(val,'c:max').set('val','1')
            get(val,'c:numFmt').set('formatCode','0%')
        get(bars,'c:gapWidth').addnext(tag('overlap',val=100))
        for node in bars.findall('.//c:dLblPos',ns):node.set('val','ctr')
        for color,ser in zip(d['colors'],bars.findall('c:ser',ns)):
            rgb=bytes.fromhex(color)
            if sum(a*b for a,b in zip(rgb,(.299,.587,.114)))<132:
                get(ser,'c:dLbls/c:txPr/a:p/a:pPr/a:defRPr/a:solidFill/a:srgbClr').set('val','FFFFFF')
    if d.get('line_ids'):
        lines=tag('lineChart')
        lines.extend([tag('grouping',val='standard'),tag('varyColors',val=0)])
        palette=d['colors']
        for j,ser in enumerate(bars.findall('c:ser',ns)):
            if j not in d['line_ids']:continue
            props=get(ser,'c:spPr')
            props.clear()
            stroke=ET.SubElement(props,'{'+c.A+'}ln',w='22225')
            ET.SubElement(ET.SubElement(stroke,'{'+c.A+'}solidFill'),'{'+c.A+'}srgbClr',val=palette[j])
            ser.remove(get(ser,'c:invertIfNegative'))
            marker=tag('marker')
            marker.extend([tag('symbol',val='circle'),tag('size',val=4)])
            props.addnext(marker)
            get(ser,'c:dLblPos').set('val','t')
            ser.append(tag('smooth',val=0))
            lines.append(ser)
        lines.extend([tag('marker',val=1),tag('smooth',val=0),tag('axId',val=10),tag('axId',val=20)])
        bars.addnext(lines)
        if not bars.findall('c:ser',ns):bars.getparent().remove(bars)
    return ET.tostring(base,encoding='utf-8')

def insert(paragraph,info):
    box=Box(*info['bbox'])
    pkg=paragraph.part.package
    obj=Part(pkg.next_partname('/word/charts/chart%d.xml'),c.CHART,xml(info),pkg)
    book=Part(pkg.next_partname('/word/embeddings/ChartData%d.xlsx'),c.XLSX,workbook(info),pkg)
    if obj.relate_to(book,RT.PACKAGE)!='rId1':raise ValueError('chart relation')
    ref=paragraph.part.relate_to(obj,RT.CHART)
    idx=paragraph.part.next_id
    drawing=parse_xml(f"""<w:drawing xmlns:w="{c.BASE}wordprocessingml/2006/main" xmlns:wp="{c.WP}" xmlns:c="{c.C}" xmlns:a="{c.A}" xmlns:r="{c.REL}">
<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="251658248" behindDoc="0" locked="0" layoutInCell="0" allowOverlap="1">
<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="page"><wp:posOffset>{int(Pt(box.left))}</wp:posOffset></wp:positionH>
<wp:positionV relativeFrom="page"><wp:posOffset>{int(Pt(box.top))}</wp:posOffset></wp:positionV>
<wp:extent cx="{int(Pt(box.w))}" cy="{int(Pt(box.h))}"/><wp:wrapNone/>
<wp:docPr id="{idx}" name="Grouped chart {idx}" descr="原生分组柱形图，数值单位为百分点"/><wp:cNvGraphicFramePr/>
<a:graphic><a:graphicData uri="{c.C}"><c:chart r:id="{ref}"/></a:graphicData></a:graphic></wp:anchor></w:drawing>""")
    paragraph.add_run()._r.append(drawing)
