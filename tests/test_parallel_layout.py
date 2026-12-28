from unittest import TestCase
from types import SimpleNamespace as NS
from docx.oxml.ns import qn
from lxml import etree as ET

from paperword.chart_data import vertical_series
from paperword.model import Cell, Grid, Box, Token, Line
from paperword.quality import graphics_review, assess
from paperword.section_guard import parallel_bands, graph_evidence, axis_aligned
from paperword.math_columns import readable_symbols
from paperword.math_syntax import fallback


def token(text,x,y=50,size=10,font='CMMI10',w=5):
    return Token(Box(x,y-size,x+w,y),text,size,font,baseline=y)


class NewEvidence(TestCase):
    def test_short_graphs_must_cover_every_grid(self):
        grids=[];rects=[]
        for x in (10,110):
            g=Grid([x,x+20,x+40,x+60],[10,25,45,60],
                   {(i,j):Cell(i,j)for i in range(3)for j in range(3)})
            grids.append(g)
            for j in range(3):
                rects.append(dict(x0=x+20*j,x1=x+20*(j+1),width=20,height=20+8*j,
                                  top=40-8*j,bottom=60,fill=True))
        page=NS(tables=grids,width=520)
        pg=NS(rects=rects,lines=[],curves=[])
        self.assertEqual(graph_evidence(page,pg)[0],'clustered-bars')
        rects.pop()
        self.assertIsNone(graph_evidence(page,pg))
        self.assertTrue(axis_aligned((.69,-.00001,-.00001,.69)))
        self.assertFalse(axis_aligned((.73,-.13,.13,.73)))

    def test_unknown_math_codes_stay_unmapped(self):
        ts=[token('(cid:107)',i*5,font=face)for i,face in enumerate(['CMSY10','CMMI10','Arial'])]
        l=Line(Box(0,40,15,50),ts)
        readable_symbols([l])
        self.assertEqual([t.text for t in l.tokens],['∥','(cid:107)','(cid:107)'])

    def test_diagram_and_raster_guards(self):
        grids=[]
        for row in range(7):
            for x in (20,200):
                y=120+row*24
                cells={(0,i):Cell(0,i,pictures=[object()]) for i in range(3)}
                grids.append(Grid([x+i*30 for i in range(4)],[y,y+12],cells))
        self.assertEqual(parallel_bands(grids), Box(20,120,290,276))
        self.assertIsNone(parallel_bands(grids[:-1]))
        grids[7].xs[1]+=10
        self.assertIsNone(parallel_bands(grids))

    def test_rotated_signs_and_outlined_final(self):
        bars=[];words=[]
        for i,x in enumerate(range(20,120,20)):
            value=[4,1,-3,8,2][i]
            y=160-8*value
            bars.append(dict(x0=x,x1=x+10,top=min(160,y),bottom=max(160,y),height=abs(y-160),
                             width=10,fill=i<4,stroke=i==4,non_stroking_color=(.5,.2,.9)))
            words.append(dict(x0=x,x1=x+10,top=162,bottom=168,text=str(2018+i),upright=False))
            h=y-8 if value>0 else y+2
            words.append(dict(x0=x-3,x1=x+13,top=h,bottom=h+6,text=f'{value}%',upright=True))
        self.assertEqual(vertical_series(bars,words)[2],['2020','-3%'])
        self.assertEqual(vertical_series(bars,words)[-1],['2022','2%'])
        self.assertFalse(vertical_series(bars,words[:-1]))
        self.assertFalse(vertical_series(bars+[bars[1]],words))
        self.assertFalse(vertical_series(bars,words+[words[3]]))
        self.assertFalse(vertical_series(bars,words[:4]+words[6:]))
        words[5]['text']='3%'
        self.assertFalse(vertical_series(bars,words))

    def test_both_viewers_check_only_committed_proofs(self):
        m=dict(page=9,before=dict(colour_loss=.89,pages=1),after=dict(colour_loss=.12,pages=1))
        data=dict(pages=[dict(page=9,mode='text',review=[])],calibration=dict(measurements=[m]))
        graphics_review(data)
        self.assertFalse(assess(data)['flagged'])
        m['secondary_after']=dict(colour_loss=.89,pages=2)
        graphics_review(data)
        self.assertFalse(assess(data)['flagged'])
        m['secondary_after']['pages']=1
        graphics_review(data)
        graphics_review(data)
        self.assertEqual(assess(data)['flagged'][0]['issues'],{'missing':1})

    def test_hat_and_subscript(self):
        group=[token('x',1),token('ˆ',1,48,font='CMR10'),token('i',6,52,7,w=3),
               token('=',12,font='CMR10'),token('y',20)]
        tree=ET.fromstring(fallback(group,50,10,[]))
        self.assertIsNotNone(tree.find('.//'+qn('m:sSub')+'/'+qn('m:e')+'/'+qn('m:acc')))
        group[1]=token('ˆ',50,48,font='CMR10')
        with self.assertRaises(ValueError):fallback(group,50,10,[])

    def test_large_sum_and_bound_ownership(self):
        group=[token('y',1),token('=',7,font='CMR10'),token('(cid:88)',15,40,font='CMEX10',w=14),
               token('i',17,62,7,w=4),token('T',18,38,7,w=4),
               token('x',32),token('i',37,52,7,w=3)]
        tree=ET.fromstring(fallback(group,50,10,[]))
        self.assertEqual(len(list(tree.iter(qn('m:nary')))),1)
        self.assertEqual([s.text for s in tree.iter(qn('m:t'))],list('y=iTxi'))
        with self.assertRaises(ValueError):fallback(group[:4]+group[5:],50,10,[])
        with self.assertRaises(ValueError):fallback(group+[token('+',43),token('y',50)],50,10,[])
