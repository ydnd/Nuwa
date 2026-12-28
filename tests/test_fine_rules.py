import unittest
from types import SimpleNamespace
from unittest.mock import patch

from paperword.model import Cell, Box, Grid, Token, Line
from paperword.native_faces import measure_open_sans
from paperword.native14 import standard_marks
from paperword.fine_rules import grid_ink, restore_word_gaps
from paperword.evidence_layout import stacked_series, linked_nodes
from paperword.plot_layers import dense_plot


def grid(n=3, m=2):
    return Grid([20*i for i in range(m+1)], [20*i for i in range(n+1)],
                {(r,c):Cell(r,c) for r in range(n) for c in range(m)})


def fill(x,y,w,h,color=(.4,.4,.4)):
    return dict(x0=x,top=y,x1=x+w,bottom=y+h,width=w,height=h,fill=True,non_stroking_color=color)


class Rules(unittest.TestCase):
    def test_unmapped_marks_require_type_and_widths(self):
        from pdfminer.psparser import LIT
        key='ABCDEF+Dingbats'
        font=dict(BaseFont=LIT(key),Subtype=LIT('Type1'),FirstChar=51,Widths=[755,846,762,761,571])
        pg=SimpleNamespace(page_obj=SimpleNamespace(resources=dict(Font={'F1':font})))
        chars=[dict(fontname=key,text='(cid:51)'),dict(fontname=key,text='(cid:55)'),
               dict(fontname='FontAwesome',text='(cid:51)')]
        self.assertEqual([v['text'] for v in standard_marks(pg,chars)],['✓','✗','(cid:51)'])
        for extra in [dict(Encoding='Custom'),dict(ToUnicode='map'),dict(Widths=[710,846,762,761,571])]:
            pg.page_obj.resources['Font']['F1']={**font,**extra}
            self.assertEqual(standard_marks(pg,chars),chars)

    def test_substitute_metrics_only_in_dense_prose(self):
        def line():
            return Line(Box(10,5,520,17),[Token(Box(i,5,i+5,17),'a',10,'OpenSans') for i in range(80)])
        page=SimpleNamespace(width=595,labels=[],lines=[line(),line()],tables=[],regions=[])
        with patch('paperword.native_zones._em',return_value=.5):
            measure_open_sans(page)
            self.assertEqual(page.lines[0].tokens[0].font,'OpenSans')
            page.lines.append(line())
            page.lines[0].tokens[0].confidence=.6
            measure_open_sans(page)
            a,z=page.lines[0].tokens[:2]
            self.assertEqual((a.font,a.measured_advance),('OpenSans',None))
            self.assertEqual((z.font,z.measured_advance),('Calibri',5))

    def test_require_local_coverage_and_both_axes(self):
        g=grid()
        horizontal=[fill(0,y-.25,40,.5) for y in range(0,61,20)]
        vertical=[fill(x-.25,0,.5,60) for x in range(0,41,20)]
        self.assertEqual(grid_ink(g,horizontal),0)
        self.assertTrue(all(c.borders is None for c in g.cells.values()))
        self.assertEqual(grid_ink(g,horizontal+vertical),6)
        self.assertTrue(all(c.painted_edges and len(c.borders)==4 for c in g.cells.values()))
        self.assertEqual(g.cells[0,0].borders['top'],('666666',4))
        self.assertEqual(grid_ink(g,horizontal+vertical),0)

    def test_implicit_space_needs_independent_evidence(self):
        def cell(s):
            xs=[5*i+3*(i>=3) for i in range(len(s))]
            return Cell(0,0,tokens=[Token(Box(x,0,x+5,10),t,10) for x,t in zip(xs,s)])
        word=cell('OakTree')
        self.assertEqual(restore_word_gaps(word,'OakTreeOakTree',{3}),0)
        self.assertEqual(restore_word_gaps(word,'OakTree',{3}),1)
        self.assertEqual(word.text,'Oak Tree')
        for s in ('123456','Oak-T','Oak2Tree'):
            self.assertEqual(restore_word_gaps(cell(s),s,{3}),0)

    def test_stacks_need_contact_and_spacing(self):
        bars=[fill(20*i,30,6,10,(1.,0.,0.)) for i in range(10)]
        base=[fill(20*i,40,6,10,(0.,0.,1.)) for i in range(10)]
        self.assertTrue(stacked_series(bars+base,600))
        self.assertFalse(stacked_series(bars+bars,600))
        self.assertFalse(stacked_series(bars+[{**r,'top':45} for r in base],600))
        self.assertFalse(stacked_series(bars[:4]+base[:4],600))

    def test_diagrams_need_matching_nodes(self):
        edges=[dict(stroke=True,width=15,height=10,pts=[(15*i,10*i),(15*i+15,10*i+10)])
               for i in range(16)]
        nodes=[dict(fill(15*i-3,10*i-3,6,6),stroke=True) for i in range(12)]
        self.assertTrue(linked_nodes(edges,nodes))
        self.assertFalse(linked_nodes(edges,nodes[:3]*4))
        self.assertFalse(linked_nodes(edges[:5],nodes))

    def test_protect_data_cells_and_continuations(self):
        g=grid(10,12)
        paths=[Box(2,40,235,140)]
        self.assertTrue(dense_plot(g,paths))
        g.cells[0,0].tokens=[Token(Box(1,2,14,10),'Label',8)]
        self.assertFalse(dense_plot(g,paths))
        self.assertTrue(dense_plot(g,paths*2))
        g.cells[0,0].tokens[0].text='32.70'
        self.assertFalse(dense_plot(g,paths*2))
        g.cells[0,0].tokens=[]
        g.continued=1
        self.assertFalse(dense_plot(g,paths))
