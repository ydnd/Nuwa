from io import BytesIO
from types import SimpleNamespace as NS
from zipfile import ZipFile
from unittest import TestCase
from unittest.mock import patch
from lxml import etree as ET
from docx import Document
from docx.oxml.ns import qn
from paperword import baseline_tracks,cluster_chart,cluster_writer,math_syntax
from paperword.model import Token, Box
from paperword.engine import Options
from paperword.native_chart import C,SHEET
from paperword.writer import styled

def graph():
    return dict(bbox=[60,110,460,320],names=['Group 1','Group 2'],
                colors=['245566','002255'],categories=['East','Central','West'],
                values=[['10.2','7.5'],['13.0','8.3'],['11.9','9.2']],
                footnotes=[['',''],['¹',''],['','']],maximum=20,gap=90)

class ChartTests(TestCase):
    def test_cache_and_sheet(self):
        d=graph();doc=Document()
        for i in range(2):cluster_writer.insert(doc.add_paragraph(),d)
        f=BytesIO();doc.save(f)
        with ZipFile(f)as z:
            for i in (1,2):
                xml=ET.fromstring(z.read(f'word/charts/chart{i}.xml'))
                series=xml.findall('.//{'+C+'}ser')
                self.assertEqual(len(series),2)
                vals=series[1].xpath('.//c:numCache/c:pt/c:v/text()',namespaces={'c':C})
                self.assertEqual(vals,['7.5','8.3','9.2'])
                with ZipFile(BytesIO(z.read(f'word/embeddings/ChartData{i}.xlsx')))as wb:
                    sheet=ET.fromstring(wb.read('xl/worksheets/sheet1.xml'))
                    self.assertFalse(sheet.xpath('//*[local-name()="f"]'))
                    self.assertEqual(sheet.xpath('//x:c[@r="C3"]/x:v/text()',namespaces={'x':SHEET}),['8.3'])
        self.assertFalse(Options().inplace_charts)
        self.assertEqual(len(doc._element.xpath('.//wp:anchor')),2)
        self.assertEqual(len(doc.sections),1)

    def test_fail_closed(self):
        for value in ('=5+1','NaN','21.0','1,23','<5.0',''):
            d=graph();d['values'][1][1]=value
            with self.assertRaises(ValueError):cluster_writer.xml(d)
        d=graph();d['names'][0]='=2+3'
        with self.assertRaises(ValueError):cluster_writer.workbook(d)
        d=graph();d['values'][1].pop()
        with self.assertRaises(ValueError):cluster_writer.workbook(d)

    def test_no_partial_assignment(self):
        fake=NS(rotation=0,cropbox=(0,0,600,800),rects=[dict(width=8,height=18,fill=True)]*16,
                extract_words=lambda:[],lines=[dict(width=300,height=0)]*2)
        with patch.object(cluster_chart,'region',return_value=graph()):
            self.assertIsNone(cluster_chart.extract(fake))

class TextTests(TestCase):
    def test_common_baseline(self):
        glyphs=[];faces={}
        for i,ch in enumerate('{account}@domain.test'):
            top=87 if ch in '{}' else 80
            tok=Token(Box(6*i,top,6*i+6,top+10),ch,10,'CMSY10'if top==87 else 'NimbusMonL')
            faces[6*i,top]=dict(matrix=(1,0,0,1,0,712),fontname='CMSY10'if top==87 else 'NimbusMonL-Regu')
            glyphs.append(tok)
        baseline_tracks.reconcile(glyphs,faces,800)
        self.assertTrue(all(t.box.top==80 and t.measured_advance==6 for t in glyphs))
        self.assertEqual(''.join(t.text for t in glyphs),'{account}@domain.test')
        run=Document().add_paragraph().add_run('1')
        styled(run,Token(Box(1,2,3,4),'1',8,rise=8),8)
        self.assertEqual(run._r.rPr.find(qn('w:position')).get(qn('w:val')),'8')

    def test_delimiters(self):
        def t(s,x,y=42):
            return Token(Box(x,32,x+6,42),s,10,'CMEX10',baseline=y)
        self.assertEqual([v.text for v in math_syntax.delimiters([t('(cid:2)',2),t('(cid:3)',40)],50,10)],['[',']'])
        for group in [[t('(cid:2)',2)],[t('(cid:2)',2),t('(cid:1)',40)],
                      [t('(cid:2)',2),t('(cid:3)',40,44)]]:
            with self.assertRaises(ValueError):math_syntax.delimiters(group,50,10)

    def test_bold_italic_preserves_symbol(self):
        t=Token(Box(0,0,5,10),'θ',10,'CMMIB10',baseline=10)
        obj=math_syntax.glyph(math_syntax.decode(t),10)
        self.assertEqual(obj.find('.//'+qn('m:sty')).get(qn('m:val')),'bi')
        self.assertEqual(obj.find(qn('m:t')).text,'θ')
        with patch.object(math_syntax,'extended_families',return_value=False):
            with self.assertRaises(ValueError):math_syntax.decode(t)
