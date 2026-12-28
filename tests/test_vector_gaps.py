import unittest
from types import SimpleNamespace as NS
from paperword.model import Page,Grid,Cell,Box,Picture
from paperword.vector_gaps import evidence

def drawing(left,top,width=14,height=66,color=(.2,.8,.4)):
    return dict(x0=left,x1=left+width,top=top,bottom=top+height,width=width,height=height,
                fill=True,non_stroking_color=color)

def shapes(items):
    return NS(chars=[None]*600,images=[],curves=[],rotation=0,cropbox=(0,0,612,792),
              rects=items,lines=[])

class VectorGaps(unittest.TestCase):
    def test_coverage_needs_missing_object(self):
        p=Page(1,612,792)
        pg=shapes([drawing(20*i,60)for i in range(1,10)])
        self.assertEqual(evidence(p,pg),'native-figure')
        p.pictures=[Picture(Box(0,30,240,260),b'',kind='image')]
        self.assertIsNone(evidence(p,pg))
        p.pictures=[]
        p.fields=1
        self.assertIsNone(evidence(p,pg))

    def test_exclude_data_matrix(self):
        p=Page(1,612,792)
        p.tables=[Grid([20*i for i in range(11)],[50,70,90,110,130],
           {(i,j):Cell(i,j,tokens=[NS(text='18%')])for i in range(4)for j in range(10)})]
        pg=shapes([drawing(20*i,60)for i in range(1,10)])
        self.assertIsNone(evidence(p,pg))
        for cell in p.tables[0].cells.values():cell.tokens=[]
        self.assertEqual(evidence(p,pg),'bar-labels')
        p.tables[0].continued=2
        self.assertIsNone(evidence(p,pg))

    def test_gray_rules_and_scans_are_excluded(self):
        page=Page(1,612,792)
        pg=shapes([drawing(10*i,40,color=(.5,.5,.5))for i in range(30)])
        self.assertIsNone(evidence(page,pg))
        page.mode='scan'
        self.assertIsNone(evidence(page,shapes([drawing(10*i,40)for i in range(30)])))

    def test_muted_columns_must_match_a_baseline(self):
        p=Page(1,612,792)
        pg=shapes([drawing(5*i,40,color=(.6,.6,.6)) for i in range(4)])
        pg.curves=[drawing(50+i*77,70+i*5,width=77,height=105-i*5)for i in range(3)]
        pg.curves[0]['non_stroking_color']=(.7,.72,.73)
        self.assertEqual(evidence(p,pg),'wide-bars')
        pg.curves[0]['bottom']+=10
        self.assertIsNone(evidence(p,pg))
