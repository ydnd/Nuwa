from unittest import TestCase
from tempfile import TemporaryDirectory
from pathlib import Path
from collections import Counter
from lxml import etree as ET
from docx.oxml.ns import qn
from docx import Document
from docx.shared import Pt
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import ImageReader
from PIL import Image
import numpy as np
import pypdfium2 as pdf

from paperword.tables import compact_axes,join_open_top
from paperword.calibrate import Quality,failed_sections
from paperword.model import Page,Token,Line,Box,Cell,Grid
from paperword.extract import render,crop_image
from paperword.writer import build
from paperword.refine import review_grid
from paperword.refit import squeeze
from paperword.engine import read_pages,Options

def grid(x,y):
    return Grid(x,y,{(i,j):Cell(i,j) for i in range(len(y)-1) for j in range(len(x)-1)})

class PhaseSix(TestCase):
    def test_join_requires_both_sides(self):
        a=grid([10,20,30],[0,10])
        b=grid([0,10,20,30,40],[10,20,30])
        lines=[dict(x0=x,width=.5,top=0,bottom=12) for x in (0,40)]
        self.assertEqual(len(join_open_top([a,b],lines[:1],0,0)),2)
        result=join_open_top([b,a],lines,0,0)
        self.assertEqual(len(result),1)
        self.assertEqual((b.rows,b.cols,len(b.cells)),(3,4,12))
        self.assertTrue(all(k==(c.row,c.col) for k,c in b.cells.items()))

    def test_remove_only_unused_axes(self):
        g=Grid([0,10,20,40],[0,5,20,40],{(0,0):Cell(0,0,2,3),
                (2,0):Cell(2,0,1,2),(2,2):Cell(2,2)})
        new=compact_axes(g)
        self.assertEqual((new.xs,new.ys),([0,20,40],[0,20,40]))
        self.assertEqual(new.cells[0,0].across,2)
        self.assertEqual(new.bounds(new.cells[1,1]),Box(20,20,40,40))

    def test_ocr_review_does_not_impute(self):
        p=Page(1,300,300)
        g=grid([5,50,90],[5,30,60,90,120])
        g.origin='raster'
        for i,row in enumerate([['名称','数 量'],['项目甲',''],['项目乙','I'],['项目丙','12']]):
            for j,t in enumerate(row):
                if t:
                    c=g.cells[i,j]
                    c.tokens=[Token(g.bounds(c),t,10)]
        review_grid(p,g)
        self.assertEqual([(r['row'],r['text']) for r in p.review],[(2,''),(3,'I')])
        self.assertEqual(g.cells[1,1].text,'')

    def test_recheck_neighbor_and_selected(self):
        old=Quality(1,.5,Counter('数量1'),.5)
        win=Quality(1,.4,old.chars,.4)
        loss=Quality(1,.3,Counter('数量'),.3)
        self.assertEqual(failed_sections({i:old for i in range(3)},{0:win,1:loss,2:loss},{0,1}),[1,2])

    def test_never_inherit_footer_reservation(self):
        b=Box(40,250,60,260)
        doc=build([Page(1,220,300,footer=Line(b,[Token(b,'1',10)])),Page(2,220,300)])
        self.assertGreater(doc.sections[0].footer_distance.pt,10)
        self.assertEqual(doc.sections[1].footer_distance.pt,0)

    def test_pdf_crop_matches_hidden_text_layer(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'line.pdf'
            canvas=Canvas(str(path),pagesize=(240.5,300.3))
            canvas.rect(44,201,40,40,fill=1)
            canvas.drawString(70,200,'Hello')
            canvas.save()
            with pdf.PdfDocument(path) as f:
                page=f[0]
                clip=Box(25.4,40.7,155,110.4)
                original=render(page,200)
                hidden=render(page,200,True)
                got=render(page,200,True,clip)
                np.testing.assert_array_equal(got,crop_image(hidden,clip,Page(1,*page.get_size())))
                np.testing.assert_array_equal(original,render(page,200))
                self.assertFalse(np.array_equal(hidden,original))

    def test_white_footer_overlay_and_real_graphic(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'footer.pdf'
            canvas=Canvas(str(path),pagesize=(300,400))
            for color in ['white','blue']:
                canvas.drawString(15,250,'Native body')
                canvas.drawImage(ImageReader(Image.new('RGB',(90,12),color)),105,7,90,12)
                canvas.drawString(140,8,'1 4')
                canvas.showPage()
            canvas.save()
            a,b=read_pages(path,Options(ocr='off'))
            self.assertIsNotNone(a.footer)
            self.assertFalse(a.pictures)
            self.assertEqual(len(b.pictures),1)

    def test_reflow_limits(self):
        d=Document()
        for i in (1,2):
            if i==2:
                d.add_section()
            d.add_paragraph('before').paragraph_format.space_before=Pt(20)
            d.add_table(1,1).cell(0,0).text='900.25'
            d.add_paragraph('after').paragraph_format.space_before=Pt(20)
        xml,amount=squeeze(d._element.xml.encode(),2,.5)
        self.assertEqual(amount,8.5)
        root=ET.fromstring(xml)
        self.assertEqual([x.get(qn('w:before')) for x in root.iter(qn('w:spacing'))],['400','400','400','230'])
        self.assertEqual([t.text for t in root.iter(qn('w:t'))],['before','900.25','after']*2)
