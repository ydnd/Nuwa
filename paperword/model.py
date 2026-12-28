"""All boxes are in typographic points, from the visible page's top left."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import NamedTuple


class Box(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float

    @property
    def w(self):
        return self.right - self.left

    @property
    def h(self):
        return self.bottom - self.top

    @property
    def x(self):
        return (self.left + self.right) / 2

    @property
    def y(self):
        return (self.top + self.bottom) / 2

    def contains(self, x, y, pad=0):
        return self.left-pad <= x <= self.right+pad and self.top-pad <= y <= self.bottom+pad

    def union(self, other):
        return Box(min(self.left, other.left), min(self.top, other.top),
                   max(self.right, other.right), max(self.bottom, other.bottom))

    def overlap(self, other):
        w = min(self.right, other.right)-max(self.left, other.left)
        h = min(self.bottom, other.bottom)-max(self.top, other.top)
        return max(0, w)*max(0, h) / max(.01, self.w*self.h)

    def offset(self, x, y, scale=1.0):
        return Box(x+self.left*scale, y+self.top*scale, x+self.right*scale, y+self.bottom*scale)


@dataclass
class Token:
    box: Box
    text: str
    size: float
    font: str = "宋体"
    bold: bool = False
    color: str = "000000"
    confidence: float | None = None
    field_fill: str = ""
    highlight: str = ""
    field_dotted: bool = False
    baseline: float | None = None
    inline_math: bytes | None = None
    rotated: bool = False
    leader: bool = False
    measured_advance: float | None = None
    italic: bool = False
    rise: int = 0  # half points above the common text baseline


@dataclass
class Line:
    box: Box
    tokens: list[Token]
    equation: bytes | None = None
    label: str = ''
    label_right: float | None = None
    rtl: bool = False
    outline_level: int | None = None
    section_gap: int | None = None
    axis_rotation: int = 0

    @property
    def size(self):
        return median(t.size for t in self.tokens)

    @property
    def text(self):
        return "".join(t.text for t in self.tokens).strip()


@dataclass
class Cell:
    row: int
    col: int
    down: int = 1
    across: int = 1
    fill: str = ""
    tokens: list[Token] = field(default_factory=list)
    pictures: list[Picture] = field(default_factory=list)
    borders: dict | None = None
    nested: Grid | None = None
    tabbed: bool = False
    painted_edges: bool = False

    @property
    def text(self):
        return "".join(t.text for t in self.tokens).strip()


@dataclass
class Grid:
    xs: list[float]
    ys: list[float]
    cells: dict[tuple[int, int], Cell]
    origin: str = "vector"
    repeat: int = 0
    continued: int = 0
    first_end: float | None = None

    @property
    def box(self):
        return Box(self.xs[0], self.ys[0], self.xs[-1], self.ys[-1])

    @property
    def rows(self):
        return len(self.ys)-1

    @property
    def cols(self):
        return len(self.xs)-1

    def bounds(self, c):
        return Box(self.xs[c.col], self.ys[c.row], self.xs[c.col+c.across], self.ys[c.row+c.down])

    def row(self, index):
        return [c for j in range(self.cols) if (c := self.cells.get((index,j)))]

    def summary(self):
        return dict(rows=self.rows, columns=self.cols, source=self.origin, bbox=list(self.box),
                    headers=self.repeat, joined_pages=self.continued,
                    nested=[dict(cell=[c.row,c.col],table=c.nested.summary())
                            for c in self.cells.values() if c.nested],
                    merges=[[c.row,c.col,c.down,c.across] for c in self.cells.values()
                            if c.down>1 or c.across>1])


@dataclass
class Picture:
    box: Box
    data: bytes
    kind: str = "image"


@dataclass
class Page:
    number: int
    width: float
    height: float
    mode: str = "text"
    rotation: int = 0
    tables: list[Grid] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    pictures: list[Picture] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    regions: list[dict] = field(default_factory=list)
    footer: Line | None = None
    absorbed: bool = False
    review: list[dict] = field(default_factory=list)
    fields: int = 0
    before_join: tuple[Page,...] = field(default=(),repr=False)
    stroke_candidates: list[Token] = field(default_factory=list,repr=False)
    try_cell_positions: bool = False
    labels: list[Line] = field(default_factory=list)
    equation_columns: list[list[Line]] | None = None

    def report(self):
        return dict(page=self.number, width_pt=self.width, height_pt=self.height,
                    mode=self.mode, clockwise=self.rotation, regions=self.regions,form_fields=self.fields,
                    paragraphs_or_lines=len(self.lines), tables=[t.summary() for t in self.tables],
                    images=[dict(type=p.kind, bbox=list(p.box)) for p in self.pictures]+
                           [dict(type=p.kind,bbox=list(p.box),cell=[c.row,c.col])
                            for t in self.tables for c in t.cells.values() for p in c.pictures],
                    footer=self.footer.text if self.footer else None, continuation=self.absorbed,
                    review=self.review, warnings=self.warnings)
