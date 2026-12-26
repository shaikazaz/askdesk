"""D97: tables with drawn lines on a scanned page.

Tesseract reads a page line by line across the columns. In a table whose cells hold several
lines ("Physical assault ..." beside "Fine of INR 15,000") it mixes the two cells and loses
words of the narrow one. Here the drawn lines are found in the picture itself, and each cell of
such a row is read alone. A row with one line of text per cell, and a page without drawn lines,
are read as before.

Only Pillow is needed: a line is a long run of dark pixels in one column or row of the picture."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

from PIL import Image, ImageFilter

LOOK_DPI = 100  # enough to see lines, and quick
DARK = 170  # of 255: grey lines count too
MIN_SIDE = 65  # points: shorter strokes are letters, stamps or signatures
MIN_ACROSS = 30  # points: a piece of a line between two rows (a tilted one is in pieces)
TOUCH = 7  # points: a line between two rows begins and ends at an upright line; text does not
MAX_THICK = 5  # points: thicker is a bar or a photo
WRAPPED = 31  # points: a row this high has cells with two or more lines of text
TALL = 60  # points: its cells are texts of their own, not values of one row
MIN_WIDTH = 150  # points: a round stamp has upright strokes too, but is no table
MAX_CELLS = 60  # on one page: each cell is one OCR call
_GAP = re.compile(rb"(?<=\x01)\x00{1,6}(?=\x01)")
MARGIN = 2.0  # points kept away from the drawn line


@dataclass(frozen=True)
class Row:
    """One table row: top and bottom, and where its columns begin and end. In points."""

    top: float
    bottom: float
    edges: tuple[float, ...]

    @property
    def height(self) -> float:
        return self.bottom - self.top


def _longest(run: bytes) -> tuple[int, int]:
    """(start, length) of the longest run of dark pixels (1) in a strip of 0 and 1."""
    best, at, start = 0, 0, 0
    for part in run.split(b"\0"):
        if len(part) > best:
            best, start = len(part), at
        at += len(part) + 1
    return start, best


def _lines(
    strips: list[bytes], shortest: float, *, mend: bool = False
) -> list[tuple[float, float, float]]:
    """(place, from, to) of each drawn line; neighbouring strips are one line."""
    found: list[tuple[float, float, float]] = []
    group: list[int] = []
    for i, strip in enumerate([*strips, b"\0"]):
        if _longest(strip)[1] >= shortest:
            group.append(i)
            continue
        if group and len(group) <= MAX_THICK * LOOK_DPI / 72 + 2:
            # a tilted line goes on in the strips beside it
            beside = strips[max(0, group[0] - 2) : group[-1] + 3]
            both = 0
            for one in beside:
                both |= int.from_bytes(one, "big")
            whole = both.to_bytes(len(beside[0]), "big")
            if mend:  # a scan breaks thin lines; across, the gaps between letters look the same
                whole = _GAP.sub(lambda m: b"\1" * len(m[0]), whole)
            start, length = _longest(whole)
            found.append(((group[0] + group[-1]) / 2, start, start + length))
        group = []
    return found


def find_rows(image: Image.Image, dpi: int) -> list[Row]:
    """The rows of the tables with drawn lines, top to bottom. []: no such table."""
    scale = LOOK_DPI / dpi
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    # the darkest neighbour counts, so a thin line stays
    small = image.filter(ImageFilter.MinFilter(3)).resize(size, Image.Resampling.BOX)
    small = small.point(lambda v: 1 if v < DARK else 0)
    data, width = small.tobytes(), small.width
    point = 72 / LOOK_DPI
    upright = [
        (x * point, a * point, b * point)
        for x, a, b in _lines([data[x::width] for x in range(width)], MIN_SIDE / point, mend=True)
    ]
    level = [
        (y * point, a * point, b * point)
        for y, a, b in _lines(
            [data[y * width : (y + 1) * width] for y in range(small.height)], MIN_ACROSS / point
        )
    ]
    if len(upright) < 3:  # two columns have three lines
        return []

    def meets(x: float, y: float) -> bool:
        return any(abs(x - v) <= TOUCH and a - TOUCH <= y <= b + TOUCH for v, a, b in upright)

    across = [y for y, a, b in level if meets(a, y) and meets(b, y) and b - a >= 2 * TOUCH]
    ends: list[float] = []  # where each table begins and ends: uprights side by side are one
    last = -1.0
    for _, a, b in sorted(upright, key=lambda v: v[1]):
        if a > last:
            ends += [a, b]
        last = max(last, b)
        ends[-1] = last
    cuts: list[float] = []
    for y in sorted(across + ends):
        if not cuts or y - cuts[-1] > 6:
            cuts.append(y)
    rows = []
    for top, bottom in pairwise(cuts):
        middle = (top + bottom) / 2
        edges = tuple(x for x, a, b in upright if a - 6 <= middle <= b + 6)
        near = [e for i, e in enumerate(edges) if i == 0 or e - edges[i - 1] > 12]
        if len(near) >= 3 and near[-1] - near[0] >= MIN_WIDTH and bottom - top >= 8:
            rows.append(Row(top, bottom, tuple(near)))
    return rows


def _one_line(text: str) -> str:
    return " ".join(text.split())


def read_by_cells(
    image: Image.Image, dpi: int, read: Callable[[Image.Image, str], str]
) -> str | None:
    """The text of the page with the wrapped cells read one by one. None: no such table, the
    page is read as usual. A tall cell is its own text; the cells of a lower row stand on one
    line ("Policy Owner | Directorate of ... | Effective Date | 17.08.2026").
    read(picture, mode): Tesseract's page mode, 6 for one block of text."""
    rows = [r for r in find_rows(image, dpi) if r.height >= WRAPPED]
    if not rows or sum(len(r.edges) - 1 for r in rows) > MAX_CELLS:
        return None
    pixels = dpi / 72

    def part(x0: float, top: float, x1: float, bottom: float, mode: str = "3") -> str:
        box = [round(v * pixels) for v in (x0, top, x1, bottom)]
        box[2], box[3] = min(box[2], image.width), min(box[3], image.height)
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return ""
        return read(image.crop(tuple(box)), mode).strip()

    page_width = image.width / pixels
    out: list[str] = []
    done = 0.0
    for row in rows:
        if row.top - done > 6:
            out.append(part(0, done, page_width, row.top))
        cells = [
            part(a + MARGIN, row.top + MARGIN, b - MARGIN, row.bottom - MARGIN, "6")
            for a, b in pairwise(row.edges)
        ]
        if row.height >= TALL:
            out += cells
        else:
            out.append(" | ".join(_one_line(c) for c in cells if c))
        done = row.bottom
    out.append(part(0, done, page_width, image.height / pixels))
    return "\n\n".join(x for x in out if x)
