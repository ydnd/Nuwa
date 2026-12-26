"""Native OOXML, Word proof splits, candidate selection, and safe optional fallbacks."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch,Mock
from zipfile import ZipFile
from docx import Document
from docx.oxml.ns import qn
from reportlab.pdfgen.canvas import Canvas

from paperword.calibrate import Proposal,Quality,select_trials,trial_plans,line_changes,calibrate
from paperword.engine import Options,read_pages
from paperword.fast_text import FastText
from paperword.model import Box,Line,Page,Token,Grid,Cell
from paperword.shards import split_docx,partition
from paperword.writer import build,compose_trials
from paperword.word import Printout,WordSession


def page(i):
    b=Box(30,50,160,64)
    f=Box(190,565,210,578)
    return Page(i,400,600,lines=[Line(b,[Token(b,f"项目付款金额{i}23",14)])],
                footer=Line(f,[Token(f,str(i),12)]))


def q(value,detail,count=1,text="合同123"):
    return Quality(count,value,Counter(text),detail)


class Selection(TestCase):
    def test_fine_if_better_and_eligible(self):
        plans={3:{},-3:{}}
        standard=q(.3,.35)
        for alt,chosen in [(q(.32,.30),-3),(q(.29,.38),3),
                           (q(.15,.14,2),3),(q(.01,.01,text="合同124"),3),
                           (q(.42,.15),3),(q(.1,.5),3),(standard,3)]:
            winners,decisions=select_trials({3:q(.40,.42)},plans,{3:standard,-3:alt})
            self.assertEqual(winners,{3:chosen})
            self.assertIn("fine",decisions[3])
        self.assertFalse(select_trials({3:q(.2,.2)},plans,{3:standard,-3:standard})[0])

    def test_glyph_thresholds_preserve_regular_plan(self):
        original=Mock()
        printed=Mock()
        original.find.return_value=Box(29.8,50,158.3,64)
        printed.find.return_value=Box(30,49,160,63)
        fine={}
        standard=line_changes(page(3).lines,original,printed,fine)
        self.assertEqual(standard["x"],0)
        self.assertEqual(fine["x"],-.2)
        self.assertEqual(standard["stretch"],{})
        self.assertIn(0,fine["stretch"])
        self.assertEqual(standard["y"],1.)

    def test_sparse_physical_page_numbers(self):
        p=[page(3),page(28)]
        action=Proposal()
        action[0]={"x":0}
        action.fine[0]={"x":-.22}
        order,plans=trial_plans(p,{28:action})
        self.assertEqual([x.number for x in order],[3,28,-28])
        self.assertEqual(plans[-28][0]["x"],-.22)
        self.assertEqual(plans[28][0]["x"],0)

    def test_parallel_initial_needs_serial_final_when_no_action(self):
        session=Mock()
        session.parallel_error=None
        session.render.side_effect=[Printout(Path("unused"),[(0,1)],"test",n) for n in (3,1)]
        with patch("paperword.calibrate.evaluate",return_value=({4:q(.3,.4)},{})):
            _,r=calibrate("unused",[page(4)],"same",session)
        self.assertEqual(r["proof_lanes"],[3,1])
        self.assertEqual(r["renders"],2)


class Sections(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"original.docx"
        self.pages=[page(i) for i in [7,8,9,10,11]]
        g=Grid([30,70,130],[120,145],{(0,i):Cell(0,i) for i in range(2)})
        g.cells[0,0].tokens=[Token(Box(35,125,60,140),"报价",11)]
        self.pages[0].tables=[g]
        self.pages[-1].tables=[g]
        self.doc=build(self.pages)
        self.doc.save(self.path)

    def test_complete_sections_footers_tables(self):
        refs=[]
        self.assertEqual(partition(5,3),[(0,1),(1,3),(3,5)])
        for path,count in split_docx(self.path,5,3):
            d=Document(path)
            self.assertEqual(len(d.sections),count)
            self.assertEqual(d._element.body[-1].tag,qn("w:sectPr"))
            self.assertEqual(len(d.paragraphs)>=count,True)
            for sec in d.sections:
                refs.append(sec.footer._element.xpath(".//w:t")[0].text)
        self.assertEqual(refs,["7","8","9","10","11"])
        with self.assertRaises(ValueError):
            split_docx(self.path,6,3)

    def test_selected_xml_without_duplicate_trial_sections(self):
        order=self.pages+[replace(self.pages[1],number=-8)]
        trial=build(order,{-8:{0:{"x":-2}},11:{0:{"x":2}},7:{0:{"x":3}}})
        result=compose_trials(self.path,trial,self.pages,order,{8:-8,11:11})
        expected=build(self.pages,{8:{0:{"x":-2}},11:{0:{"x":2}}})
        self.assertEqual(result._element.xml,expected._element.xml)
        self.assertEqual(len(result.tables),2)
        self.assertEqual(len(result.sections),5)
        self.assertEqual(len(self.doc.sections),5)

    def test_parallel_failure_retries_whole_doc(self):
        word=WordSession()
        word.parallel_error=None
        word._parallel=Mock(side_effect=RuntimeError("worker failed"))
        word._print=Mock(return_value="serial")
        with patch("paperword.word.os.cpu_count",return_value=8):
            self.assertEqual(word.render(self.doc,self.path.parent,"initial",40),"serial")
            self.assertEqual(word.parallel_error,"RuntimeError")
            self.assertEqual(word.render(self.doc,self.path.parent,"trial",60),"serial")
            self.assertEqual(word._parallel.call_count,1)

    def test_real_closing_paragraph_after_table_survives_exactly_once(self):
        last=self.pages[-1]
        b=Box(30,160,160,176)
        last.lines.append(Line(b,[Token(b,"（全文完）",14)]))
        build(self.pages).save(self.path)
        order=self.pages+[replace(last,number=-11)]
        for choice in (11,-11):
            trial=build(order,{choice:{2:{"x":2}}})
            result=compose_trials(self.path,trial,self.pages,order,{11:choice})
            expected=build(self.pages,{11:{2:{"x":2}}})
            self.assertEqual(result._element.xml,expected._element.xml)
            self.assertEqual([p.text for p in result.paragraphs].count("（全文完）"),1)

    def test_graphics_never_take_text_shortcut(self):
        path=self.path.with_suffix(".pdf")
        doc=Canvas(str(path))
        doc.drawString(50,740,"Price 142")
        doc.line(30,710,210,710)
        doc.save()
        with patch.object(FastText,"_chars",side_effect=AssertionError("graphic page")):
            p,=read_pages(path,Options())
        self.assertTrue(p.lines)
        self.assertNotIn("pdf_oxide",str(p.regions))

    def test_optional_engine_unavailable(self):
        path=self.path.with_suffix(".pdf")
        doc=Canvas(str(path))
        doc.drawString(70,640,"Lot 0012")
        doc.save()
        with patch.dict("sys.modules",{"pdf_oxide":None}):
            p,=read_pages(path,Options())
        self.assertEqual(p.lines[0].text,"Lot 0012")
        self.assertEqual(p.lines,read_pages(path,Options(fast_text=False))[0].lines)
