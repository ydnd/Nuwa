import unittest

from docx.oxml.ns import qn
from lxml import etree as ET
from paperword.model import Box, Token
from paperword.math_columns import canonical
from paperword.math_syntax import sequence, decode, fallback


def tok(t,x,y=40,em=10,width=6,font='CMMI10'):
    return Token(Box(x,y-em,x+width,y),t,em,font,baseline=y)


class MathSyntax(unittest.TestCase):
    def test_overprinted_slash(self):
        mark=tok('(cid:54)',0,width=0,font='CMSY10')
        eq=tok('=',0,width=8,font='CMR10')
        for order in ([eq,mark],[mark,eq]):
            result=canonical(order)
            self.assertEqual([(v.text,v.box) for v in result],[('≠',eq.box)])
        with self.assertRaises(ValueError):
            canonical([mark,tok('=',8,width=8,font='CMR10')])
        with self.assertRaises(ValueError):
            canonical([mark,eq,eq])

    def test_nested_index_preserves_parent(self):
        items=[tok('x',0),tok('y',6,42,7,4),tok('i',10,40,5,3)]
        item,=sequence(items,10)
        self.assertEqual(item.tag,qn('m:sSub'))
        self.assertIsNotNone(item.find(qn('m:sub')).find(qn('m:sSup')))
        self.assertEqual([e.text for e in item.iter(qn('m:t'))],list('xyi'))
        with self.assertRaises(ValueError):
            sequence(items+[tok('z',6,36,7,4)],10)

    def test_fraction_requires_two_sides_and_no_unknown_code(self):
        items=[tok('y',0),tok('=',8,font='CMR10'),tok('b',22,34),
               tok('x',20,46),tok('i',26,48,7,4)]
        tree=ET.fromstring(fallback(items,40,10,[(18,32,37)]))
        self.assertEqual(len(list(tree.iter(qn('m:f')))),1)
        self.assertEqual([x.text for x in tree.iter(qn('m:t'))],list('y=bxi'))
        with self.assertRaises(ValueError):
            fallback(items,40,10,[(18,20,37)])
        with self.assertRaises(ValueError):
            decode(tok('(cid:888)',0,font='CMSY10'))
