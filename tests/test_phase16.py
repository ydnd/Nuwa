import unittest
from types import SimpleNamespace
from docx import Document
from docx.enum.section import WD_SECTION
from docx.shared import Pt
from docx.oxml.ns import qn
from lxml import etree as ET
import numpy as np
import cv2
from paperword.scanmath16 import parse,agree,tensor
from paperword.vision16 import graphic
from paperword.artwork15 import photo_paper
from paperword.edit import signature
from paperword.fit16 import tighten

class MathOCR(unittest.TestCase):
    def test_real_shapes(self):
        el=ET.fromstring(parse(r'a _ { i } ^ { 2 } = \frac { x } { \sqrt { y } }',11))
        for key in ('oMath','sSubSup','f','rad','num','den','sup','sub'):
            self.assertEqual(len(list(el.iter(qn('m:'+key)))),1)
    def test_unknown_syntax_is_not_dropped(self):
        for tex in [r'a=\begin{align}',r'z=\frac{2}',r'q=\sqrt[3]{4}',r'x^y^z=1',r'x={y',r'x=y}',r'x=\mathrm{}']:
            with self.subTest(tex=tex),self.assertRaises(ValueError):parse(tex,11)
    def test_consistency_not_confidence_alone(self):
        seq=iter(['a=1','a=2','a=3','a=4'])
        fake=SimpleNamespace(read=lambda a:(next(seq),.999,.99))
        crop=np.zeros((42,180),np.uint8)
        self.assertIsNone(agree(crop,11,fake))
        seq=iter(['a=1','a=2','a=1'])
        self.assertEqual(agree(crop,11,fake)[1],'a=1')
    def test_low_scores(self):
        fake=SimpleNamespace(read=lambda a:('x=y',.96,.14))
        self.assertIsNone(agree(np.zeros((48,100),np.uint8),12,fake))
    def test_blank(self):
        with self.assertRaises(ValueError):tensor(np.full((45,82),255,np.uint8))
    def test_padded_tensor(self):
        a=np.full((221,1240),255,np.uint8)
        cv2.putText(a,'x=y',(4,150),0,3,0,3)
        d=tensor(a)
        self.assertEqual(d.dtype,np.float32)
        self.assertTrue(all(x%32==0 for x in d.shape[-2:]))
class Camera(unittest.TestCase):
    def test_warm_page_needs_text(self):
        from paperword.book16 import flatten
        background=np.full((900,650,3),(161,192,216),np.uint8)
        self.assertIsNone(flatten(background))
        for row in range(28):
            cv2.putText(background,'Paper and ink for an OCR image with more words', (82,62+row*29),0,.49,(46,50,60),1)
        corrected,rec=flatten(background)
        self.assertEqual(rec['type'],'photo-book')
        self.assertGreaterEqual(rec['baselines'],7)
        self.assertEqual(corrected.shape,background.shape)

    def test_warm_surface(self):
        a=np.full((740,520,3),(115,164,207),np.uint8)
        cv2.fillConvexPoly(a,np.int32([[44,95],[421,60],[487,649],[58,702]]),(211,211,211))
        b,r=photo_paper(a)
        self.assertEqual(r['method'],'colour')
        self.assertEqual(b.shape,a.shape)
    def test_open_edge(self):
        a=np.full((740,520,3),(115,164,207),np.uint8)
        a[40:705,10:]=208
        self.assertIsNone(photo_paper(a))
    def test_bars_not_grids(self):
        a=np.full((330,630,3),255,np.uint8)
        for i in range(5):cv2.rectangle(a,(50+i*120,145-i*16),(90+i*120,300),(55,121,240),-1)
        self.assertEqual(graphic(a),'bar-chart')
        for x in (4,180,340,628):cv2.line(a,(x,0),(x,329),(0,0,0),2)
        for y in (5,159,309):cv2.line(a,(0,y),(629,y),(0,0,0),2)
        self.assertIsNone(graphic(a))
    def test_text_region(self):
        a=np.full((250,720,3),255,np.uint8)
        for i in range(5):cv2.putText(a,'An actual line of text', (15,40+i*43),0,1,(190,60,20),2)
        self.assertIsNone(graphic(a))

class LongEdit(unittest.TestCase):
    def test_isolated_sections(self):
        d=Document()
        paras=[]
        for i in range(3):
            if i:d.add_section(WD_SECTION.NEW_PAGE)
            p=d.add_paragraph()
            run=p.add_run('保持文档结构与字号')
            run.font.size=Pt(10)
            p.paragraph_format.line_spacing=Pt(15)
            paras.append(p)
        before=signature(d)
        self.assertEqual(list(tighten(d,[2])),[2])
        self.assertEqual(signature(d),before)
        self.assertEqual([p.paragraph_format.line_spacing.pt for p in paras],[15,14.1,15])
    def test_dense_spacing(self):
        d=Document()
        p=d.add_paragraph()
        p.add_run('不可再缩小').font.size=Pt(11)
        p.paragraph_format.line_spacing=Pt(12)
        self.assertFalse(tighten(d,[1]))
