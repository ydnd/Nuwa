"""Independent synthetic controls for anchored labels, bands and display math."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from docx.oxml.ns import qn
from paperword import chartfit, pagefit, stacked_math, writer
from paperword.model import Box,Token,Line,Page


def tok(x,y,s,font='CMR10',size=10):
    return Token(Box(x,y-size,x+5,y),s,size,font,baseline=y)


def sample():
    tokens=[tok(100,100,'y','CMMI10'),tok(110,100,'='),tok(122,93,'1'),
            tok(122,107,'n','CMMI10'),tok(133,91,'(cid:88)','CMEX10'),
            tok(133,88,'n','CMMI7',7),tok(133,112,'i','CMMI7',7),
            tok(149,100,'x','CMMI10'),tok(154,102,'i','CMMI7',7),tok(160,100,'.')]
    return tokens,[dict(x0=121,x1=128,top=97.5,width=7,height=.4)]


class StackedTests(TestCase):
    def test_bounds_fraction_and_side_index(self):
        glyphs,bars=sample()
        xml=stacked_math.parse(glyphs,100,10,bars)
        line=Line(Box(100,82,160,116),glyphs,equation=xml)
        doc=writer.build([Page(1,600,800,lines=[line])])
        for tag in ('oMathPara','oMath','f','nary','sSub','den','sup'):
            self.assertEqual(len(list(doc._element.iter(qn('m:'+tag)))),1)
        self.assertIn(b'undOvr',xml)

    def test_missing_bound_rejected(self):
        glyphs,bars=sample()
        with self.assertRaises(ValueError):stacked_math.parse(glyphs[:5]+glyphs[6:],100,10,bars)

    def test_uncertain_symbol_rejected(self):
        glyphs,bars=sample()
        glyphs[7].text='(cid:77)'
        with self.assertRaises(ValueError):stacked_math.parse(glyphs,100,10,bars)

    def test_reject_unmatched_lines(self):
        glyphs,bars=sample()
        for unsafe in [[],bars+bars,[dict(bars[0],top=91)]]:
            with self.assertRaises(ValueError):stacked_math.parse(glyphs,100,10,unsafe)

    def test_scan_and_rotation_rejected(self):
        tokens,bars=sample()
        page=Page(1,500,700,lines=[Line(Box(100,82,160,116),tokens)])
        pg=SimpleNamespace(lines=bars,rects=[],rotation=0,cropbox=(0,0,500,700))
        self.assertEqual(len(stacked_math.find(page,pg)),1)
        tokens[2].confidence=.9
        self.assertFalse(stacked_math.find(page,pg))
        tokens[2].confidence=None
        pg.rotation=90
        self.assertFalse(stacked_math.find(page,pg))


class LayoutTests(TestCase):
    def test_reserve_is_bounded_by_adjacent_label(self):
        label=Line(Box(20,60,100,70),[tok(20,70,'Data label')])
        other=Line(Box(146,60,195,70),[tok(146,70,'Next')])
        pg=Page(1,500,700,labels=[label,other],regions=[dict(type='source-panel',route='series')])
        self.assertEqual(chartfit.extra(pg,label,90),32)
        self.assertEqual(chartfit.extra(pg,replace(label,axis_rotation=90),90),0)
        self.assertEqual(chartfit.extra(replace(pg,regions=[]),label,90),0)

    def test_does_not_squeeze_one_column(self):
        lines=[Line(Box(20,j,550,j+10),[tok(20,j+10,'Example')]) for j in range(60,780,12)]
        page=Page(1,595,800,lines=lines)
        self.assertFalse(pagefit.plan(page,None))
        self.assertFalse(pagefit.plan(replace(page,fields=1),None))
        self.assertFalse(pagefit.plan(replace(page,mode='scan'),None))
