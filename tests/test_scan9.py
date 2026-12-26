import unittest
import cv2
import numpy as np
from paperword.extract import encode
from paperword.refine import printed_artwork,percent_ranges,split_cell_lines,missing_code_lines
from paperword.tables import faint_separator
from paperword.audit import difference
from paperword.model import Box,Page,Token,Grid,Cell
from unittest.mock import Mock

class ScannedInserts(unittest.TestCase):
    def test_boundary_requires_exact_readback(self):
        original=Token(Box(3,5,110,17),'货物编号7890',11,confidence=.97)
        grid=Grid([0,70,130],[0,27],{(0,j):Cell(0,j) for j in range(2)},origin='raster')
        image=np.full((60,260,3),255,np.uint8)
        page=Page(1,130,30)
        engine=Mock()
        for reading in ['7891','7890']:
            engine.read_cells.return_value=[('货物编号',.96),(reading,.99)]
            words=[original]
            split_cell_lines(engine,image,Box(0,0,130,30),[grid],words,page)
            self.assertEqual(''.join(t.text for t in words),original.text)
            self.assertEqual(len(words),2 if reading=='7890' else 1)
        self.assertLess(words[0].box.x,70)
        self.assertGreater(words[1].box.x,70)

    def test_missing_label_needs_matching_crops_and_prefix(self):
        grid=Grid([0,80],[0,50,100,150],{(i,0):Cell(i,0) for i in range(3)},origin='raster')
        im=np.full((300,160,3),255,np.uint8)
        im[23:37,12:112]=0
        im[60:74,12:65]=0
        page=Page(1,80,150)
        for x,y,expected in [('A020159设备','A020159设备',3),('A020159设备','A020158设备',2),
                             ('B120012设备','B120012设备',2)]:
            engine=Mock()
            engine.read_cells.return_value=[(x,.99),(y,.995)]
            words=[Token(Box(4,28,47,39),'配件',10,confidence=.98),
                   Token(Box(4,55,68,68),'A020156设备',10,confidence=.97)]
            missing_code_lines(engine,im,Box(0,0,80,150),[grid],words,page)
            self.assertEqual(len(words),expected)

    def test_percent_range_with_context(self):
        p=Page(1,400,600)
        t=Token(Box(0,0,200,20),'按1%一2%或3.5％一5％计算。',12,confidence=.9)
        percent_ranges([t],p)
        self.assertEqual(t.text,'按1%—2%或3.5％—5％计算。')
        self.assertEqual([r['original'] for r in p.review],['1%一2%','3.5％一5％'])

    def test_never_change_native_or_ambiguous_amount(self):
        p=Page(1,400,600)
        for raw,conf in [('1%一3%',None),('5%一2%',.93),('100一200',.7),('1%一150%',.65),('10%一般',.9)]:
            t=Token(Box(1,2,140,11),raw,10,confidence=conf)
            percent_ranges([t],p)
            self.assertEqual(t.text,raw)
        self.assertFalse(p.review)

    def test_thin_separator_requires_two_white_sides(self):
        img=np.full((50,140),250,np.uint8)
        img[25,4:130]=185
        self.assertTrue(faint_separator(img,25,4,130,4))
        img[25,30:65]=255
        self.assertFalse(faint_separator(img,25,4,130,4))
        img[20:31]=145
        self.assertFalse(faint_separator(img,25,4,130,4))

    def test_preserve_aligned_round_marks_and_review(self):
        canvas=np.full((800,800,3),255,np.uint8)
        for x in (220,450):
            cv2.circle(canvas,(x,400),76,(0,0,0),6)
            cv2.circle(canvas,(x,400),25,(0,0,0),-1)
        p=Page(1,400,400)
        labels=[Token(Box(96,191,125,205),'不明',12),Token(Box(20,50,200,70),'合同款',10)]
        protected=[]
        printed_artwork(canvas,Box(0,0,400,400),[],labels,p,encode,protected)
        self.assertEqual(len(protected),1)
        self.assertEqual(p.review[0]['suppressed_ocr'],['不明'])
        self.assertEqual([t.text for t in labels],['合同款'])
        b=protected[0]
        got=cv2.imdecode(np.frombuffer(p.pictures[0].data,np.uint8),cv2.IMREAD_COLOR)
        self.assertTrue(np.array_equal(got,canvas[round(b.top*2):round(b.bottom*2),round(b.left*2):round(b.right*2)]))

    def test_crossing_body_line_prevents_removal(self):
        canvas=np.full((800,800,3),255,np.uint8)
        for x in (220,450):
            cv2.circle(canvas,(x,400),76,(0,0,0),6)
            cv2.circle(canvas,(x,400),25,(0,0,0),-1)
        labels=[Token(Box(0,180,400,195),'正文跨越保留区',10)]
        p=Page(1,400,400)
        printed_artwork(canvas,Box(0,0,400,400),[],labels,p,encode,[])
        self.assertEqual(len(labels),1)
        self.assertFalse(p.pictures)

    def test_serial_spacing_requires_full_code(self):
        self.assertIsNone(difference('编号GB21455-2019','编号GB21 455-2 019'))
        self.assertIsNone(difference('DEMO2000-X1-123456-TEST','DEMO2 000-X1-1 234 56-T EST'))
        self.assertTrue(difference('编号GB21455-2019','编号GB214552019'))
        self.assertTrue(difference('GB21455-2019，金额-2019','GB21455-2 019，金额2019'))
        self.assertTrue(difference('金额-991489','金额-99 1489'))
        self.assertTrue(difference('金额8372.50','金额837250'))
