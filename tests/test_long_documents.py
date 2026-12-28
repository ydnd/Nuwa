from types import SimpleNamespace as NS
from unittest import TestCase
from io import BytesIO
from zipfile import ZipFile
import copy
from lxml import etree as ET
from docx import Document
from docx.oxml.ns import qn
from paperword import long_layout as layout, cluster_writer as charts, chart_series
from paperword.model import Box,Token,Grid,Cell,Page
from paperword.math_syntax import fallback
from paperword.writer import build
from paperword.native_chart import C,SHEET


def grid(x,y,m=3,n=3):
    cells={}
    for r in range(n):
        for j in range(m):
            a=x+j*20;b=y+r*11
            cells[r,j]=Cell(r,j,tokens=[Token(Box(a+2,b+1,a+7,b+9),str(j),8,'Arial')])
    return Grid([x+j*20 for j in range(m+1)],[y+r*11 for r in range(n+1)],cells)


class PagePlacement(TestCase):
    def test_parallel_instances_remain_native(self):
        page=Page(1,600,800,tables=[grid(x,y)for y in [85,220]for x in [80,330]])
        self.assertEqual(len(layout.pair_map(page)),4)
        doc=build([page])
        self.assertEqual(len(doc._element.xpath('.//w:tbl//w:tbl')),4)
        self.assertEqual(len(doc._element.xpath('.//w:t')),36)
        page.tables[1].continued=1
        self.assertFalse(layout.pair_map(page))
        page.tables[1]=grid(110,85)
        self.assertFalse(layout.pair_map(page))

    def test_cut_only_well_supported_numeric_spans(self):
        def merged():
            g=grid(10,100,m=6,n=34)
            ids=[(i,j)for i in range(5,8)for j in range(1,5)]
            tokens=[g.cells.pop(idx).tokens[0]for idx in ids]
            g.cells[5,1]=Cell(5,1,down=3,across=4,tokens=tokens)
            return g,tokens
        g,ts=merged()
        self.assertEqual(layout.split_values(g),12)
        self.assertEqual(len(g.cells),34*6)
        self.assertTrue(all(g.cells[5+i//4,1+i%4].tokens==[t]for i,t in enumerate(ts)))
        for option in ['cross','text','nested']:
            g,ts=merged()
            if option=='cross':ts[0].box=Box(40,155,54,162)
            if option=='text':ts[1].text='Total'
            if option=='nested':g.cells[5,1].nested=grid(0,0)
            self.assertEqual(layout.split_values(g),0)

class Plots(TestCase):
    def data(self,kind):
        return dict(bbox=[30,40,415,302],colors=['0066AF','234567'],categories=['A','B','C'],names=['S1','S2'],
            maximum=100,gap=80,values=[['10.0','15.0'],['12.0','21.0'],['25.0','24.0']],
            footnotes=[['','']for i in range(3)],kind=kind,line_ids={'lines':[0,1],'combo':[1],'stacked':[]}[kind])

    def test_series_types_preserve_linked_ranges(self):
        for kind,expected in [('lines',2),('stacked',0),('combo',1)]:
            d=self.data(kind)
            root=ET.fromstring(charts.xml(d))
            ns={'c':C}
            self.assertEqual(len(root.xpath('//c:lineChart/c:ser',namespaces=ns)),expected)
            self.assertEqual(root.xpath('//c:ser/c:val/c:numRef/c:f/text()',namespaces=ns),
                             ['Data!$B$2:$B$4','Data!$C$2:$C$4'])
            self.assertEqual(root.xpath('//c:ser/c:val/c:numRef/c:numCache/c:pt/c:v/text()',namespaces=ns),
                             ['10.0','12.0','25.0','15.0','21.0','24.0'])
            with ZipFile(BytesIO(charts.workbook(d))) as z:
                root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
                self.assertEqual(root.xpath('//x:c[@r="C2"]/x:v/text()',namespaces={'x':SHEET}),['15.0'])

    def test_reject_invalid_axis_or_series(self):
        for k,v in [('line_ids',[0]),('categories',['=1','A','B']),('names',['x']),('kind','pie')]:
            d=self.data('combo');d[k]=v
            with self.assertRaises(ValueError):charts.xml(d)
        d=self.data('stacked');d['values'][1]=['90.0','25.0']
        with self.assertRaises(ValueError):charts.workbook(d)
        self.assertIsNone(chart_series.parse_chart(NS(rotation=90)))

class ScriptOwnership(TestCase):
    def test_separate_upper_and_lower_limits(self):
        def token(x,c,font='CMMI10',y=50,s=10):
            return Token(Box(x,y-s,x+5,y),c,s,font,baseline=y)
        items=[token(1,'x'),token(9,'=','CMR10')]
        for dx in (0,50):
            op=token(dx+19,'(cid:88)','CMEX10',40)
            op.box=Box(dx+19,31,dx+36,51)
            items.extend([op,token(dx+25,'T','CMMI7',38,7),token(dx+20,'t','CMMI7',62,7),
                          token(dx+25,'=','CMR7',62,7),token(dx+30,'1','CMR7',62,7),
                          token(dx+40,'a')])
            if not dx:items.append(token(dx+47,'≤','CMSY10'))
        tree=ET.fromstring(fallback(items,50,10,[]))
        self.assertEqual(len(list(tree.iter(qn('m:nary')))),2)
        with self.assertRaises(ValueError):
            fallback([t for t in items if not (t.text=='T' and t.box.left>50)],50,10,[])
