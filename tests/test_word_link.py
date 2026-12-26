from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch,Mock
import numpy as np
from docx import Document
from docx.shared import Pt
from docx.enum.text import WD_BREAK
from desktop.worker import select_mode
from paperword.fit18 import leading_table_gap
from paperword.model import Box,Line,Token,Page,Picture
from paperword.audit import groups
from paperword.scanmath16 import margin_label
from paperword.vision import Region

class TestOfficeChoice(TestCase):
    def test_auto_reuses_first_session_and_closes_it(self):
        with patch('paperword.word.WordSession') as word,patch('paperword.office.LibreOffice') as lo:
            with ExitStack() as stack:
                mode,office=select_mode('auto',stack)
                self.assertEqual(mode,'efficient')
                self.assertIs(office,word.return_value.__enter__.return_value)
                lo.assert_not_called()
            word.return_value.__exit__.assert_called_once()

    def test_auto_fallback_only_on_startup(self):
        with patch('paperword.word.WordSession',side_effect=RuntimeError),patch('paperword.office.LibreOffice') as lo,ExitStack() as stack:
            self.assertEqual(select_mode('auto',stack)[0],'independent')
            lo.return_value.__enter__.side_effect=OSError
            self.assertEqual(select_mode('auto',stack),('local',None))

    def test_explicit_mode_is_not_replaced(self):
        with patch('paperword.word.WordSession') as word,ExitStack() as stack:
            for mode in ('local','efficient','calibrate','independent'):
                self.assertEqual(select_mode(mode,stack),(mode,None))
            word.assert_not_called()

class TestPageFit(TestCase):
    def setUp(self):
        doc=Document()
        self.p=doc.add_paragraph()
        self.p.paragraph_format.line_spacing=Pt(85)
        doc.add_table(rows=3,cols=2)
        doc.add_paragraph('说明')
        self.nodes=list(groups(doc))[0]

    def test_spacer_limits(self):
        self.assertEqual(leading_table_gap(self.nodes,1),0)
        self.assertEqual(leading_table_gap(self.nodes,52),48)
        self.assertEqual(self.p.paragraph_format.line_spacing.pt,37)
        self.assertEqual(leading_table_gap(self.nodes,52),0)

    def test_content_and_breaks_are_protected(self):
        self.p.add_run('页首')
        self.assertEqual(leading_table_gap(self.nodes,52),0)
        self.p.clear().add_run().add_break(WD_BREAK.PAGE)
        self.assertEqual(leading_table_gap(self.nodes,52),0)

class TestScanText(TestCase):
    def test_edge_strip_needs_a_gap_and_adjacent_body_text(self):
        from paperword.scanlayout import clean_display_edges
        page=Page(1,120,80)
        img=np.full((160,240,3),240,np.uint8)
        b=Box(10,20,110,60)
        img[28:47,50:90]=0
        img[51:105,50:90]=0
        img[112:130,70:95]=0
        words=[Token(Box(12,9,105,19),'上一行',8),Token(Box(12,61,105,73),'下行',8)]
        self.assertEqual(clean_display_edges(page,img,b,[]),b)
        trimmed=clean_display_edges(page,img,b,words)
        self.assertEqual((trimmed.top,trimmed.bottom),(24,55.5))
        img[40:118,60:68]=0
        self.assertEqual(clean_display_edges(page,img,b,words),b)

    def test_unconfirmed_latin_letters_stay_in_image(self):
        from paperword.figure_text import cross_check
        t=Token(Box(10,10,50,20),'Text',10)
        pending=[(t,0,0,np.full((30,100,3),255,np.uint8),None)]
        with patch('paperword.figure_text.english_reader',return_value=None):
            self.assertEqual(cross_check(pending,Mock()),[('',0.)])

    def test_number_requires_text_and_spatial_match(self):
        eq=Box(112,621,486,650)
        box=Box(113,626,506,645)
        rows=[Line(box,[Token(box,'x=f(i) （ 5 ）',9)])]
        reg=Region('number',Box(491,630,504,640),.97)
        self.assertEqual(margin_label([reg],eq,612,rows),'(5)')
        for marks in ([],[reg,reg],[Region('number',reg.box.offset(0,36),.96)]):
            self.assertFalse(margin_label(marks,eq,612,rows))
        rows[0].tokens[0].text='x=f(i)'
        self.assertFalse(margin_label([reg],eq,612,rows))

    def test_figure_rejects_conflicting_spelling_and_connected_art(self):
        from paperword.figure_text import release
        page=Page(1,160,80)
        img=np.full((160,320,3),255,np.uint8)
        for x in (22,35,48,61):img[26:42,x:x+5]=0
        token=Token(Box(10,10,35,22),'示例',10,confidence=.999)
        art=Picture(Box(0,0,100,80),b'original')
        ocr=Mock()
        ocr.read_cells.return_value=[('不同',.999)]
        self.assertEqual(release(page,img,art,[token],ocr),(art,[]))
        ocr.read_cells.return_value=[('示例',.999)]
        clean,lines=release(page,img,art,[token],ocr)
        self.assertNotEqual(clean,art)
        self.assertEqual([l.text for l in lines],['示例'])
        img[35,0:150]=0
        self.assertEqual(release(page,img,art,[token],ocr),(art,[]))
