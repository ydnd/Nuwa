"""Recover large filled panels on native pages without rasterizing the text."""
from __future__ import annotations

from ctypes import c_uint
from functools import lru_cache
import sys

import cv2
import numpy as np
import pypdfium2 as pdf

from .model import Box, Picture


@lru_cache(maxsize=1)
def _windows_fonts():
    """Read only family names. Never install fonts or change Office settings."""
    if sys.platform != 'win32':
        return frozenset()
    import winreg
    names = set()
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts') as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    label = winreg.EnumValue(key, i)[0].split(' (')[0]
                    names.update(part.replace(' ', '').casefold() for part in label.split(' & '))
        except OSError:
            continue
    return frozenset(names)


def _font_for_light_text(token):
    # A wide substitute can push white glyphs past the edge of a dark panel.
    # Only replace missing sans faces used by western text, not CJK or symbols.
    name = token.font.replace(' ', '').casefold()
    if 'sans' in name and token.text.isascii():
        installed = _windows_fonts()
        if 'calibri' in installed and name not in installed:
            return 'Calibri'
    return token.font


def eligible(pg, page):
    if (page.mode != 'text' or not page.lines or page.tables or page.pictures
            or page.fields or page.labels or page.rotation or pg.rotation
            or max(page.width, page.height) > 1584 or pg.images
            or pg.cropbox != pg.mediabox or any(pg.cropbox[:2])):
        return False
    if any(line.equation or any(t.confidence is not None or t.rotated
            or t.field_fill or t.inline_math for t in line.tokens) for line in page.lines):
        return False
    # Ignore simple underlines and small highlights. A Bézier control point can
    # lie outside the media box, so only use the visible area for this gate.
    for obj in (*pg.rects, *pg.curves):
        if not obj.get('fill'):
            continue
        width = min(page.width, obj['x1']) - max(0, obj['x0'])
        height = min(page.height, obj['bottom']) - max(0, obj['top'])
        if width >= .22 * page.width and height >= 10 and width * height <= .34 * page.width * page.height:
            return True
    return False


def regions(layer, width, height):
    """Find bounded islands from the rendered paths, including outlines in forms."""
    h, w = layer.shape[:2]
    sx, sy = w / width, h / height
    mask = cv2.bitwise_not(cv2.inRange(layer, (244, 244, 244), (255, 255, 255)))
    kernel = np.ones((2 * round(sy) + 1, 2 * round(3 * sx) + 1), np.uint8)
    count, _, boxes, _ = cv2.connectedComponentsWithStats(cv2.dilate(mask, kernel))
    if count > 257:
        return []
    selected = []
    area = 0
    for x, y, cw, ch, _ in boxes[1:].tolist():
        if cw * ch < 12 * sx * sy:
            continue
        if cw * ch > .34 * w * h:
            return []
        area += cw * ch
        if len(selected) >= 48 or area > .65 * w * h:
            return []
        selected.append(Box(x / sx, y / sy, (x + cw) / sx, (y + ch) / sy))
    # Thin rules are useful for a handout only when a real background exists.
    return selected if any(b.w >= width * .20 and b.h >= 10 for b in selected) else []


def glyph_color(text, token, height):
    """Read PDFium's display colour, including CMYK. Never infer it from a neighbour."""
    i = text.get_index(token.box.x, height - token.box.y, .8, .8)
    if i is None or pdf.raw.FPDFText_GetUnicode(text, i) != ord(token.text):
        return None
    r, g, b, a = c_uint(), c_uint(), c_uint(), c_uint()
    if pdf.raw.FPDFText_GetFillColor(text, i, r, g, b, a) and a.value == 255:
        return f'{r.value:02X}{g.value:02X}{b.value:02X}'
    return None


def palette_for(page, raster):
    """Resolve a source swatch once. Never split a text run on a missed glyph lookup."""
    palette = {}
    text = raster.get_textpage()
    try:
        for line in page.lines:
            for tok in line.tokens:
                if tok.color in palette or len(tok.text) != 1 or not tok.text.strip():
                    continue
                rgb = bytes.fromhex(tok.color)
                if max(rgb) - min(rgb) < 12:
                    palette[tok.color] = tok.color
                    continue
                colour = glyph_color(text, tok, page.height)
                if colour and min(bytes.fromhex(colour)) < 224:
                    palette[tok.color] = colour
    finally:
        text.close()
    return palette


def restore(pg, raster, page, dpi, render, encode):
    """Attach only text-free painted regions, preserving native text and page flow."""
    try:
        if not eligible(pg, page):
            from .vector_details import recover
            return recover(pg, page, raster, dpi, render, encode)
        layer = render(raster, min(dpi, 216), hide_text=True, strict_hide=True)
        h, w = layer.shape[:2]
        sx, sy = w / page.width, h / page.height
        boxes = regions(layer, page.width, page.height)
        if not boxes:
            return
        pictures = []
        for box in boxes:
            clip = layer[round(box.top * sy):round(box.bottom * sy),
                         round(box.left * sx):round(box.right * sx)]
            pictures.append(Picture(box, encode(np.ascontiguousarray(clip)), 'vector-background'))
        # Collect changes first so an export failure never leaves white text on
        # a blank page. Test contrast on the actual backdrop, not its rectangle.
        updates = []
        palette = palette_for(page, raster)
        for line in page.lines:
            for tok in line.tokens:
                if tok.highlight or tok.field_fill:
                    continue
                colour = palette.get(tok.color, tok.color)
                font = tok.font
                if min(bytes.fromhex(colour)) >= 224:
                    x, y = round(tok.box.x * sx), round(tok.box.y * sy)
                    area = layer[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
                    if (not area.size or float(area.mean()) >= 194
                            or not any(b.contains(tok.box.x, tok.box.y) for b in boxes)):
                        colour = '182943'
                    else:
                        font = _font_for_light_text(tok)
                if colour != tok.color or font != tok.font:
                    updates.append((tok, colour, font))
    except (ValueError, OverflowError, RuntimeError, pdf.PdfiumError, cv2.error):
        page.warnings.append('矢量底图未能安全提取，请核对标题、图形和浅色文字。')
        return
    page.pictures.extend(pictures)
    for tok, colour, font in updates:
        tok.color, tok.font = colour, font
    page.regions.append(dict(type='vector-background', count=len(pictures)))
