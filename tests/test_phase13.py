from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from bench.feedback13 import parse,summarize
from desktop.studio import mark,next_review
from paperword.cellcheck import agrees
from paperword.model import Box,Cell,Token,Grid,Page
from paperword.tables import stitch,repeated_heading,missing_dividers,same_rules,robust_tables

def sheet(n):
    cells={}
    def add(row,col,text,down=1,across=1):
        cells[row,col]=Cell(row,col,down,across,tokens=[Token(Box(0,0,30,15),text,10)])
    add(0,0,'序号',2)
    add(0,1,'金额',1,2)
    add(1,1,'单价')
    add(1,2,'总价')
    add(2,0,str(n))
    add(2,1,'100')
    add(2,2,'200')
    y=660 if n==1 else 55
    grid=Grid([50,150,320,440],[y,y+22,y+48,y+90],cells,repeat=2)
    return Page(n,595,842,tables=[grid])

class GridTests(unittest.TestCase):
    def test_faint_sides_require_ink_and_external_text(self):
        from paperword.edges import edge_grid
        import cv2,numpy as np
        region=Box(0,0,600,800)
        im=np.full((1200,900,3),255,np.uint8)
        core=Grid([160,240,320,400],[200,250,300,350],
                  {(i,j):Cell(i,j) for i in range(3) for j in range(3)},'raster')
        words=[Token(Box(x,y,x+15,y+12),'字',10) for x in (100,420) for y in (210,265)]
        for y in [300,375,450,525]:
            cv2.line(im,(120,y),(720,y),(178,178,178),2)
        self.assertIs(edge_grid(im,region,core,words),core)
        for x in range(120,721,120):
            cv2.line(im,(x,300),(x,525),(178,178,178),2)
        self.assertIs(edge_grid(im,region,core,[]),core)
        fixed=edge_grid(im,region,core,words)
        self.assertEqual((fixed.rows,fixed.cols),(3,5))
        self.assertEqual(fixed.ys,core.ys)
        self.assertEqual(fixed.xs[1:-1],core.xs)
        core.cells[0,0].nested=fixed
        self.assertIs(edge_grid(im,region,core,words),core)

    def test_double_header(self):
        a,b=sheet(1),sheet(2)
        self.assertEqual(repeated_heading(a.tables[0],b.tables[0]),2)
        stitch([a,b])
        self.assertTrue(b.absorbed)
        self.assertEqual(a.tables[0].rows,4)
        self.assertEqual(a.tables[0].row(3)[0].text,'2')

    def test_do_not_drop_nonduplicate(self):
        for change in ('height','content','image','span','raster','sequence'):
            a,b=sheet(1),sheet(2)
            grid=b.tables[0]
            if change=='height': grid.ys[1]+=5
            if change=='content': grid.cells[1,1].tokens[0].text='价格'
            if change=='image': grid.cells[0,1].pictures.append(object())
            if change=='span': grid.cells[0,1].across=1
            if change=='raster': grid.origin='raster'
            if change=='sequence': grid.cells[2,0].tokens[0].text='5'
            stitch([a,b])
            self.assertFalse(b.absorbed,change)

    def test_split_needs_digits_and_agreement(self):
        self.assertTrue(agrees('甲地|1234567|1套」',['甲地','1234567','1套']))
        self.assertFalse(agrees('甲|乙|丙',['甲','乙','丙']))
        self.assertFalse(agrees('甲地|1234567|1套」',['甲地','123456','1套']))
        self.assertFalse(agrees('甲地1234567|1套',['甲地','1234567','1套']))

    def test_faint_two_rows_and_wide_footer(self):
        import cv2,numpy as np
        im=np.full((1300,900,3),255,np.uint8)
        for x in range(90,811,120):
            cv2.line(im,(x,405),(x,615),(183,183,183),2)
        for y in [405,480,615]:
            cv2.line(im,(90,y),(810,y),(183,183,183),2)
        grids=robust_tables(im,Box(0,0,600,860))
        self.assertEqual([(g.rows,g.cols,len(g.cells)) for g in grids],[(2,6,12)])
        self.assertFalse(missing_dividers(grids[0]))
        self.assertFalse(same_rules(grids[0],sheet(1).tables[0]))
        self.assertEqual(robust_tables(np.full_like(im,255),Box(0,0,600,860)),[])
        small=np.full_like(im,255)
        for x in [150,300,450,600,750]:
            cv2.line(small,(x,301),(x,391),(177,177,177),2)
        for y in [301,346,391]:
            cv2.line(small,(150,y),(750,y),(177,177,177),2)
        self.assertEqual([(g.rows,g.cols) for g in robust_tables(small,Box(0,0,600,860))],[(2,4)])

class TrialTests(unittest.TestCase):
    def test_flags(self):
        pages=[{'review':[dict(reason=x)]} for x in ['low-confidence','number','amount-edge']]
        self.assertEqual(next_review(pages,0),2)
        self.assertEqual(next_review(pages,2),0)
        self.assertEqual(next_review(pages[:2],0),-1)
        record=dict(reason='amount-edge',row=3,column=2,text='66000')
        self.assertIn('金额',mark(dict(key='1/T1/3/2/1',text='66000'),[record])['risk'])
        self.assertFalse(mark(dict(key='1/T1/4/2/1',text='66000'),[record])['risk'])

    def test_feedback_rejects_unknown_fields_and_deduplicates(self):
        sample=dict(id='a'*32,kind='tender',mode='local',ocr='auto',pages='1-5',
                    outcome='minor',before='16-30',after='1-5',issues=['cell'],version='0.13.0')
        for changes in [dict(name='private'),dict(issues=['secret']),dict(issues=['cell','cell']),dict(mode='bad')]:
            with self.assertRaises(ValueError):
                parse(json.dumps(sample|changes).encode())
        with TemporaryDirectory() as temp:
            directory=Path(temp)
            for i,row in enumerate([sample,sample,sample|dict(id='b'*32,outcome='failed'),sample|dict(path='private')]):
                (directory/('PW-feedback-%s.json'%i)).write_text(json.dumps(row))
            (directory/'other.json').write_text('nonsense')
            (directory/'PW-feedback-big.json').write_bytes(b' '*2049)
            out=summarize(directory)
            self.assertEqual((out['valid'],out['rejected'],out['duplicate']),(2,2,1))
            self.assertEqual(out['repair_time'],{'shorter':1,'unknown':1})
            self.assertEqual(out['usable_share'],.5)
            self.assertNotIn('private',str(out))
            self.assertNotIn('a'*32,str(out))
