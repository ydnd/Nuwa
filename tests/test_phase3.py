"""Offline regressions for third-stage decisions and OOXML integrity."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

import numpy as np
from docx import Document
from reportlab.pdfgen.canvas import Canvas

from paperword import Options,convert
from paperword.calibrate import Quality,better,calibrate,ink_error
from paperword.model import Page
from paperword.ocr import LocalOCR
from paperword.word import Printout


def score(error,count=1,text="招标项目2026"):
    return Quality(count,error,Counter(text))


class Selection(TestCase):
    def test_no_text_loss_or_new_page(self):
        self.assertFalse(better(score(.2),score(.1,2)))
        self.assertFalse(better(score(.2),score(.01,text="招标项目206")))
        self.assertFalse(better(score(.2),score(.01,text="招标项目2028")))
        self.assertFalse(better(score(.2),score(.2)))
        self.assertTrue(better(score(.4,2),score(.39)))

    def test_only_improved_pages_and_verified_result(self):
        pages=[Page(i,100,100) for i in [1,2]]
        base={1:score(.4),2:score(.2)}
        trial={1:score(.3),2:score(.3)}
        for regress in [False,True]:
            final={1:score(.3),2:score(.5 if regress else .2)}
            session=Mock()
            session.render.return_value=Printout(Path("unused"),[(0,1),(1,2)],"test")
            with patch("paperword.calibrate.evaluate",side_effect=[(base,{1:{1:{}},2:{2:{}}}),(trial,{}),(final,{})]),patch("paperword.calibrate.build",side_effect=["trial","verified"]):
                doc,meta=calibrate("unused",pages,"initial",session)
                self.assertEqual(meta["renders"],3)
                self.assertEqual(meta["rollback"],regress)
                self.assertEqual(doc,"initial" if regress else "verified")
                self.assertEqual(meta["corrected"],0 if regress else 1)

    def test_ink(self):
        x=np.full((300,200),255,dtype="uint8")
        x[25:50,10:150]=0
        self.assertEqual(ink_error(x,x),0)
        self.assertGreater(ink_error(x,np.roll(x,20,axis=0)),.5)

    def test_ocr_cache_separation(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"model"
            path.write_bytes(b"a")
            a=LocalOCR(tmp,path)
            path.write_bytes(b"b")
            b=LocalOCR(tmp,path)
            self.assertNotEqual(a.cache,b.cache)


class Extraction(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file=Path(folder.name)/"test.pdf"
        self.out=self.file.with_suffix(".docx")

    def test_landscape_folio(self):
        c=Canvas(str(self.file),pagesize=(840,595))
        c.drawString(72,500,"Project costs")
        c.drawString(411,65,"35")
        c.save()
        data=convert(self.file,self.out)
        self.assertEqual(data["pages"][0]["footer"],"35")
        self.assertIn(" PAGE ",Document(self.out).sections[0].footer._element.xml)

    def test_form_shading_and_highlight(self):
        c=Canvas(str(self.file),pagesize=(595,842))
        c.setFillColorRGB(1,1,0)
        for x in [70,110,150]:
            c.rect(x,685,40,15,stroke=0,fill=1)
        c.setFillColorRGB(0,0,0)
        c.drawString(75,688,"Highlight")
        c.drawString(75,600,"Name")
        c.setFillColorRGB(.7,.7,.7)
        for i in range(15):
            c.rect(110+i*6,597,6,14,stroke=0,fill=1)
        c.line(110,598,200,598)
        c.save()
        data=convert(self.file,self.out)
        self.assertEqual(data["pages"][0]["form_fields"],1)
        doc=Document(self.out)
        self.assertEqual(len(doc.tables),0)
        self.assertIn("FFFF00",doc._element.xml)
        self.assertIn("w:u ",doc._element.xml)
        self.assertIn("Highlight","".join(p.text for p in doc.paragraphs))

    def test_word_failure_leaves_previous_output_alone(self):
        c=Canvas(str(self.file))
        c.drawString(70,250,"sample")
        c.save()
        self.out.write_bytes(b"old")
        with patch("paperword.word.WordSession.__enter__",side_effect=RuntimeError("not installed")):
            with self.assertRaisesRegex(RuntimeError,"not installed"):
                convert(self.file,self.out,options=Options(calibrate=True),overwrite=True)
        self.assertEqual(self.out.read_bytes(),b"old")
