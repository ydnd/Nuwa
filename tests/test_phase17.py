import unittest
from types import SimpleNamespace
import numpy as np
import cv2
from lxml import etree as ET
from docx.oxml.ns import qn
from pdfminer.pdfinterp import PDFContentParser
from pdfminer.pdftypes import PDFStream
from pdfminer.psparser import PSEOF
from paperword.model import Page,Box,Token,Line
from paperword.content17 import Content
from paperword.scanmath16 import parse,equals_ink,candidates,protect_math
from paperword.strips17 import level,recover
from paperword.writer import build

class QuickTokens(unittest.TestCase):
    @staticmethod
    def tokens(cls,value):
        p=cls([PDFStream({},value)])
        items=[]
        while True:
            try:
                pos,x=p.nextobject()
                items.append((pos,type(x),repr(x)))
            except PSEOF:return items

    def test_stock_parser_equivalence(self):
        for stream in [b'q -31 -.77 1. 15.12 +22 7.00 -0.21 cm /ABC9 Tf (abc) Tj Q',
            b'BT /Times-Roman 10 Tf [<4142> 20 (a) -2 (x\\(y\\))] TJ ET',
            b'BT /F1 10 Tf 0 0 Td <010203ff> Tj (ab(cd)) Tj ET',
            b'<< /K true /Value false /N 18 >> BDC 0.1 3.5 m 5 -0.2 l S EMC',
            b'q % comment \n /A#20Name /A_B /CS0 33.234 9 13 re f* Q',
            b'1 2 m 9 0 l S '*700+b'0 10 -2 1.003 555 cm']:
            with self.subTest(stream=stream[:28]):
                self.assertEqual(self.tokens(PDFContentParser,stream),self.tokens(Content,stream))

class EquationTests(unittest.TestCase):
    def test_escaped_braces_and_nested_subscripts(self):
        x=ET.fromstring(parse(r'c=q(\{h_1,\cdots,h_{T_x}\})',10))
        self.assertEqual(len(list(x.iter(qn('m:sSub')))),3)
        self.assertIn('{',''.join(x.itertext()))
        for text in (r'a=\{1',r'a=(b]',r'a=\badop{x}'):
            with self.assertRaises(ValueError):parse(text,10)

    def page(self):
        gray=np.full((800,600),255,np.uint8)
        a=Box(235,196,362,207)
        line=Line(a,[Token(a,'a ? b',11)])
        cv2.putText(gray,'a',(238,206),0,.55,0,1)
        cv2.putText(gray,'b',(348,206),0,.55,0,1)
        gray[199,298:305]=0
        gray[201,298:305]=0
        return Page(1,600,800,mode='scan',lines=[line]),gray

    def test_locate_when_equals_lost(self):
        p,a=self.page()
        self.assertTrue(equals_ink(a,1))
        self.assertEqual(len(list(candidates(p,a))),1)
        a[201,298:305]=255
        self.assertFalse(list(candidates(p,a)))

    def test_no_invoice(self):
        p,a=self.page()
        p.lines[0].tokens[0].text='TOTAL = 5'
        self.assertFalse(list(candidates(p,a)))

    def test_do_not_replace_collision(self):
        p,a=self.page()
        rows,b,label,crop=next(candidates(p,a))
        p.lines.append(Line(b,[Token(b,'extra',10)]))
        self.assertFalse(protect_math(p,cv2.cvtColor(a,cv2.COLOR_GRAY2BGR),b,rows,'(1)'))
        self.assertEqual(len(p.lines),2)

class LabelsAndPhoto(unittest.TestCase):
    def test_native_text_box(self):
        b=Box(88,100,116,111)
        p=Page(1,600,800,labels=[Line(b,[Token(b,'Chart',10)])])
        doc=build([p])
        self.assertEqual([x.text for x in doc._element.xpath('//w:txbxContent//w:t')],['Chart'])
        self.assertEqual(len(doc._element.xpath('//w:t')),1)

    def test_blank(self):
        a=np.full((1200,900,3),255,np.uint8)
        np.testing.assert_array_equal(a,level(a))
        recover(None,a,Box(0,0,600,800),[],Page(1,600,800))

    def test_strip_recovery_and_dedup(self):
        a=np.full((800,600,3),255,np.uint8)
        words=[]
        for y in range(100,601,25):
            a[y:y+13,90:510:3]=0
            b=Box(80,y-3,520,y+16)
            if y!=300:words.append(Token(b,'other text in document',11))
        pg=Page(1,600,800)
        mock=SimpleNamespace(read_cells=lambda crops:[('one recovered line',.97)]*len(crops))
        for _ in range(2):recover(mock,a,Box(0,0,600,800),words,pg)
        self.assertEqual(sum(t.text=='one recovered line' for t in words),1)
        self.assertEqual(len(pg.review),1)
