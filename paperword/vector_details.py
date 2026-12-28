"""Restore bounded native paths missed by the filled-panel pass."""
from dataclasses import replace

import numpy as np

from .model import Box, Picture


def _axis_chart(pg, page, raster, dpi, render, encode):
    """Require an empty false grid, multiple sampled series and a real outer frame."""
    if len(page.tables) != 1 or page.pictures:
        return
    grid = page.tables[0]
    if (grid.origin != 'vector' or grid.cols < 2 or grid.rows < 2
            or grid.box.w < 75 or grid.box.h < 40
            or any(c.tokens or c.pictures or c.nested for c in grid.cells.values())):
        return
    series = [Box(c['x0'], c['top'], c['x1'], c['bottom']) for c in pg.curves
              if c.get('stroke') and len(c.get('pts', ())) >= 30
              and c['width'] >= .75 * grid.box.w and c['height'] >= 5]
    if len(series) < 2:
        return
    for rect in sorted(pg.rects, key=lambda r: r['width'] * r['height']):
        box = Box(max(0, rect['x0'] - 1), max(0, rect['top'] - 1),
                  min(page.width, rect['x1'] + 1), min(page.height, rect['bottom'] + 1))
        if (box.w < .42 * page.width or box.h > .44 * page.height
                or box.w * box.h > .32 * page.width * page.height
                or grid.box.overlap(box) < .999
                or sum(b.overlap(box) > .999 and b.overlap(grid.box) > .3 for b in series) < 2):
            continue
        inside = [line for line in page.lines if line.box.overlap(box) > .999]
        ids = {id(line) for line in inside}
        rest = [line for line in page.lines if id(line) not in ids]
        if not rest or any(line.box.overlap(box) for line in rest):
            continue
        labels = [t for line in inside for t in line.tokens]
        if (not 5 <= len(labels) <= 700 or not any(t.rotated for t in labels)
                or any(t.rotated for line in rest for t in line.tokens)
                or any(t.rotated and grid.box.left < t.box.x < grid.box.right for t in labels)
                or any(len(line.text) > 96 for line in inside)):
            continue
        # Work on detached containers. Refuse a partial extraction of the
        # horizontal text. Vertical axis titles remain in the cropped artwork.
        from .labels17 import draw
        tmp = replace(page, pictures=[], labels=[], regions=[], warnings=[])
        if not draw(tmp, box, labels, raster, render, encode, min(216, dpi),
                    'axis-chart', len(series), strict=True):
            return
        live = {id(t) for line in tmp.labels for t in line.tokens}
        if not live or any(id(t) not in live for t in labels if t.text.strip() and not t.rotated):
            return
        page.lines = rest
        page.tables.clear()
        page.pictures.extend(tmp.pictures)
        page.labels.extend(tmp.labels)
        page.regions.extend(tmp.regions)
        page.warnings.extend(tmp.warnings)
        return


def _markers(curves, page):
    """Keep repeated path bullets only in the empty space just before real text."""
    if not 2 <= len(curves) <= 64:
        return []
    groups = {}
    for c in curves:
        if (not c.get('fill') or not 2 <= c['width'] <= 7
                or abs(c['height'] - c['width']) > .5):
            continue
        b = Box(c['x0'] - .6, c['top'] - .6, c['x1'] + .6, c['bottom'] + .6)
        if b.left < 0 or b.top < 0 or b.bottom >= page.height:
            continue
        if not any(2 < line.box.left - b.right < 2 * line.size
                   and abs(line.box.y - b.y) < .45 * line.size
                   and len(line.text) >= 4 for line in page.lines):
            continue
        if any(b.overlap(line.box) for line in page.lines):
            continue
        groups.setdefault((round(b.x), round(b.w)), []).append(b)
    return [b for group in groups.values() if len({round(b.y) for b in group}) >= 2
            for b in group]


def _outlined(pg, page):
    # Complex map paths, outlined artwork and diagram boxes with connectors.
    if (any(len(c.get('pts', ())) >= 30 and c['width'] >= 70 and c['height'] >= 8
            for c in pg.curves)
            or (len(pg.curves) >= 32 and any(c['width'] >= .3 * page.width and c['height'] >= 8
                                             for c in pg.curves))
            or sum(1 for c in pg.curves if c.get('stroke') and c['height'] >= 12
                   and c['width'] >= 25) >= 3):
        return True
    return False


def _callout(pg, page):
    # Require all four edges. An inner rule can also separate the heading.
    if 4 <= len(pg.lines) <= 60:
        horiz = [l for l in pg.lines if l['height'] < 1 and l['width'] >= .25 * page.width]
        vert = [l for l in pg.lines if l['width'] < 1 and l['height'] >= 25]
        for a in horiz:
            ends = [v for v in vert if abs(v['top'] - a['top']) <= 1.5]
            for l in horiz:
                if (l['top'] - a['top'] >= 25 and abs(l['x0'] - a['x0']) <= 1.5
                        and abs(l['x1'] - a['x1']) <= 1.5
                        and all(any(abs(v['x0'] - a[x]) <= 1.5 and abs(v['bottom'] - l['top']) <= 1.5
                                    for v in ends) for x in ('x0', 'x1'))):
                    return Box(a['x0'], a['top'], a['x1'], l['top'])
    return None


def recover(pg, page, raster, dpi, render, encode):
    if (page.mode != 'text' or not page.lines or page.fields or page.labels or page.rotation
            or any(p.kind != 'header-rule' for p in page.pictures)
            or max(page.width, page.height) > 1584 or pg.rotation or pg.images
            or pg.cropbox != pg.mediabox or any(pg.cropbox[:2])
            or not (pg.curves or 4 <= len(pg.lines) <= 60)):
        return
    if any(line.equation or any(t.confidence is not None or t.field_fill or t.inline_math
                                for t in line.tokens) for line in page.lines):
        return
    if page.tables:
        return _axis_chart(pg, page, raster, dpi, render, encode)
    if any(t.rotated for line in page.lines for t in line.tokens):
        return
    frame = _callout(pg, page)
    outlined = frame is not None or _outlined(pg, page)
    boxes = [] if outlined else _markers(pg.curves, page)
    if not outlined and not 2 <= len(boxes) <= 32:
        return
    layer = render(raster, min(dpi, 216), hide_text=True, strict_hide=True)
    if outlined:
        from .vector_background import regions
        boxes = regions(layer, page.width, page.height)
    sy, sx = layer.shape[0] / page.height, layer.shape[1] / page.width
    pictures = []
    for b in sorted(boxes, key=lambda x: -x.w * x.h):
        if any(b.overlap(pic.box) > .999 for pic in pictures):
            continue
        if any(pic.box.overlap(b) > .9 for pic in page.pictures):
            continue
        crop = layer[round(b.top * sy):round(b.bottom * sy), round(b.left * sx):round(b.right * sx)]
        if crop.size and crop.min() < 244:
            pictures.append(Picture(b, encode(np.ascontiguousarray(crop)), 'vector-background'))
    if pictures:
        page.pictures.extend(pictures)
        region = dict(type='vector-background', count=len(pictures),
                      detail='outlines' if outlined else 'markers')
        if frame and any(frame.overlap(p.box) > .99 for p in pictures):
            region['callout'] = list(frame)
        page.regions.append(region)
