"""Offline fixtures for the boundary between plots and heavily populated data grids."""
from unittest import TestCase
from types import SimpleNamespace as NS
from paperword import series_panels as layer
from paperword.model import Page,Cell,Token,Box,Grid
from unittest.mock import patch
import numpy as np

def box(x,y,w,h,n=1):
    return dict(x0=x,x1=x+w,top=y,bottom=y+h,width=w,height=h,
                pts=[(x,y)]*n,fill=True,non_stroking_color=(.65,.67,.79))

def fixture(dense=False):
    p=Page(1,600,800)
    g=Grid([100+25*i for i in range(13)],[300+i*15 for i in range(11)],{})
    p.tables.append(g)
    for i in range(10):
        for k in range(12):
            cell=Cell(i,k)
            if dense or (i==1 and k in (1,2,3)):
                cell.tokens.append(Token(g.bounds(cell),'2024' if dense else 'Caption',10))
            g.cells[i,k]=cell
    pg=NS(cropbox=(0,0,600,800),curves=[box(108,320,278,66,20),box(115,325,275,90,60)],rects=[])
    return p,pg

class ChartEvidence(TestCase):
    def test_keeps_real_numeric_table(self):
        p,pg=fixture(True)
        self.assertIsNone(layer.classify(pg,p))
        self.assertEqual(len(p.tables[0].cells),120)

    def test_plot_needs_independent_evidence(self):
        p,pg=fixture()
        self.assertEqual(layer.classify(pg,p)[0],'series')
        pg.curves.pop()
        self.assertIsNone(layer.classify(pg,p))
        pg.rects=[box(100,303+i*3,22,4) for i in range(20)]
        self.assertIsNone(layer.classify(pg,p))
        pg.rects=[box(105+i*11,318,7,43) for i in range(20)]
        self.assertEqual(layer.classify(pg,p)[0],'series')

    def test_a_second_populated_table_prevents_automatic_promotion(self):
        p,pg=fixture();p.tables.extend(fixture(True)[0].tables)
        self.assertIsNone(layer.classify(pg,p))

    def test_crop_offsets_apply_to_all_geometry(self):
        p,pg=fixture()
        pg.cropbox=(0,80,600,880)
        pg.curves=[box(108,400,278,66,20),box(115,405,275,90,60)]
        self.assertIsNone(layer.classify(pg,p))
        for c in p.tables[0].cells.values():c.tokens=[]
        self.assertIsNone(layer.classify(pg,p))

    def test_cids_must_be_resolved_by_rendered_evidence(self):
        p=Page(1,200,200)
        t=Token(Box(11,20,14,30),'(cid:77)',10)
        text=NS(get_index=lambda *a:None)
        paper=np.full((400,400,3),255,np.uint8)
        self.assertEqual(layer._resolve(t,text,paper,paper,p),'\xa0')
        ink=paper.copy();ink[48:50,24:26]=0
        with self.assertRaises(ValueError):layer._resolve(t,text,paper,ink,p)
        with patch.object(layer.pdf.raw,'FPDFText_GetUnicode',return_value=0x2022):
            self.assertEqual(layer._resolve(t,NS(get_index=lambda *a:0),paper,ink,p),'•')
