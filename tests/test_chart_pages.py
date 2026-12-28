from types import SimpleNamespace as NS
from unittest import TestCase
from dataclasses import replace
from paperword import chart_pages,open_edges
from paperword.model import Token,Box,Line,Page,Cell,Grid


class AxisOrGrid(TestCase):
    def setUp(self):
        self.page=Page(1,700,440)
        self.pg=NS(cropbox=(0,0,700,440),rotation=0,lines=[],images=[],rects=[],
                   chars=[{}]*178,curves=[dict(x0=30,x1=210,top=50,bottom=138,width=180,
                   height=88,stroke=True,pts=list(range(45)))])
    def test_never_consume_dense_text_grid(self):
        cells={(i,j):Cell(i,j,tokens=[Token(Box(10,40,60,50),'123',10)])
               for i in range(3) for j in range(3)}
        self.page.tables=[Grid([40,80,120,160],[50,80,110,140],cells)]
        self.assertIsNone(chart_pages.classify(self.page,self.pg))
    def test_chart_requires_native_and_no_fields(self):
        self.assertEqual(chart_pages.classify(self.page,self.pg),'chart-sheet')
        self.assertIsNone(chart_pages.classify(replace(self.page,mode='scan'),self.pg))
        self.assertIsNone(chart_pages.classify(replace(self.page,fields=1),self.pg))
        self.pg.curves=[]
        self.assertIsNone(chart_pages.classify(self.page,self.pg))


class OpenEdges(TestCase):
    def setUp(self):
        ys=[80+i*20 for i in range(7)]
        cells={(i,j):Cell(i,j,tokens=[Token(Box(120,90,123,98),'1',8)])
               for i in range(6) for j in range(2)}
        g=Grid([90,155,210],ys,cells)
        rows=[Line(Box(32,y+4,268,y+14),[Token(Box(32,y+4,60,y+14),'Name',10),
              Token(Box(245,y+4,268,y+14),str(i),10)]) for i,y in enumerate(ys[:-1])]
        self.page=Page(1,300,500,tables=[g],lines=rows)
        self.pg=NS(lines=[dict(height=0,top=y,x0=30,x1=270) for y in ys])
    def test_pair_all_columns(self):
        open_edges.extend(self.page,self.pg)
        grid=self.page.tables[0]
        self.assertEqual(grid.cols,4)
        self.assertEqual([c.text for c in grid.row(3)],['Name','1','1','3'])
        self.assertFalse(self.page.lines)
    def test_incomplete_rule_not_a_table(self):
        self.pg.lines.pop()
        open_edges.extend(self.page,self.pg)
        self.assertEqual(self.page.tables[0].cols,2)
        self.assertEqual(len(self.page.lines),6)
    def test_guard_adjacent_footnote(self):
        self.page.lines[-1].tokens.pop()
        open_edges.extend(self.page,self.pg)
        self.assertEqual(self.page.tables[0].cols,2)
