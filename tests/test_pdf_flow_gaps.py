import unittest
from types import SimpleNamespace

from paperword import flow_spacing, math_limits
from paperword.extract import captioned_inset
from paperword.model import Box, Line, Page, Token, Grid
from paperword.plot_guard import classify


class DigitalLayout(unittest.TestCase):
    def page(self):
        tokens = [Token(Box(x, 40, x+5, 52), s, 12, 'SegoeUI')
                  for x,s in [(10,'A'),(15,' '),(15.3,'\xa0'),(20,'B')]]
        return Page(1, 600, 800, lines=[Line(Box(10,40,25,52),tokens)])

    def test_overprinted_spaces(self):
        page = self.page()
        flow_spacing.restore(page)
        flow_spacing.restore(page)
        self.assertEqual(page.lines[0].text, 'A B')
        self.assertEqual(page.lines[0].tokens[0].font, 'Segoe UI')
        self.assertEqual(page.regions, [dict(type='overprinted-spaces',count=1)])

    def test_deliberate_spaces_and_fields(self):
        for case in ('offset', 'ocr', 'field', 'indent'):
            page = self.page()
            tok = page.lines[0].tokens[2]
            if case=='offset':
                tok.box=Box(20,40,25,52)
            elif case=='ocr':
                tok.confidence=.99
            elif case=='field':
                tok.field_fill='000000'
            else:
                page.lines[0].section_gap=1
            flow_spacing.restore(page)
            self.assertEqual(page.lines[0].text,'A \xa0B')
            self.assertFalse(page.regions)

    def test_centered_graph_has_to_be_captioned(self):
        page=Page(1,600,800)
        box=Box(90,60,510,420)
        words=[Token(Box(50,505,55,515),'x',10) for _ in range(380)]
        self.assertFalse(captioned_inset(page,box,words))
        words.append(Token(Box(90,424,180,434),'Figure 23. Detail',10))
        self.assertTrue(captioned_inset(page,box,words))
        self.assertFalse(captioned_inset(page,box,words[-1:]))

    def test_traces_are_not_data_grids(self):
        page=Page(1,600,800)
        page.tables=[Grid([20,240], [100,280], {})]
        r=dict(x0=30,x1=200,top=130,bottom=210,width=170,height=80,pts=[(0,0)]*31)
        pg=SimpleNamespace(cropbox=(0,0,600,800), images=[], chars=[{}]*600, rotation=0,
                           rects=[],lines=[{}]*25,curves=[r])
        self.assertEqual(classify(page,pg)[0],'framed-traces')
        pg.curves[0]['pts']=[(0,0)]*4
        self.assertIsNone(classify(page,pg))

    def test_spread_rejects_crossing_text(self):
        from paperword.spread_layout import region
        page=Page(3,1190,842)
        pg=SimpleNamespace(cropbox=(0,0,1190,842),images=[],rotation=0)
        tokens=[Token(Box(x,y,x+5,y+10),'x',10) for x in (80,745)for y in range(42,662,5)]
        self.assertEqual(region(page,pg,tokens),'reading-spread')
        tokens.append(Token(Box(589,100,600,112),'x',12))
        self.assertIsNone(region(page,pg,tokens))

    def test_repeated_moderate_colour_loss(self):
        from paperword.quality import assess, graphics_review
        pg=dict(page=3,mode='text',regions=[dict(type='source-panel')],review=[])
        m=dict(page=3,after=dict(pages=1,colour_loss=.48))
        data=dict(pages=[pg],calibration=dict(measurements=[m]))
        graphics_review(data)
        self.assertEqual(assess(data)['reviewScope'],'spot')
        m['secondary_after']=dict(pages=1,colour_loss=.53)
        graphics_review(data)
        graphics_review(data)
        score=assess(data)
        self.assertEqual(score['reviewScope'],'pages')
        self.assertEqual(score['flagged'][0]['issues'],{'missing':1})
        pg.update(regions=[],review=[])
        graphics_review(data)
        self.assertFalse(assess(data)['flagged'])

    def test_no_guessing_missing_bounds(self):
        with self.assertRaises(ValueError):
            math_limits.scaled_sum([],12,10,[])
        with self.assertRaises(ValueError):
            math_limits.normalize(Token(Box(0,0,5,12),'Z',10,'MnSymbol10'))

    def test_argmin_requires_shifted_limit(self):
        row=[Token(Box(i*5,3,i*5+5,13),c,10,'CMR10',baseline=12) for i,c in enumerate('argmin')]
        op=Token(Box(8,14,14,21),'∈',7,'CMSY7',baseline=12)
        self.assertFalse(math_limits.has_limit(row+[op],12,10))
        op.baseline=20
        self.assertTrue(math_limits.has_limit(row+[op],12,10))
