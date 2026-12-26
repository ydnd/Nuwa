from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
import cv2
import numpy as np
from paperword import Options
from paperword.model import Token,Page,Box,Line
from paperword.math15 import linear,matrix,discover,node
from paperword.audit import plain
from paperword.artwork15 import photo_paper,text_likely
from paperword.decimal15 import check
from paperword.edit import editable,apply_edits,layout,signature
from paperword.writer import build
from paperword.geometry import as_lines
from lxml import etree as et

def glyph(text,x,y=102,size=10):
    return Token(Box(x,y-size+2,x+size*.55,y+2),text,size,'CMMI10',baseline=y)

class Equations(unittest.TestCase):
    def test_combined_script(self):
        chars=[glyph('w',110),glyph('i',116,104.5,7),glyph('l',116,98,7),glyph('⊤',120,95.5,7)]
        root=linear(chars,102,10,[])[0]
        self.assertEqual(root.tag,qn('m:sSubSup'))
        self.assertEqual([''.join(t.text for t in child.iter(qn('m:t'))) for child in root],['w','i','l⊤'])

    def test_prose_with_equals(self):
        chars=[glyph(c,110+i*6) for i,c in enumerate('ofdatapointsandmorea=b')]
        pg=SimpleNamespace(rotation=0,cropbox=[0,0,450,680],lines=[],rects=[])
        p=Page(1,450,680,lines=as_lines(chars))
        discover(p,pg)
        self.assertFalse(p.regions)

    def test_real_xml_fraction_superscript(self):
        chars=[glyph('x',120),glyph('=',130),glyph('y',140,95),glyph('2',146,92,7),glyph('z',142,110)]
        p=Page(1,330,420,lines=as_lines(chars))
        pg=SimpleNamespace(rotation=0,cropbox=[0,0,330,420],lines=[dict(width=13,height=.2,x0=138,x1=151,top=99.5)],rects=[])
        discover(p,pg)
        d=build([p])
        for name in ('oMath','f','sSup'):
            self.assertEqual(len(list(d._element.iter(qn('m:'+name)))),1)
        self.assertIn('x=y2z',plain(d._element.body))
        self.assertFalse(list(editable(d)))
    def test_reject_stacked_ambiguous_formula(self):
        with self.assertRaises(ValueError):
            linear([glyph('x',143,95)],102,10,[(142,155,99)])
        with self.assertRaises(ValueError):
            linear([glyph('x',143),glyph('≤',160,77)],102,10,[])
    def test_matrix_and_unequal_columns(self):
        cells=[glyph(str(i),50+20*(i%2),90+i//2*14) for i in range(4)]
        m=matrix(cells,10)
        self.assertEqual(len(list(m.iter(qn('m:mr')))),2)
        self.assertEqual(len(list(m.iter(qn('m:m')))),1)
        with self.assertRaises(ValueError):matrix(cells[:-1],10)
    def test_no_double_mode(self):
        with self.assertRaises(ValueError):Options(formula_images=True,editable_math=True)
    def test_plain_not_math(self):
        pg=SimpleNamespace(rotation=0,cropbox=[0,0,550,700],lines=[],rects=[])
        p=Page(1,550,700,lines=as_lines([glyph(c,118+i*9) for i,c in enumerate('合计=100')]))
        discover(p,pg)
        self.assertFalse(p.regions)
        self.assertEqual(p.lines[0].text,'合计=100')

class Photo(unittest.TestCase):
    def test_background(self):
        a=np.full((600,450,3),41,np.uint8)
        cv2.fillConvexPoly(a,np.int32([[80,90],[375,64],[386,543],[61,540]]),(189,202,205))
        b,info=photo_paper(a)
        self.assertEqual(b.shape,a.shape)
        self.assertGreater(b[355,230,1],215)
        self.assertEqual(len(info['corners']),4)
    def test_flat_or_unreliable(self):
        for v in (0,160,254):self.assertIsNone(photo_paper(np.full((400,320,3),v,np.uint8)))
        self.assertFalse(text_likely(np.full((200,100),230,np.uint8)))
    def values(self,decision):
        frame=Page(1,200,320)
        tokens=[Token(Box(45,20*i,105,20*i+10),t,10,confidence=.96) for i,t in
                enumerate(['2.00','3.00','3,50','5.00','1.00','14.50' if decision else '14.20'])]
        ocr=Mock()
        ocr.read_cells.return_value=[('3.50',.45)]
        check(ocr,np.zeros((320,200,3),np.uint8),Box(0,0,200,320),tokens,frame)
        return frame,tokens
    def test_arithmetic(self):
        frame,t=self.values(True)
        self.assertEqual(t[2].text,'3.50')
        self.assertEqual(frame.review[0]['original'],'3,50')
        self.assertEqual(frame.review[0]['evidence'],'sum')
    def test_no_guessing(self):
        frame,t=self.values(False)
        self.assertEqual(t[2].text,'3,50')
        self.assertEqual(frame.review[0]['reason'],'decimal-review')

class Ledger(unittest.TestCase):
    def test_paths_must_be_distributed(self):
        from paperword.ledger15 import outlines
        curves=[dict(width=6,height=8,bottom=i*16) for i in range(7) for _ in range(18)]
        self.assertTrue(outlines(SimpleNamespace(curves=curves),500,700))
        self.assertFalse(outlines(SimpleNamespace(curves=curves[:18]*8),500,700))

    def test_require_balanced_columns(self):
        from paperword.ledger15 import ledger
        img=np.full((260,510,3),255,np.uint8)
        words=[]
        for x,t in zip([10,76,220,320,420],['Date','Details','Debit','Credit','Balance']):
            words.append(Token(Box(x,10,x+50,22),t,10))
        img[28:210:30,10:470]=0
        def run(amount):
            p=Page(1,510,260)
            rows=[]
            for i in range(6):
                y=33+i*30
                rows.append(Token(Box(421,y,465,y+12),f'{90-i}.00',10))
                if i:rows.append(Token(Box(225,y,257,y+12),amount,10))
            return ledger(img,Box(0,0,510,260),words+rows,p)
        self.assertIsNone(run('2.00'))
        self.assertEqual(run('1.00').origin,'ledger')

class Edit(unittest.TestCase):
    def test_spacing_result_survives_table_growth(self):
        from unittest.mock import patch
        import json
        a,b=Document(),Document()
        for d in (a,b):
            d.add_paragraph('数据').paragraph_format.space_before=Pt(24)
            d.add_table(1,1).cell(0,0).text='表格'
        with patch('paperword.edit.edited_growth',return_value=12), \
                patch('paperword.edit.recover_space',side_effect=lambda xml,*args:(xml,8.0)), \
                patch('paperword.flow15.reserves',return_value=6):
            result=layout(a,b,[1])
        self.assertEqual(result['body_space_pt'],{1:6})
        self.assertEqual(result['space_pt'],{1:8})
        json.dumps(result)

    def test_longer_body_change(self):
        a,b=Document(),Document()
        for doc in (a,b):
            p=doc.add_paragraph('正文资料')
            p.paragraph_format.line_spacing=Pt(12)
            other=doc.add_paragraph('后续内容')
            other.paragraph_format.space_before=Pt(52)
            other.paragraph_format.line_spacing=Pt(12)
        field=next(iter(editable(b)))[0]
        apply_edits(b,[dict(key=field['key'],before='正文资料',after='正文资料'*24)])
        sig=signature(b)
        result=layout(a,b,[1])
        self.assertIn(1,result['body_space_pt'])
        self.assertEqual(signature(b),sig)
        self.assertGreaterEqual(b.paragraphs[1].paragraph_format.space_before.pt,4)
