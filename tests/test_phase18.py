import unittest
from types import SimpleNamespace
from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
from docx.enum.table import WD_ROW_HEIGHT_RULE
from lxml import etree as ET
import numpy as np
import cv2

from paperword.model import Page,Box,Token
from paperword.audit import groups
from paperword.fit18 import isolated,multi_table,spacing
from paperword.scanmath16 import parse
from paperword.camera18 import sheet,tilted
from paperword.reread18 import traces,supplement

class Math18(unittest.TestCase):
    def test_chapter_equation_safety(self):
        from paperword.scanmath16 import agree
        image=np.full((32,170),255,np.uint8)
        image[9:24,12:154]=0
        for eq in [r'x=\rho_0',r'y=E_{\mathrm{Ibar}}',r'x=a-E_{long}-E_{long}']:
            fake=SimpleNamespace(read=lambda im:(eq,.99,.95))
            self.assertIsNone(agree(image,11,fake,True))
        fake=SimpleNamespace(read=lambda im:(r'\varepsilon=E_{\mathrm{1a}}',.99,.9))
        self.assertIsNotNone(agree(image,11,fake,True))

    def test_chapter_label(self):
        from paperword.hanmath18 import chapter
        from paperword.model import Line
        page=Page(1,550,700)
        image=np.full((700,550),255,np.uint8)
        for i in range(6):
            box=Box(60,65+i*20,492,78+i*20)
            page.lines.append(Line(box,[Token(box,'用中文书页估计章节宽度',11)]))
        a=Token(Box(223,201,319,213),'式',11)
        b=Token(Box(457,201,492,213),'(12.3)',11)
        page.lines.append(Line(a.box.union(b.box),[a,b]))
        image[202:212,228:234]=0
        image[205:208:2,252:260]=0
        image[203:213,310:315]=0
        image[202:212,471:490]=0
        row,=list(chapter(page,image))
        self.assertEqual(row[2],'(12.3)')
        self.assertLess(row[1].right,b.box.left)
        image[205:208,252:260]=255
        self.assertFalse(list(chapter(page,image)))

    def test_fraction_sum(self):
        node=ET.fromstring(parse(r'a=\frac{x}{\sum_{k=1}^{T_x}\exp(e_{ik})}',12))
        nary=node.find('.//'+qn('m:den')+'//'+qn('m:nary'))
        self.assertIsNotNone(nary)
        self.assertEqual(''.join(nary.find(qn('m:sub')).itertext()),'k=1')
        self.assertEqual(''.join(nary.find(qn('m:sup')).itertext()),'Tx')
        self.assertEqual(''.join(nary.find(qn('m:e')).itertext()),'exp(eik)')
    def test_incomplete(self):
        for eq in [r'p=\prod_{i=0}a_i',r'p=\sum^j a',r'q=\sum_{i=1}^n',r'x=\mathbf{xy}']:
            with self.assertRaises(ValueError):parse(eq,11)
    def test_scope(self):
        node=ET.fromstring(parse(r'p=\prod_{i=0}^T(x_i+z)+b',11))
        nary=node.find(qn('m:nary'))
        self.assertEqual(''.join(nary.find(qn('m:e')).itertext()),'(xi+z)')
        self.assertEqual(nary.find('.//'+qn('m:chr')).get(qn('m:val')),'∏')
    def test_bold(self):
        self.assertEqual(parse(r'x={\bf y}',11),parse(r'x=\mathbf{y}',11))
        self.assertNotEqual(parse(r'x=y',11),parse(r'x=\mathbf{y}',11))

class Geometry18(unittest.TestCase):
    def test_three_columns_below_title(self):
        from paperword.reread18 import photo_columns
        from paperword.columns import column_groups
        from paperword.model import Line
        def word(x,y,w=147):
            return Token(Box(x,y,x+w,y+21),'这是一行中文正文',10)
        page=Page(1,640,840)
        title=word(30,60,195)
        page.lines=[Line(title.box,[title])]
        for i in range(10):
            row=[word(x,135+14*i-j) for j,x in enumerate([25,182,346])]
            page.lines.append(Line(row[0].box.union(row[-1].box),row))
        layout=photo_columns(page)
        self.assertEqual(layout['first'],1)
        self.assertEqual([len(g) for g in column_groups(page,layout)],[10]*3)
        page.lines[5].tokens.append(word(156,193,55))
        self.assertIsNone(photo_columns(page))

    def test_colour_plate_skips_chinese(self):
        from paperword.reread18 import lower_illustration
        from paperword.model import Line
        page=Page(1,640,840)
        art=np.full((840,640,3),230,np.uint8)
        art[380:680,45:388]=(40,190,35)
        art[415:640,115:311]=(25,30,170)
        a=Token(Box(10,120,180,140),'标题',14)
        b=Token(Box(115,480,272,510),'此处是正文',12)
        page.lines=[Line(t.box,[t]) for t in (a,b)]
        def apply():
            lower_illustration(page,{'end':1},art,lambda x:b'image')
        apply()
        self.assertFalse(page.pictures)
        self.assertEqual(len(page.lines),2)
        b.text='PLATE'
        apply()
        self.assertEqual(len(page.pictures),1)
        self.assertEqual(len(page.lines),1)

    def test_blank(self):
        im=np.full((640,500,3),220,np.uint8)
        self.assertIsNone(tilted(im,im))
        self.assertIsNone(sheet(im,im))
    def test_grass(self):
        im=np.full((640,500,3),(25,123,44),np.uint8)
        cv2.fillConvexPoly(im,np.int32([[70,65],[402,84],[455,571],[42,590]]),(230,231,230))
        img,meta=sheet(im,im)
        self.assertEqual(img.shape,im.shape)
        self.assertGreater(int(img[320,260].min()),210)
        self.assertEqual(meta['method'],'curved-sheet')
    def test_recover(self):
        im=np.full((860,640,3),255,np.uint8)
        b=Box(0,0,640,860)
        words=[]
        for y in [120,162,204,246,288]:
            for x in range(70,470,20):
                cv2.rectangle(im,(x,y),(x+14,y+14),(0,0,0),2)
            if y!=204:words.append(Token(Box(65,y-1,465,y+16),'测试识别'*5,16))
        items=list(traces(im,b,words))
        self.assertEqual(len(items),1)
        pg=Page(1,640,860)
        mock=SimpleNamespace(read_cells=lambda cells:[('这是补充的一行文字',.97)]*len(cells))
        for _ in range(2):supplement(mock,im,b,words,pg)
        self.assertEqual(len(pg.review),1)
        self.assertEqual(len(words),5)

class Stable18(unittest.TestCase):
    def page(self):
        doc=Document()
        p=doc.add_paragraph('标题')
        p.paragraph_format.space_before=Pt(72)
        for _ in range(2):
            t=doc.add_table(rows=4,cols=2)
            for r in t.rows:
                r.height=Pt(24)
                r.height_rule=WD_ROW_HEIGHT_RULE.AT_LEAST
                r.cells[0].text='正文'
        return doc
    def test_no_fixed_heights(self):
        doc=self.page()
        self.assertGreater(multi_table(next(iter(groups(doc)))),0)
        self.assertGreaterEqual(doc.paragraphs[0].paragraph_format.space_before.pt,42)
        self.assertTrue(all(r.height_rule==WD_ROW_HEIGHT_RULE.AT_LEAST for t in doc.tables for r in t.rows))
    def test_positioned_text(self):
        from docx.oxml import OxmlElement
        doc=self.page()
        doc.paragraphs[0]._p.get_or_add_pPr().append(OxmlElement('w:framePr'))
        self.assertEqual(multi_table(next(iter(groups(doc)))),0)
    def test_select(self):
        from paperword.fit18 import clone
        original=self.page()
        original.add_section()
        original.add_paragraph('尾页')
        trial=clone(original)
        trial.paragraphs[0].paragraph_format.space_before=Pt(45)
        trial.paragraphs[-1].paragraph_format.space_before=Pt(18)
        isolated(trial,original,{1})
        self.assertEqual(trial.paragraphs[0].paragraph_format.space_before.pt,45)
        self.assertIsNone(trial.paragraphs[-1].paragraph_format.space_before)
    def test_local_space(self):
        d=self.page()
        d.add_paragraph('附注').paragraph_format.space_before=Pt(14)
        self.assertEqual(spacing(next(iter(groups(d))),3),6)
        self.assertAlmostEqual(d.paragraphs[-1].paragraph_format.space_before.pt,8)
