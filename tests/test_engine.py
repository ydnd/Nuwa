"""Offline tests, no Office or OCR model load required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from reportlab.pdfgen.canvas import Canvas

from paperword import convert, Options
from paperword.engine import page_numbers
from paperword.model import Box, Token, Page, Cell, Grid
from paperword.refine import review_grid
from paperword.tables import stitch, mark_header
from examples.sample import fixture


class Offline(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.src=self.root/"例子.pdf"
        self.out=self.root/"结果.docx"

    def simple(self):
        c=Canvas(str(self.src))
        for i in range(1,4):
            c.drawString(80,730,"Page "+str(i))
            c.showPage()
        c.save()

    def test_pages(self):
        self.assertEqual(page_numbers("2,1,2-4",4),[1,2,3,4])
        for bad in ["0","-1","4-2","2-6","1,","a",""]:
            with self.assertRaises(ValueError):
                page_numbers(bad,5)
        self.simple()
        rep=convert(self.src,self.out,options=Options(pages="1,3"))
        self.assertEqual([p["page"] for p in rep["pages"]],[1,3])
        doc=Document(self.out)
        self.assertEqual(len(doc.sections),2)
        text="".join(p.text for p in doc.paragraphs)
        self.assertIn("Page 3",text)
        self.assertNotIn("Page 2",text)

    def test_mixed_keep(self):
        fixture(self.src)
        with patch("paperword.ocr.LocalOCR.read",side_effect=AssertionError("unexpected OCR")):
            rep=convert(self.src,self.out,options=Options(images="keep"))
        p=rep["pages"][0]
        self.assertEqual(p["mode"],"mixed")
        self.assertEqual(len(p["images"]),3)
        doc=Document(self.out)
        self.assertEqual(len(doc.tables),1)
        self.assertEqual(len(doc.tables[0].cell(1,1)._tc.xpath(".//w:drawing")),1)
        self.assertEqual(len(doc._element.xpath(".//wp:anchor")),2)
        self.assertEqual("".join(p.text for p in doc.paragraphs).count("采购明细核对单"),1)

    def test_image_fallback(self):
        self.simple()
        with patch("paperword.ocr.LocalOCR.recognize",side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                convert(self.src,self.out,options=Options(ocr="always"))
            self.assertFalse(self.out.exists())
        fixture(self.src)
        with patch("paperword.ocr.LocalOCR.recognize",side_effect=RuntimeError("unavailable")):
            page=convert(self.src,self.out)["pages"][0]
            self.assertTrue(any("不可用" in w for w in page["warnings"]))
            self.assertEqual(len(page["images"]),3)

    def test_page_sized_picture_with_sparse_labels(self):
        from PIL import Image
        from reportlab.lib.utils import ImageReader
        c=Canvas(str(self.src),pagesize=(300,400))
        c.drawImage(ImageReader(Image.new("RGB",(90,120),(51,111,120))),0,0,300,400)
        c.save()
        def sparse(img,box,*args):
            return img,box,[Token(Box(80,90,100,100),"label",10,confidence=.9)],{}
        with patch("paperword.ocr.LocalOCR.recognize",side_effect=sparse):
            page=convert(self.src,self.out)["pages"][0]
            self.assertEqual(page["mode"],"image-only")
            self.assertEqual(len(page["images"]),1)
            self.assertNotIn("label",Document(self.out)._element.xml)

    def test_invisible_ocr_layer(self):
        from reportlab.lib.utils import ImageReader
        import pypdfium2 as pdf
        fixture(self.src)
        with pdf.PdfDocument(self.src) as f:
            pg=f[0]
            bm=pg.render(scale=1)
            img=ImageReader(bm.to_pil().copy())
            bm.close()
            pg.close()
        c=Canvas(str(self.src),pagesize=(595,842))
        c.drawImage(img,0,0,595,842)
        t=c.beginText(50,520)
        t.setTextRenderMode(3)
        t.textLine("Incorrect duplicate OCR layer")
        c.drawText(t)
        c.save()
        page=convert(self.src,self.out,options=Options(ocr="off"))["pages"][0]
        self.assertEqual(page["mode"],"image-only")
        self.assertTrue(any("隐形" in w for w in page["warnings"]))
        self.assertNotIn("Incorrect",Document(self.out)._element.xml)

    def test_files(self):
        self.simple()
        original=self.src.read_bytes()
        self.out.write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):
            convert(self.src,self.out)
        with self.assertRaises(ValueError):
            convert(self.src,self.src,overwrite=True)
        self.assertEqual(self.src.read_bytes(),original)
        self.assertEqual(self.out.read_bytes(),b"untouched")
        with self.assertRaises(ValueError):
            convert(self.src,self.out,report=self.out,overwrite=True)
        with patch("paperword.writer.build",side_effect=ValueError("invalid")):
            with self.assertRaises(ValueError):
                convert(self.src,self.out,overwrite=True)
        self.assertEqual(self.out.read_bytes(),b"untouched")

    def test_arithmetic(self):
        g=Grid([0,40,80,120],[0,15,30],{},"raster")
        for i,row in enumerate([["数量","单价","合计"],["3","20","600"]]):
            for j,v in enumerate(row):
                c=g.cells[i,j]=Cell(i,j)
                c.tokens=[Token(g.bounds(c),v,10)]
        page=Page(1,240,340)
        review_grid(page,g)
        self.assertEqual(page.review[0]["reason"],"amount-mismatch")
        self.assertEqual(g.cells[1,2].text,"600")

    def test_guarded_join(self):
        def make(n,top,values):
            g=Grid([20,80,160],[top,top+20,top+40],{})
            for i,v in enumerate(values):
                for j,s in enumerate((v,"item")):
                    c=g.cells[i,j]=Cell(i,j)
                    c.tokens=[Token(g.bounds(c),s,10)]
            return Page(n,200,300,tables=[g])
        first=make(1,230,["number","2"])
        first.tables[0].repeat=1
        other=make(2,30,["5","6"])
        stitch([first,other])
        self.assertFalse(other.absorbed)
        next_page=make(2,30,["3","4"])
        stitch([first,next_page])
        self.assertEqual(first.tables[0].rows,4)
        self.assertTrue(next_page.absorbed)

    def test_continuation_is_not_a_repeating_header(self):
        g=Grid([0,40,80,120],[0,100,130],{})
        for row in range(2):
            for col in range(3):
                g.cells[row,col]=Cell(row,col)
        c=g.cells[0,1]
        c.tokens=[Token(g.bounds(c),"项目实施方案的详细说明",10)]
        mark_header(g)
        self.assertEqual(g.repeat,0)


if __name__=="__main__":
    unittest.main()
