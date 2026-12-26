from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from collections import Counter
import numpy as np
from docx import Document
from docx.shared import Pt
from paperword.calibrate import calibrate,Quality
from paperword.model import Box,Cell,Grid,Token,Page,Line
from paperword.quantity import ruled_columns,match_digit,reread_quantities
from paperword.writer import build
from paperword.word import Printout
from paperword.refit import refit
from paperword.engine import Options
from paperword.extract import recover_fields
from paperword.calibrate import propose
from types import SimpleNamespace

class ScanEvidence(TestCase):
    def test_partial_vertical_rule(self):
        for length,expected in ((5,2),(30,1)):
            img=np.full((120,90,3),255,np.uint8)
            img[:length,31:33]=0
            g=Grid([0,30,60,90],[0,30,60,90,120],{(0,0):Cell(0,0,1,2)})
            ruled_columns(img,Box(0,0,90,120),g)
            self.assertEqual(g.cells[0,0].across,expected)

    def test_need_two_independent_examples(self):
        glyph=np.zeros((20,12),np.uint8)
        glyph[2:-2,5:8]=245
        glyph[-4:-2,3:10]=245
        a=np.pad(glyph,((9,9),(20,20)))
        self.assertFalse(match_digit(a,[('1',glyph)]))
        self.assertFalse(match_digit(a,[('1',glyph),('7',glyph)]))
        self.assertEqual(match_digit(a,[('1',glyph)]*2)[0],'1')
        self.assertFalse(match_digit(np.zeros_like(a),[('1',glyph)]*2))

    def test_no_imputation_or_truncation(self):
        img=np.full((250,100,3),255,np.uint8)
        p=Page(1,100,250)
        g=Grid([0,100],[0,50,100,150,200,250],{(i,0):Cell(i,0) for i in range(5)})
        words=[Token(Box(40,10,60,26),'数量',10)]
        for i,v in enumerate(('1','1','2'),1):
            y=i*50+16
            img[y:y+18,48:52]=0
            words.append(Token(Box(48,y,52,y+18),v,9,confidence=.99))
        words.append(Token(Box(35,210,65,225),'1.20',10,confidence=.72))
        reread_quantities(img,Box(0,0,100,250),[g],words,p,[])
        self.assertEqual(words[-1].text,'1.20')
        words.pop()
        reread_quantities(img,Box(0,0,100,250),[g],words,p,[])
        self.assertEqual(len(words),4)

class PageLogic(TestCase):
    def test_blank_rule_requires_colon_and_no_value(self):
        pg=SimpleNamespace(rects=[],lines=[dict(stroke=True,height=0,width=60,stroking_color=(0,))])
        for punctuation,value,count in [('：','',1),(':','42',0),('。','',0)]:
            page=Page(1,300,400)
            words=[Token(Box(22,100,34,112),punctuation,12)]
            if value:
                words.append(Token(Box(40,100,52,112),value,12))
            recover_fields(pg,lambda r:Box(34,112,94,112),page,words)
            self.assertEqual(page.fields,count)
            self.assertEqual(sum(bool(t.field_fill) for t in words),count)

    def test_dense_table_needs_post_table_displacement(self):
        p=Page(1,200,400)
        b=Box(5,290,150,304)
        t=Token(b,'数量',12)
        g=Grid([5,150],[30,280],{(0,0):Cell(0,0,tokens=[t]*80)})
        p.tables=[g]
        p.lines=[Line(b,[t])]
        for delta,needed in [(-10,True),(-1,False)]:
            with patch('paperword.calibrate.Glyphs'),patch('paperword.calibrate.rule_delta',return_value=[0]*4),patch(
                    'paperword.calibrate.line_changes',return_value=dict(x=0,y=delta)):
                plan=propose(p,None,None,None,None,False)
            self.assertEqual(0 in plan.fine,needed)

    def test_chinese_folio_position(self):
        b=Box(140,701,230,714)
        p=Page(1,400,750,footer=Line(b,[Token(b,'第 78 页 共 86 页',10)]))
        self.assertAlmostEqual(build([p]).sections[0].footer_distance.pt,36)

    def test_pagination_only_is_explicit(self):
        s=Mock()
        s.render.return_value=Printout(Path('unused'),[(0,1)],'test')
        with patch('paperword.calibrate.evaluate') as ev:
            _,report=calibrate('unused',[Page(1,400,600)],'doc',s,quick=True)
        ev.assert_not_called()
        self.assertEqual(report['verification'],'pagination')
        self.assertFalse(Options().quick)

    def test_quick_falls_back_on_overflow(self):
        s=Mock()
        s.parallel_error=None
        s.render.return_value=Printout(Path('unused'),[(0,2)],'test')
        with patch('paperword.calibrate.evaluate',return_value=({1:Quality(2,.4,Counter('xy'),.4)},{})) as ev:
            _,report=calibrate('unused',[Page(1,400,600)],'doc',s,quick=True)
        ev.assert_called_once()
        self.assertNotEqual(report.get('verification'),'pagination')

    def test_prepare_requires_identical_printed_content(self):
        with TemporaryDirectory() as tmp:
            doc=Document()
            doc.add_table(1,1).cell(0,0).text='340.50'
            doc.add_paragraph('备注').paragraph_format.space_before=Pt(20)
            path=Path(tmp)/'in.docx'
            dest=Path(tmp)/'out.docx'
            doc.save(path)
            original=path.read_bytes()
            with patch('paperword.refit.WordSession'),patch('paperword.refit.proof',side_effect=[
                ([1],['340.50']),([1],['34050']),([1],['340.50'])]):
                self.assertEqual(refit(path,dest,1,prepare=True),8.5)
            self.assertEqual(original,path.read_bytes())
            self.assertEqual(Document(dest).tables[0].cell(0,0).text,'340.50')
            with self.assertRaises(ValueError):
                refit(path,dest,1,prepare=True)
