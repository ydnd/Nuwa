"""Require agreement of a single visible glyph, a fresh reading and price columns."""
import unittest
import cv2
import numpy as np

from paperword.model import Box, Cell, Grid, Token
from paperword.quantity import single_quantity


class Quantity(unittest.TestCase):
    def setUp(self):
        self.grid = Grid([0, 70, 140, 210], [0, 40, 80],
                         {(i,j): Cell(i,j) for i in range(2) for j in range(3)}, 'raster')
        self.words = []
        for index, text in enumerate(('数量', '单价', '合计', '3號', '8000', '24000')):
            i,j = divmod(index, 3)
            x,y = j*70 + 35, i*40 + 20
            self.words.append(Token(Box(x-5,y-10,x+5,y+10), text, 12,
                                    confidence=.72 if index==3 else .99))
        self.crop = np.full((48,60,3), 255, np.uint8)
        cv2.putText(self.crop, '3', (12,36), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0,0,0), 2)
        self.crop = cv2.resize(self.crop, (48,48))

    def accept(self, reading='3'):
        return single_quantity(self.grid,self.grid.cells[1,0],self.words,
                               self.words[3],self.crop,reading,.999)

    def test_corroboration(self):
        self.assertTrue(self.accept())
        self.assertFalse(self.accept('8'))
        self.words[5].text = '24001'
        self.assertFalse(self.accept())
        self.words[5].text = '24000'
        self.words[0].text = '编号'
        self.assertFalse(self.accept())

    def test_never_remove_an_extra_glyph_or_unit(self):
        for text in ('3元','3个','3万','3台','3号楼','3%','-3'):
            self.words[3].text = text
            self.assertFalse(self.accept(),text)
        self.words[3].text = '3號'
        self.crop[15:27,42:45] = 0
        self.assertFalse(self.accept())
