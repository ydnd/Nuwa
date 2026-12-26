"""Normalize glyphs and OCR boxes before assigning them to paragraphs or cells."""
from __future__ import annotations
from bisect import bisect_right
from .model import Box, Line


def as_lines(tokens):
    lines = []
    for tok in sorted(tokens, key=lambda t: (t.box.y,t.box.left)):
        b = tok.box
        line = next((l for l in reversed(lines[-4:])
                     if abs(l.box.y-b.y) <= max(1.8, .46*max(l.box.h,b.h))), None)
        if line is None:
            lines.append(Line(b,[tok]))
        else:
            line.tokens.append(tok)
            line.box=line.box.union(b)
    for line in lines:
        line.tokens.sort(key=lambda t:t.box.left)
    return sorted((l for l in lines if l.text),key=lambda l:l.box.top)


def distribute(page, tokens):
    """Only one owner per token. Covered grid positions point at their merge origin."""
    remaining=[]
    maps=[]
    for t in page.tables:
        owner={(r,j):c for c in t.cells.values() for r in range(c.row,c.row+c.down)
               for j in range(c.col,c.col+c.across)}
        maps.append((t,owner))
    def find(b):
        for grid,owner in maps:
            if grid.box.contains(b.x,b.y):
                i=bisect_right(grid.ys,b.y)-1
                j=bisect_right(grid.xs,b.x)-1
                return owner.get((i,j))
    for token in tokens:
        c=find(token.box)
        if c is None:
            remaining.append(token)
        else:
            c.tokens.append(token)
    for p in page.pictures[:]:
        c=find(p.box)
        if c and p.kind in ("image","signature-cell") and p.box.overlap(next(t.bounds(c) for t,m in maps if m.get((c.row,c.col)) is c))>.9:
            c.pictures.append(p)
            page.pictures.remove(p)
    page.lines=as_lines(remaining)
    for t in page.tables:
        for c in t.cells.values():
            c.tokens=[tok for l in as_lines(c.tokens) for tok in l.tokens]
