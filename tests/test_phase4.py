"""No network, OCR model, Word installation or private PDF required."""
from collections import Counter
from io import BytesIO
from random import Random
from unittest import TestCase
from unittest.mock import Mock,patch

import cv2
import numpy as np
from docx import Document
from pdfplumber.utils import dedupe_chars
from reportlab.pdfgen.canvas import Canvas
from tempfile import TemporaryDirectory
from pathlib import Path
from paperword.engine import Options,read_pages

from paperword.calibrate import Quality,better,calibrate
from paperword.extract import unique_chars
from paperword.model import Box,Cell,Grid,Line,Page,Picture,Token
from paperword.ocr import LocalOCR,stamp_echoes
from paperword.refine import numeric_runs
from paperword.tables import raster_tables,trim_rows
from paperword.word import Printout,section_starts
from paperword.writer import build,combine_sections


class Layout(TestCase):
    def test_display_overprint_and_real_repeated_glyph(self):
        common=dict(text="招",fontname="宋体",size=31.2,upright=True,doctop=48)
        chars=[dict(common,x0=x,x1=x+31) for x in [60,60.73,91,91.73]]
        dedup=list(unique_chars(chars))
        self.assertEqual(len(dedup),2)
        self.assertTrue(all(ch["simulated_bold"] for ch in dedup))
        self.assertNotIn("simulated_bold",chars[0])
        chars[1]["non_stroking_color"]=(1,0,0)
        self.assertEqual(len(list(unique_chars(chars))),3)

    def test_numbered_footer_only_if_next_value_matches(self):
        box=Box(120,525,195,540)
        def footer(i):
            return Line(box,[Token(box,f"-第{i}页-",12)])
        first=Page(1,400,600,footer=footer(23))
        last=Page(2,400,600,footer=footer(24))
        merged=Page(1,400,600,footer=first.footer,before_join=(first,last))
        xml=build([merged]).sections[0].footer._element.xml
        self.assertIn(" PAGE ",xml)
        self.assertIn("-第",xml)
        last.footer=footer(99)
        self.assertNotIn(" PAGE ",build([merged]).sections[0].footer._element.xml)

    def test_restore_join_only_for_verified_spills(self):
        for spans,second,restored in [([(0,2)],None,False),([(0,3)],[(0,1),(1,3)],False),
                                      ([(0,3)],[(0,1),(1,2)],True)]:
            a,b=Page(1,400,600),Page(2,400,600)
            pages=[Page(1,400,600,before_join=(a,b)),Page(2,400,600,absorbed=True)]
            session=Mock()
            session.render.side_effect=[Printout(Path("unused"),s,"test") for s in (spans,second)]
            with patch("paperword.calibrate.evaluate",return_value=({},{})):
                _,result=calibrate("unused",pages,build(pages),session)
            self.assertEqual(result["restored_pages"],[1,2] if restored else [])
            self.assertEqual(result["renders"],2 if second else 1)
            self.assertEqual(pages[1].absorbed,not restored)

    def test_clipped_vertical_merge(self):
        grid=Grid([0,50,100],[-80,-30,10,50,75,130],{
            (0,0):Cell(0,0,5),**{(i,1):Cell(i,1) for i in range(5)}})
        trim_rows(grid,5,65)
        self.assertEqual(grid.ys,[5,10,50,65])
        self.assertEqual(grid.cells[0,0].down,3)
        self.assertEqual(len(grid.cells),4)
        self.assertEqual(grid.cells[2,1].row,2)

    def test_visible_rule_window_from_pdf(self):
        with TemporaryDirectory() as tmp:
            f=Path(tmp)/"t.pdf"
            c=Canvas(str(f),pagesize=(400,500))
            clip=c.beginPath()
            clip.rect(10,40,370,430)
            c.clipPath(clip,stroke=0)
            for x in [20,150,350]:
                c.line(x,-55,x,610)
            for y in [-55,200,610]:
                c.line(20,y,350,y)
            c.drawString(30,150,"visible")
            c.save()
            page,=read_pages(f,Options())
            grid,=page.tables
            self.assertEqual(grid.ys,[30,300,460])
            self.assertEqual(grid.cells[1,0].text,"visible")
            self.assertEqual(build([page]).paragraphs[-1].paragraph_format.line_spacing.pt,1.)

    def test_both_resolutions(self):
        def q(n,a,b):
            return Quality(n,a,Counter("验收金额256"),b)
        self.assertFalse(better(q(1,.26,.33),q(1,.25,.34)))
        self.assertFalse(better(q(2,.26,.33),q(1,.25,.34)))
        self.assertFalse(better(q(1,.26,.33),q(1,.2595,.32)))
        self.assertTrue(better(q(2,.26,.33),q(1,.25,.31)))

    def test_starts_match_sequential(self):
        rng=Random(724)
        for count in [1,2,13,100,273]:
            for _ in range(30):
                starts=[]
                physical=0
                for i in range(count):
                    starts.append(physical)
                    physical+=1+rng.choice([0]*7+[1,2])
                self.assertEqual(section_starts(count,physical,starts.__getitem__),starts)
        locate=Mock(side_effect=lambda i:i+int(i>=200))
        self.assertEqual(section_starts(300,301,locate)[200],201)
        self.assertLessEqual(locate.call_count,9)
        with self.assertRaises(RuntimeError):
            section_starts(3,2,locate)

    def test_merge_reuses_selected_xml_and_preserves_folios(self):
        pages=[]
        for i in (1,2,3):
            b=Box(20,35,80,49)
            pages.append(Page(i,400,600,lines=[Line(b,[Token(b,"招标文件",14)])],
                              footer=Line(b,[Token(b,str(i),12)])))
        initial=build(pages)
        xml=initial._element.xml
        plans={p.number:{0:dict(x=3)} for p in pages}
        merged=combine_sections(initial,build(pages,plans),pages,{2:plans[2]})
        self.assertEqual(initial._element.xml,xml)
        self.assertEqual(merged._element.xml,build(pages,{2:plans[2]})._element.xml)
        file=BytesIO()
        merged.save(file)
        self.assertEqual([s.footer._element.xpath(".//w:t")[0].text for s in Document(file).sections],["1","2","3"])

    def test_deduplication_matches_reference(self):
        rng=Random(83)
        chars=[dict(x0=rng.randrange(20)*.25,doctop=rng.randrange(25)*.3,
                    text=rng.choice("数据"),size=rng.choice([10,12]),fontname="宋体",upright=True)
               for _ in range(200)]
        chars.extend([chars[70].copy(),chars[12].copy()])
        self.assertEqual(list(unique_chars(chars)),dedupe_chars(chars,tolerance=.45))


def ruled(x,y):
    img=np.full((420,700,3),255,np.uint8)
    for xx in x:
        cv2.line(img,(xx,y[0]),(xx,y[-1]),(0,0,0),2)
    for yy in y:
        cv2.line(img,(x[0],yy),(x[-1],yy),(0,0,0),2)
    return img


class Scans(TestCase):
    def test_tall_continuation_only(self):
        bounds=Box(0,0,700,420)
        img=ruled([30,100,190,570,650],[20,390])
        g,=raster_tables(img,bounds)
        self.assertEqual((g.rows,g.cols),(1,4))
        self.assertEqual(raster_tables(ruled([30,100,190,570,650],[20,45]),bounds),[])

    def test_nested_touching_bottom_and_text_order(self):
        bounds=Box(0,0,700,420)
        img=ruled([30,100,190,570,650],[20,92,390])
        child=ruled([200,340,460,560],[150,220,310,390])
        g,=raster_tables(np.minimum(img,child),bounds)
        self.assertEqual((g.rows,g.cols),(2,4))
        host=g.cells[1,2]
        sub=host.nested
        self.assertEqual((sub.rows,sub.cols),(3,3))
        sub.cells[1,1].tokens.append(Token(Box(350,255,387,267),"123.4",12))
        host.tokens.append(Token(Box(200,110,320,124),"线缆明细",14))
        doc=build([Page(1,700,420,tables=[g])])
        cell=doc.tables[0].cell(1,2)
        self.assertLess(cell._tc.xml.index("线缆明细"),cell._tc.xml.index("123.4"))
        self.assertEqual(cell.tables[0].cell(1,1).text,"123.4")

    def test_grouped_header_is_not_a_child(self):
        img=ruled([30,100,190,315,450,570,650],[20,170,390])
        for y in [67,119]:
            cv2.line(img,(100,y),(570,y),(0,0,0),2)
        g,=raster_tables(img,Box(0,0,700,420))
        self.assertFalse(any(c.nested for c in g.cells.values()))
        self.assertTrue(any(c.down>1 for c in g.cells.values()))

    def test_orientation_uses_paired_crops(self):
        ocr=LocalOCR()
        rows=[([[x,5],[x+15,5],[x+15,100],[x,100]],"招标文件第六章",.93) for x in (12,50,90)]
        ocr.read=Mock(side_effect=[rows,rows])
        ocr.read_cells=Mock(return_value=[("投标人须知",.98)]*3+[("乱码",.52)]*3)
        img,_,angle=ocr.orient(np.zeros((300,180,3),np.uint8))
        self.assertEqual((img.shape[0],angle,ocr.read.call_count),(180,90,2))

    def test_stamp_must_be_preserved_no_numbers_removed(self):
        im=np.full((220,220,3),255,np.uint8)
        im[50:70,50:130]=(0,0,218)
        region=Box(0,0,220,220)
        b=Box(50,50,130,70)
        words=[Token(b,"测试部门",14),Token(Box(50,26,130,45),"虚构的测试部门",14),
               Token(b,"9",14,confidence=.52)]
        seals=[Picture(Box(20,30,170,175),b"stamp","red-ink")]
        self.assertFalse(list(stamp_echoes(im,region,words,[])))
        self.assertEqual(list(stamp_echoes(im,region,words,seals)),[words[0]])
        im[50:65,50:70]=0
        self.assertFalse(list(stamp_echoes(im,region,words,seals)))

    def test_blank_and_low_confidence_units(self):
        img=np.full((180,160,3),255,np.uint8)
        cv2.putText(img,"1",(20,95),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,0),2)
        g=Grid([0,60,160],[0,180],{(0,i):Cell(0,i) for i in range(2)},"raster")
        ocr=Mock()
        ocr.read_cells.return_value=[("1",.99)]
        words=[]
        numeric_runs(ocr,img,Box(0,0,160,180),[g],words,Page(1,160,180))
        self.assertEqual([t.text for t in words],["1"])
        g.ys=[0,60]
        words=[Token(Box(10,15,40,35),"1元",12,confidence=.54)]
        numeric_runs(ocr,img[60:120],Box(0,0,160,60),[g],words,Page(1,160,60))
        self.assertEqual(words[0].text,"1元")
