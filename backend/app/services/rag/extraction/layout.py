"""The reading order of a PDF page, from the positions of its words only (SPEC C2; D81).

pdfplumber gives the text line by line across the whole page. On a two-column paper that
mixes both columns, and in a table without drawn lines the numbers lose their column names
("Revenue 5,894.90 18,552.38": which year?). Nothing here knows a document type:

- words that stand close together form a segment; a gap wider than a letter splits a line;
- columns: a white strip that no segment crosses, with running text on both sides (or boxes
  with their own headings, like a CV): the left side is read first, then the right;
- tables without lines: rows whose segments stand under each other in the same columns, with
  a header row above them: they become the same cells as a ruled table;
- any other line with a gap keeps its parts apart: "Weight | 9.1 kg".

A page without gaps gives exactly the lines pdfplumber gives.
"""

import itertools
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

GAP = " | "
_NUMBER = re.compile(
    r"^[(\-+\u2212\u2013]?\s*(?:[^\W\d_]{1,3}\.?\s*|[$\u20ac\u00a3\u20b9]\s*)?\d[\d,.]*\s*%?\)?[*]*$"
)
_YEAR = re.compile(r"^(?:(?:FY|AY)\s*)?(?:19|20)\d{2}(?:\s*[-\u2013/]\s*\d{2,4})?$", re.I)
_EMPTY = frozenset({"-", "\u2013", "\u2014", "nil", "n/a", "na"})
_MIN_SIDE = 3  # lines on each side of a white strip
# Limits, so a strange page can't keep the worker busy
_MAX_STARTS = 25  # header lines tried in one block of lines
_MAX_ENDS = 12  # last lines tried for each
_MAX_STRIPS = 40  # white strips tried on a page
MAX_WORDS = 5000  # a page with more is read line by line, without columns or tables
_CLEAR_COLUMN = 8  # lines of running text that make a column clear without a full other side


@dataclass(frozen=True)
class Seg:
    """Words that belong together on one line, or a ruled table as one box."""

    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float = 0.0
    bold: bool = False
    box: int | None = None  # index of the ruled table (or picture) this box stands for

    @property
    def width(self) -> float:
        return self.x1 - self.x0


@dataclass(frozen=True)
class Line:
    segs: tuple[Seg, ...]

    @property
    def text(self) -> str:
        return GAP.join(s.text for s in self.segs)

    @property
    def top(self) -> float:
        return min(s.top for s in self.segs)

    @property
    def bottom(self) -> float:
        return max(s.bottom for s in self.segs)

    @property
    def size(self) -> float:
        return max(s.size for s in self.segs)

    @property
    def bold(self) -> bool:
        return all(s.bold for s in self.segs)


@dataclass(frozen=True)
class FoundTable:
    """A table without drawn lines: its rows of cells, the header first."""

    rows: list[list[str]] = field(default_factory=list)
    top: float = 0.0


Item = Line | FoundTable | Seg  # a Seg here is a box (a ruled table or a picture)


def _is_bold(fontname: str | None) -> bool:
    name = (fontname or "").lower()
    return "bold" in name or "black" in name or "heavy" in name


def segments(words: Sequence[dict]) -> list[Seg]:
    """pdfplumber words (with size and fontname) -> segments. Two words belong together when
    they stand on the same baseline less than about one letter height apart."""
    lines: list[list[dict]] = []
    # big letters first: the "th" of "27th" is small and high, and joins the line it stands in
    for w in sorted(words, key=lambda w: (-round(w["size"]), round(w["bottom"], 1), w["x0"])):
        height = max(w["bottom"] - w["top"], 1.0)
        middle = (w["top"] + w["bottom"]) / 2
        home, best = None, 0.0
        for line in lines:
            first = line[0]
            off = abs(first["bottom"] - w["bottom"])
            small = w["size"] <= 0.8 * first["size"] and first["top"] < middle < first["bottom"]
            touches = small and any(
                -1 <= w["x0"] - x["x1"] < 0.25 * x["size"] or -1 <= x["x0"] - w["x1"] < 2
                for x in line
            )
            if (off <= 0.35 * height or touches) and (home is None or off < best):
                home, best = line, off
        if home is None:
            lines.append([w])
        else:
            home.append(w)
    lines.sort(key=lambda line: (round(line[0]["bottom"], 1), line[0]["x0"]))
    out: list[Seg] = []
    for line in lines:
        line.sort(key=lambda w: w["x0"])
        group = [line[0]]
        for w in line[1:]:
            size = max(w["size"], group[-1]["size"])
            if w["x0"] - group[-1]["x1"] > max(1.0 * size, 6.0):
                out.append(_segment(group))
                group = []
            group.append(w)
        out.append(_segment(group))
    return out


def segments_of_rows(words: Sequence[dict]) -> list[Seg]:
    """One segment for every row of a page with too many words to study."""
    rows: dict[int, list[dict]] = {}
    for w in words:
        rows.setdefault(round(w["bottom"]), []).append(w)
    return [_segment(sorted(row, key=lambda w: w["x0"])) for row in rows.values()]


def _joined(words: list[dict]) -> str:
    """The words with spaces; none where the font or its size changes inside a word
    ("Labs" + ",", "27" + "th")."""
    text = words[0]["text"]
    for before, w in itertools.pairwise(words):
        new_font = before.get("fontname") != w.get("fontname") or before["size"] != w["size"]
        glued = new_font and w["x0"] - before["x1"] < 0.12 * w["size"]
        text += ("" if glued else " ") + w["text"]
    return text


def _segment(words: list[dict]) -> Seg:
    return Seg(
        text=_joined(words),
        x0=words[0]["x0"],
        x1=max(w["x1"] for w in words),
        top=min(w["top"] for w in words),
        bottom=max(w["bottom"] for w in words),
        size=round(max(w["size"] for w in words), 1),
        bold=all(_is_bold(w.get("fontname")) for w in words),
    )


def _rows(segs: Sequence[Seg]) -> list[Line]:
    """Segments on the same baseline as one line, top to bottom."""
    rows: list[list[Seg]] = []
    for s in sorted(segs, key=lambda s: (s.bottom, s.x0)):
        height = max(s.bottom - s.top, 1.0)
        near = rows and s.box is None and rows[-1][0].box is None
        if near and abs(rows[-1][0].bottom - s.bottom) <= 0.35 * height:
            rows[-1].append(s)
        else:
            rows.append([s])
    rows = _side_by_side(rows)
    return [Line(_with_mark(sorted(r, key=lambda s: s.x0))) for r in rows]


def _side_by_side(rows: list[list[Seg]]) -> list[list[Seg]]:
    """D86: of two tables next to each other the left one comes first, also when it is the
    longer one and ends lower ("Holidays" beside "Festivals on a weekend")."""
    out = list(rows)
    for one in rows:
        box = one[0]
        if box.box is None:
            continue
        for at, other in enumerate(out):
            if other is one:
                break
            right = other[0]
            shared = min(box.bottom, right.bottom) - max(box.top, right.top)
            shorter = min(box.bottom - box.top, right.bottom - right.top)
            if right.box is not None and box.x1 <= right.x0 and shared > 0.5 * shorter:
                out.remove(one)
                out.insert(at, one)
                break
    return out


_MARK = re.compile(r"^(?:[-\u2022*\u25aa\u25cf\u2013]|\(?[A-Za-z0-9]{1,2}(?:\.\d{1,2}){0,3}[.)]?)$")


def _with_mark(segs: list[Seg]) -> tuple[Seg, ...]:
    """ "3.1   Controller", "(a)   The client shall": a number or bullet belongs to its text."""
    if len(segs) == 2 and _MARK.match(segs[0].text) and not is_number(segs[1].text):
        a, b = segs
        text = f"{a.text} {b.text}"
        one = replace(b, text=text, x0=a.x0, top=min(a.top, b.top), bottom=max(a.bottom, b.bottom))
        return (one,)
    return tuple(segs)


# --- columns ----------------------------------------------------------------------------------


def _runs(segs: Sequence[Seg], x: float) -> list[tuple[list[Seg], list[Seg], bool]]:
    """The segments top to bottom, cut where one crosses x: (left, right, crossing)."""
    out: list[tuple[list[Seg], list[Seg], bool]] = []
    for s in sorted(segs, key=lambda s: (s.top, s.x0)):
        crossing = s.x0 < x < s.x1
        if not out or out[-1][2] != crossing:
            out.append(([], [], crossing))
        out[-1][0 if crossing or s.x1 <= x else 1].append(s)
    return out


def _text_share(side: Sequence[Seg]) -> float:
    """The share of lines that look like running text: several words, most of the width."""
    if not side:
        return 0.0
    left, right = min(s.x0 for s in side), max(s.x1 for s in side)
    full = [
        s
        for s in side
        if s.box is None and len(s.text.split()) >= 4 and s.width >= 0.6 * (right - left)
    ]
    return len(full) / len(side)


def _headings(side: Sequence[Seg], body: float) -> set[int]:
    """The baselines of the headings in a box."""
    return {round(s.bottom) for s in side if s.box is None and (s.bold or s.size > body * 1.1)}


def _are_boxes(left: Sequence[Seg], right: Sequence[Seg], body: float) -> bool:
    """Two boxes side by side, each with a heading at its top and at least one more heading
    lower down (a table has one bold row only)."""
    first = max(min(s.top for s in left), min(s.top for s in right)) - 2
    left, right = [s for s in left if s.top >= first], [s for s in right if s.top >= first]
    if min(len(left), len(right)) < 2 or len(left) + len(right) < 6:
        return False
    rows = {round(s.bottom) for s in left}
    if sum(is_number(s.text) and round(s.bottom) in rows for s in right) >= 2:
        return False  # amounts beside their names: the rows of a table
    a, b = _headings(left, body), _headings(right, body)
    if len(a) == len(left) or len(b) == len(right):
        return False
    tops = [round(min(s.bottom for s in side)) for side in (left, right)]
    starts = all(any(abs(h - t) <= 1 for h in heads) for heads, t in ((a, tops[0]), (b, tops[1])))
    return starts and any(h > max(tops) + 4 for h in a | b)


def _is_columns(left: Sequence[Seg], right: Sequence[Seg], body: float) -> bool:
    """Running text on both sides, or two boxes with headings of their own. Cells of a table
    are neither: they are short, and only the header row is bold."""
    shares = _text_share(left), _text_share(right)
    if len(left) >= _MIN_SIDE and len(right) >= _MIN_SIDE and min(shares) >= 0.5:
        return True
    for (clear, share), other in (((left, shares[0]), right), ((right, shares[1]), left)):
        # the last lines of the text stand alone in the next column
        words = sum(len(s.text.split()) for s in other)
        if len(clear) >= _CLEAR_COLUMN and share >= 0.5 and words >= 2 * len(other):
            rows = {round(s.bottom) for s in other}
            if len(rows) == len(other):  # one segment a line: not the cells of a table
                return True
    return _are_boxes(left, right, body)


def _best_gutter(segs: Sequence[Seg], body: float) -> float | None:
    """The x of the white strip with the most text on both sides, if they are columns."""
    x0, x1 = min(s.x0 for s in segs), max(s.x1 for s in segs)
    width = x1 - x0
    # a column starts at the same place on several lines
    places = Counter(
        round(s.x0 / 2) * 2 for s in segs if x0 + 0.15 * width < s.x0 < x0 + 0.85 * width
    )
    starts = [at - 4 for at, n in places.most_common(_MAX_STRIPS) if n >= 2]
    best: tuple[int, float] | None = None
    for x in sorted(starts):
        score = 0
        for left, right, crossing in _runs(segs, x):
            if crossing or not left or not right:
                continue
            if max(s.x1 for s in left) > min(s.x0 for s in right) - 5:
                continue
            if _is_columns(left, right, body):
                score += sum(len(s.text) for s in [*left, *right])
        if score and (best is None or score > best[0]):
            best = (score, x)
    return best[1] if best else None


def reading_order(segs: Sequence[Seg], body: float, depth: int = 0) -> list[list[Seg]]:
    """Groups of segments in the order a person reads them."""
    if len(segs) < 2 * _MIN_SIDE or depth > 3:
        return [list(segs)] if segs else []
    x = _best_gutter(segs, body)
    if x is None:
        return [list(segs)]
    out: list[list[Seg]] = []
    rest: list[Seg] = []  # neighbouring parts that are not columns stay together

    def close() -> None:
        nonlocal rest
        if rest:
            out.append(rest)
            rest = []

    for left, right, crossing in _runs(segs, x):
        columns = not crossing and left and right and _is_columns(left, right, body)
        if not columns:
            rest += [*left, *right]
            continue
        close()
        out += reading_order(left, body, depth + 1)
        out += reading_order(right, body, depth + 1)
    close()
    return out


# --- tables without lines ----------------------------------------------------------------------


def is_number(text: str) -> bool:
    """ "5,894.90", "(752.60)", "18%", "Rs. 500", "-"; a year ("2023-24") is a name."""
    text = text.strip()
    if text.lower() in _EMPTY:
        return True
    return bool(_NUMBER.match(text)) and not _YEAR.match(text)


def _columns(lines: Sequence[Line]) -> list[tuple[float, float]] | None:
    """The x ranges of the columns, or None when one line has two parts in one range."""
    spans = sorted((s.x0, s.x1) for ln in lines for s in ln.segs if len(ln.segs) > 1)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    columns = [(a, b) for a, b in merged]
    for ln in lines:
        places = [_place(s, columns) for s in ln.segs]
        if None in places or len(set(places)) != len(places):
            return None
    return columns


def _place(seg: Seg, columns: Sequence[tuple[float, float]]) -> int | None:
    """The column a segment stands in: the one it overlaps most, else the nearest."""
    overlap = [min(seg.x1, b) - max(seg.x0, a) for a, b in columns]
    best = max(range(len(columns)), key=lambda i: overlap[i], default=None)
    return best if best is not None and overlap[best] > -12 else None


def _header_rows(lines: Sequence[Line]) -> int:
    """How many lines at the top name the columns: bold ones over plain ones, or lines of
    words over lines with numbers. 0: no header."""

    def numbers(ln: Line) -> int:
        return sum(is_number(s.text) for s in ln.segs[1:])

    bold = 0
    while bold < min(3, len(lines) - 1) and lines[bold].bold:
        bold += 1
    if bold and not all(ln.bold for ln in lines):
        return bold
    words = 0
    while words < min(3, len(lines) - 1) and not numbers(lines[words]):
        words += 1
    body = lines[words:]
    enough = sum(numbers(ln) > 0 for ln in body) >= 0.6 * len(body)
    return words if words and enough else 0


def _as_table(lines: Sequence[Line]) -> FoundTable | None:
    """The cells of a block of lines, if it is a table with a header."""
    full = [ln for ln in lines if len(ln.segs) > 1]
    if len(full) < 3:
        return None
    header = _header_rows(lines)
    if not header:
        return None
    columns = _columns(lines[header:]) or _columns(lines)
    if columns is None or len(columns) < 2:
        return None
    if header > 1 and len(lines[header - 1].segs) == len(columns):
        return None  # the last header line names every column: the lines above are not part of it
    names: list[list[str]] = [[] for _ in columns]
    for ln in lines[:header]:
        for s in ln.segs:
            at = _place(s, columns)
            if at is None:
                return None
            names[at].append(s.text)
    if sum(bool(n) for n in names) < max(2, len(columns) - 1):
        return None
    if len(columns) == 2:  # "Skills | Experience": two lists, unless the right side is values
        right = [ln.segs[-1].text for ln in full[1:]]
        if sum(is_number(t) for t in right) < 0.6 * len(right) and header != 1:
            return None
    rows = [[" ".join(n) for n in names]]
    bottom = lines[header - 1].bottom
    for ln in lines[header:]:
        cells = [""] * len(columns)
        for s in ln.segs:
            at = _place(s, columns)
            if at is None:
                return None
            cells[at] = f"{cells[at]} {s.text}".strip()
        close = ln.top - bottom < 0.45 * max(ln.bottom - ln.top, 1.0)
        if not cells[0] and close and len(rows) > 1:  # the second line of a long cell
            rows[-1] = [f"{a} {b}".strip() for a, b in zip(rows[-1], cells, strict=True)]
        else:
            rows.append(cells)
        bottom = ln.bottom
    return FoundTable(rows, lines[0].top) if len(rows) >= 3 else None


def find_tables(lines: Sequence[Line]) -> list[tuple[int, int, FoundTable]]:
    """(first line, line after the last, table) for the tables inside a block of lines: the
    biggest first, then what is left above and below it ("Bill to | Bank" is no table row)."""
    if len(lines) < 3:
        return []
    best: tuple[int, int, int, FoundTable] | None = None
    for start in range(min(len(lines) - 2, _MAX_STARTS)):
        ends = range(len(lines), start + 2, -1)
        if len(ends) > _MAX_ENDS:  # the last lines one by one, then bigger steps
            steps = range(1, _MAX_ENDS - 5)
            ends = [*ends[:6], *(ends[6 + (len(ends) - 7) * k // len(steps)] for k in steps)]
        for end in ends:
            size = (end - start) * max(len(ln.segs) for ln in lines[start:end])
            if (best and size <= best[0]) or len(lines[end - 1].segs) < 2:
                continue
            table = _as_table(lines[start:end])
            if table is not None:
                best = (size, start, end, table)
                break
    if best is None:
        return []
    _, start, end, table = best
    below = [(a + end, b + end, t) for a, b, t in find_tables(lines[end:])]
    return [*find_tables(lines[:start]), (start, end, table), *below]


def _blocks(lines: Sequence[Line]) -> list[list[Line]]:
    """Neighbouring lines that could be one table: lines with gaps, and single lines between
    them (the rest of a long cell, a group name)."""
    out: list[list[Line]] = []
    current: list[Line] = []

    def close() -> None:
        nonlocal current
        while current and len(current[-1].segs) < 2:
            current.pop()
        if current:
            out.append(current)
        current = []

    single = 0
    for ln in lines:
        gap = ln.top - current[-1].bottom if current else 0.0
        if current and gap > 2.2 * max(ln.bottom - ln.top, 1.0):
            close()
        if ln.segs[0].box is not None:
            close()
        elif len(ln.segs) > 1:
            single = 0
            current.append(ln)
        elif current:
            single += 1
            width = max(x.segs[-1].x1 for x in current) - min(x.segs[0].x0 for x in current)
            if single > 2 or ln.segs[0].width > 0.6 * width:
                close()
            else:
                current.append(ln)
    close()
    return out


def page_items(words: Sequence[dict], boxes: Sequence[tuple] = ()) -> list[Item]:
    """The page in reading order: lines, tables without lines, and the given boxes (ruled
    tables, pictures) as a Seg with `box` = its index."""
    if len(words) > MAX_WORDS:
        rows = _rows(segments_of_rows(words))
        return [*rows, *(Seg("", b[0], b[2], b[1], b[3], box=i) for i, b in enumerate(boxes))]
    segs = segments(words)
    sizes: dict[float, int] = {}
    for s in segs:
        sizes[s.size] = sizes.get(s.size, 0) + len(s.text)
    body = max(sizes, key=lambda k: sizes[k]) if sizes else 11.0
    segs += [Seg("", b[0], b[2], b[1], b[3], box=i) for i, b in enumerate(boxes)]
    out: list[Item] = []
    for group in reading_order(segs, body):
        lines = _rows(group)
        tables = {}
        for block in _blocks(lines):
            for start, end, table in find_tables(block):
                tables[id(block[start])] = (table, {id(ln) for ln in block[start:end]})
        skip: set[int] = set()
        for ln in lines:
            if id(ln) in tables:
                table, skip = tables[id(ln)]
                out.append(table)
            elif id(ln) in skip:
                continue
            elif ln.segs[0].box is not None:
                out.append(ln.segs[0])
            else:
                out.append(ln)
    return out
