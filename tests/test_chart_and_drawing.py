"""Structured percentage charts, ambiguous indices and picture identifiers."""
import unittest
from copy import deepcopy
from io import BytesIO
from unittest.mock import patch

from docx.oxml.ns import qn
from PIL import Image

from paperword import math_bands, share_plot, writer
from paperword.cluster_chart import safe
from paperword.model import Box, Page, Picture, Token


class ChartIntegrity(unittest.TestCase):
    def setUp(self):
        self.cols, self.labels = [], []
        for mid in (80, 160, 240):
            bars = []
            for y, shade, value in [(170, (1., 0., 0.), '25.0'), (70, (0., 0., 1.), '75.0')]:
                box = dict(x0=mid-10, x1=mid+10, top=y-float(value), bottom=y+float(value),
                           non_stroking_color=shade, height=2*float(value))
                bars.append(box)
                self.labels.append(dict(x0=mid-29, x1=mid-12, top=y-4, bottom=y+4, text=value))
            self.cols.append(bars)

    def extract(self):
        return share_plot.check_stacks(self.cols, ['FF0000', '0000FF'], self.labels, -5, 195, 80)

    def test_complete_chart(self):
        self.assertEqual(self.extract(), [['25.0', '75.0']]*3)
        self.assertEqual(safe('85+'), '85+')
        for label in ('+x', '=x', '-2', '@y'):
            with self.assertRaises(ValueError):
                safe(label)

    def test_missing_number(self):
        self.labels.pop()
        with self.assertRaises(ValueError):
            self.extract()

    def test_value_geometry_mismatch(self):
        self.labels[0]['text'], self.labels[1]['text'] = '24.5', '75.5'
        with self.assertRaises(ValueError):
            self.extract()

    def test_ambiguous_color(self):
        self.cols[0].reverse()
        with self.assertRaises(ValueError):
            self.extract()

    def test_scripts_require_shift(self):
        a = Token(Box(2, 10, 5, 15), 'n', 5, 'CMMI5', baseline=15)
        b = Token(Box(5, 10, 8, 15), 'j', 5, 'CMMI5', baseline=15)
        self.assertIsNone(math_bands.deep_index([a, b], 10, 2))
        b.baseline = 16.6
        self.assertIsNone(math_bands.deep_index([a, b], 10, 1))
        self.assertEqual(math_bands.deep_index([a, b], 10, 2)[0].tag, qn('m:sSub'))

    def test_border_tiles_and_clear_corners(self):
        from paperword.extract import compact_tiles
        import numpy as np
        base = Box(10, 10, 170, 170)
        tiles = [Box(10+2*i, 170, 12+2*i, 172) for i in range(65)]
        boxes = [base]+tiles
        layer = np.full((200, 200, 3), 129, dtype=np.uint8)
        page = Page(1, 200, 200, pictures=[Picture(b, b'raw'*60) for b in boxes],
                    regions=[dict(type='image', native_chars=0) for b in boxes])
        # An unrelated small illustration away from the border prevents merging.
        separate = deepcopy(page)
        extra = Box(30, 30, 32, 32)
        separate.pictures.append(Picture(extra, b'raw'))
        compact_tiles(separate, boxes+[extra], layer)
        self.assertEqual(len(separate.pictures), 67)
        compact_tiles(page, boxes, layer)
        self.assertEqual(len(page.pictures), 1)
        im = Image.open(BytesIO(page.pictures[0].data))
        self.assertEqual(im.getpixel((3, 161))[-1], 255)
        self.assertEqual(im.getpixel((150, 161))[-1], 0)

    def test_white_border_can_be_opaque(self):
        from paperword.extract import compact_tiles
        import numpy as np
        boxes = [Box(10, 10, 170, 170)]+[Box(10+2*i, 170, 12+2*i, 172) for i in range(65)]
        layer = np.full((200, 200, 3), 255, dtype=np.uint8)
        layer[10:170, 10:170] = 96
        page = Page(1, 200, 200, pictures=[Picture(b, b'raw'*60) for b in boxes],
                    regions=[dict(type='image', native_chars=0) for b in boxes])
        compact_tiles(page, boxes, layer)
        self.assertEqual(len(page.pictures), 1)
        im = Image.open(BytesIO(page.pictures[0].data))
        self.assertEqual(im.mode, 'RGB')
        self.assertEqual(im.getpixel((150, 161)), (255, 255, 255))

    def test_badge_preserves_live_footer(self):
        import numpy as np
        from types import SimpleNamespace
        from paperword.model import Line
        from paperword.vector_gaps import ribbon
        def rect(x, y, w, h):
            return dict(x0=x, top=y, x1=x+w, bottom=y+h, width=w, height=h, fill=True,
                        non_stroking_color=(.1, .5, .2))
        pg = SimpleNamespace(rotation=0, cropbox=(0, 0, 600, 800), chars=[],
                             rects=[rect(300, 740, 220, 17), rect(511, 732, 25, 19)])
        body = Line(Box(75, 50, 130, 62), [Token(Box(75, 50, 130, 62), 'Body', 12)])
        labels = [Token(Box(310+5*i, 744, 315+5*i, 754), c, 10, 'Arial', color='FFFFFF')
                  for i, c in enumerate('Report')]
        labels.append(Token(Box(518, 736, 524, 746), '4', 10, 'Arial', color='FFFFFF'))
        page = Page(4, 600, 800, lines=[body, Line(Box(310, 736, 524, 754), labels)])
        def render(*a, **kw):
            self.assertTrue(kw['hide_text'] and kw['strict_hide'])
            return np.ones((70, 600, 3), dtype=np.uint8)
        for fail in (True, False):
            pg.rects[-1]['non_stroking_color'] = (.7,.1,.2) if fail else (.1,.5,.2)
            ribbon(page, pg, None, labels, 180, render, lambda img: b'png')
            if fail:
                self.assertFalse(page.labels)
                self.assertEqual(len(page.lines), 2)
        self.assertEqual(page.lines, [body])
        self.assertEqual(len(page.labels), 2)
        self.assertEqual(''.join(sorted(''.join(x.text for x in page.labels))), ''.join(sorted('Report4')))

    def test_control_pair_requires_matching_geometry(self):
        from paperword.extract import control_pairs
        sep = dict(text='\n', x0=72, x1=72, top=65, fontname='Test')
        bad = dict(sep, text='\ufffd')
        self.assertEqual(control_pairs([sep, bad]), [])
        for visible in (dict(bad, x1=78), dict(bad, top=66), dict(bad, fontname='Other')):
            self.assertEqual(control_pairs([sep, visible]), [sep, visible])
        self.assertEqual(control_pairs([sep]), [sep])

    def test_inset_requires_side_text_and_figure_caption(self):
        from paperword.extract import captioned_inset
        page = Page(1, 612, 792)
        box = Box(260, 80, 520, 400)
        paragraph = [Token(Box(100, i+100, 105, i+110), 'X', 10) for i in range(90)]
        caption = [Token(Box(262, 404, 300, 416), 'Figure 3. Costs', 10)]
        self.assertTrue(captioned_inset(page, box, paragraph+caption))
        self.assertFalse(captioned_inset(page, box, caption))
        self.assertFalse(captioned_inset(page, box, paragraph))
        caption[0].text = 'Table 3. Costs'
        self.assertFalse(captioned_inset(page, box, paragraph+caption))

    def test_incomplete_fence_rejected(self):
        def segment(x, baseline):
            return Token(Box(x, 5, x+5.5, 12), '(cid:13)', 10, 'LMMathExtension10', baseline=baseline)
        pair = [segment(x, y) for x in (0, 60) for y in (11.5, 17.5)]
        with self.assertRaises(ValueError):
            math_bands.norm_display(pair[:-1], 20, 10)
        pair[-1].baseline = 19.5
        with self.assertRaises(ValueError):
            math_bands.norm_display(pair, 20, 10)

    def test_drawing_ids_across_batches(self):
        data = BytesIO()
        Image.new('RGB', (10, 10), 'blue').save(data, 'PNG')
        pages = [Page(i+1, 612, 792, pictures=[
            Picture(Box(k*10, 10, k*10+8, 18), data.getvalue(), 'detail')
            for k in range(n)]) for i, n in enumerate((5, 1, 0, 7))]
        outputs = []
        for enabled in (False, True):
            with patch.object(writer, 'picture_batch', return_value=enabled):
                doc = writer.build(deepcopy(pages))
            ids = [x.get('id') for x in doc._element.xpath('.//wp:docPr')]
            self.assertEqual(len(ids), 13)
            self.assertEqual(len(set(ids)), 13)
            outputs.append(doc._element.xml)
        self.assertEqual(*outputs)
