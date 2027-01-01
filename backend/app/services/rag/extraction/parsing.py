"""Turns a stored file into text blocks with their page and section (SPEC C2, C6).

- PDF: pdfplumber, one page at a time (each page is released after use: low memory).
  A line counts as a heading when its font is clearly bigger than the body text, or it is
  a short bold line. Lines repeated at the top or bottom of most pages (running headers,
  "Page 3 of 9") are dropped.
- PDF tables (C6): pdfplumber finds ruled tables; each row becomes one block such as
  "Date: 15 Aug, Day: Friday, Event: Independence Day", so search can find a row by any of
  its values. The table's text is not repeated as normal lines.
- Scanned PDF pages (C6): a page with no selectable text goes to OCR (Tesseract), if an OCR
  engine is given. Its blocks are marked is_ocr=True so answers can warn about OCR errors.
- DOCX: python-docx, in document order. Heading and Title styles start a new section.
  Tables use the same "Header: value" rows as PDF tables.

Errors raise ParseError with a message staff can read; the caller marks the document failed.
"""

import io
import re
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

import docx
import pdfplumber
import pypdfium2 as pdfium  # comes with pdfplumber
from celery.exceptions import SoftTimeLimitExceeded
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.logging import get_logger
from app.services.demo_only import SYNTHETIC_MARK
from app.services.documents.files import DOCX_MIME, PDF_MIME, unreadable_pdf
from app.services.rag.extraction import quality
from app.services.rag.extraction.layout import GAP, FoundTable, Seg, page_items, segments
from app.services.rag.extraction.ocr import OcrError

log = get_logger("app.services.rag.extraction.parsing")

NO_TEXT = "No selectable text was found. The file may be a scan or a photo; OCR is not available."
NO_TEXT_AFTER_OCR = (
    "No text was found, even with OCR. The scan may be blank, too faint or not in English."
)
UNREADABLE = "The file could not be read. It may be damaged or password-protected."

_MAX_HEADING_CHARS = 120
_MAX_OCR_HEADING_CHARS = 80
_DIGITS = re.compile(r"\d+")
_ALNUM = re.compile(r"[A-Za-z0-9]")
# Rulings and specks around OCR lines: dashes (em, en, hyphen), underscore, tilde, equals,
# bar, bullet, middle dot, asterisk, not-sign.
_EDGE_JUNK = "\u2014\u2013-_~=|\u2022\u00b7*\u00ac"
_OCR_NUMBERED_HEADING = re.compile(r"^\d{1,2}\.\s+[A-Z]")  # "12. Ragging", not "12.1 ..."
_REAL_WORD = re.compile(r"[a-z]{3,}|[A-Z][a-z]{2,}")  # "rules", "Nagar"; not "VV", "CRN"
_LETTERHEAD_MAX_LETTERS = 40  # longer OCR lines are body text, never letterhead
_SIMILAR = 0.75  # letters similarity for two OCR reads of the same letterhead line
_MIN_OCR_BLOCK_WORDS = 20
_WORD_PUNCTUATION = ".,;:!?()[]\"'\u201c\u201d\u2018\u2019"  # incl. curly quotes

OcrEngine = Callable[[object], str]  # a pdfplumber page -> its text


class ParseError(Exception):
    """The file can never be parsed as it is (no retry helps)."""


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None  # 1-based; None for DOCX (Word files have no fixed pages)
    section: str | None
    is_ocr: bool = False
    # One row of a table (SPEC D9): also stored as its own chunk, embedded with the
    # table's column names, so "When is Diwali 2027?" finds the row itself.
    is_table_row: bool = False
    table_header: str | None = None  # "Date, Day, Holiday"
    # D80: the title row this row stands under ("Even Semester - AY 2026-27")
    table_title: str | None = None


@dataclass(frozen=True)
class ParsedDocument:
    blocks: list[Block]
    page_count: int | None
    pages_without_text: int = 0  # pages with no selectable text (scans), before OCR
    ocr_pages: int = 0  # of those, pages where OCR found text
    ocr_attempted: bool = False
    reports: list[quality.PageReport] = field(default_factory=list)  # D106: one per PDF page

    def full_text(self) -> list[tuple[int | None, str]]:
        """Text for the personal-data scan: every block, and each section heading once
        (9C2 DO5: headings were skipped, but they go into the chunks' search text)."""
        out: list[tuple[int | None, str]] = []
        seen: set[str] = set()
        for b in self.blocks:
            if b.section and b.section not in seen:
                seen.add(b.section)
                out.append((b.page, b.section))
            out.append((b.page, b.text))
        return out


def parse_document(data: bytes, mime_type: str, *, ocr: OcrEngine | None = None) -> ParsedDocument:
    if mime_type == PDF_MIME:
        parsed = parse_pdf(data, ocr=ocr)
    elif mime_type == DOCX_MIME:
        parsed = parse_docx(data)
    else:
        raise ParseError(f"Unsupported file type: {mime_type}")
    if not any(b.text.strip() for b in parsed.blocks):
        raise ParseError(NO_TEXT_AFTER_OCR if parsed.ocr_attempted else NO_TEXT)
    return parsed


# --- tables (PDF and DOCX) -----------------------------------------------------------------


def _clean(cell: str | None) -> str:
    return " ".join((cell or "").split())


@dataclass(frozen=True)
class TableLine:
    text: str
    is_row: bool  # a body row (False: a title line above the header)
    header: str | None  # the column names, "Date, Day, Holiday"
    title: str | None = None  # the title row above it, "Even Semester - AY 2026-27"


def table_rows_to_text(rows: list[list[str | None]]) -> list[str]:
    """One line per row (see table_lines)."""
    return [line.text for line in table_lines(rows)]


_MAX_TABLE_TITLE = 100
_MAX_LINE_TITLE = 60
_TITLE_WORD = re.compile(r"[A-Za-z]{3,}")


def _title_above(text: str) -> str | None:
    """D80: the text line right above a table, when it names a period ("Even Semester - AY
    2026-27"): that is the table's title too. Other lines ("Note: ...") are not."""
    line = " ".join(text.split())
    named = re.search(r"\bsem(?:ester)?\b|\bA\.?Y\.?\b|\b20\d\d\b", line, re.I)
    words = len(_TITLE_WORD.findall(line))
    short = len(line) <= _MAX_LINE_TITLE and not line.endswith((".", ":", ";", ","))
    return line if named and words and short else None


def _is_title_row(raw: list[str | None], cells: list[str]) -> bool:
    """D80: one filled cell, with words: a title inside the table, merged over its columns.
    It starts in the first column, or pdfplumber shows the merge: ["", "Even Semester", None,
    None, None, ""]. Any other cell further right is the rest of a long cell above it; a
    sentence is a note."""
    if not raw or raw[0] is None or len({c for c in cells if c}) != 1:
        return False
    at = next(i for i, c in enumerate(cells) if c)
    merged = len(raw) > at + 2 and raw[at + 1] is None and raw[at + 2] is None
    if at > 0 and not merged:
        return False
    text = cells[at]
    return (
        len(text) <= _MAX_TABLE_TITLE
        and not text.endswith((".", ":", ";", ","))
        and len(_TITLE_WORD.findall(text)) >= 2
    )


_ROW_NUMBER = re.compile(r"\d{1,3}\s*[.)]?")
_LETTER_GAPS = re.compile(r"[A-Z](?: [a-z]{1,2}){2,}")


def _without_letter_gaps(name: str) -> str:
    """A column name set with wide letter spacing: "D a te" is "Date"."""
    gaps = _LETTER_GAPS.fullmatch(name) and re.search(r" [a-z](?: |$)", name)
    return name.replace(" ", "") if gaps else name


def _join_wrapped_cells(rows: list[list[str]], is_title: list[bool]) -> set[int]:
    """In a numbered table, a row without a number and with one filled cell further right is
    the second line of the cell above it: "7. | Guru Nanak | 24.11.2026" and "Jayanthi".
    The text joins that cell; returns the rows that are used up."""
    joined: set[int] = set()
    above = None
    for at, row in enumerate(rows):
        if row and _ROW_NUMBER.fullmatch(row[0]):
            above = at
            continue
        filled = [i for i, c in enumerate(row) if c]
        rest = len(filled) == 1 and filled[0] > 0 and not is_title[at]
        if above is None or not rest or not re.match(r"[A-Za-z(&/]", row[filled[0]]):
            above = None
            continue
        i = filled[0]
        if i >= len(rows[above]) or not rows[above][i] or _SUM_ROW.match(row[i]):
            above = None
            continue
        rows[above][i] += " " + row[i]
        joined.add(at)
    return joined


_MAX_NAME_WORDS = 30  # a longer cell is a paragraph, not the name of a column
_MAX_CELL_WORDS = 250  # about a third of a page: a frame around text, not a cell of a table


def _has_paragraph(cells: Sequence[str | None], words: int) -> bool:
    return any(len((c or "").split()) > words for c in cells)


_SUM_ROW = re.compile(r"(?:grand\s+|sub)?-?totals?\b|note\b|sum\b", re.I)


_DATA = re.compile(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|[\d\s.,/%()+-]+")


def _spread(raw: list[str | None], above: list[str] | None = None) -> list[str]:
    """The name of every column of a header row: a cell merged over several columns (None in
    pdfplumber) names each of them. `above`: the names of the row above, for a cell that is
    merged with the one over it."""
    names: list[str] = []
    for i, cell in enumerate(raw):
        if cell is not None:
            names.append(_clean(cell))
        elif above and i < len(above) and above[i] and (i == 0 or above[i] != above[i - 1]):
            names.append(above[i])
        else:
            names.append(names[-1] if names else "")
    return names


def _second_header(first: list[str | None], second: list[str | None]) -> list[str] | None:
    """The column names of a header with two rows: "Month | Total Working days" over "Day |
    July-26 | August-26 | ..." (D86). Before, the second row was read as data and every number
    below it lost its month. Only when a merged cell of the first row is split by names (not by
    numbers or dates) in the second."""
    if len(first) != len(second):
        return None
    over = _spread(first)
    starts = [i for i, c in enumerate(first) if _clean(c)]
    split = False
    names = [_without_letter_gaps(n) for n in _spread(second, over)]
    for start, end in zip(starts, [*starts[1:], len(first)], strict=True):
        if end - start < 2 or any(c is not None for c in first[start + 1 : end]):
            continue
        under = [_clean(c) for c in second[start:end] if _clean(c)]
        if len(under) < 2:
            continue
        if any(_DATA.fullmatch(c) for c in under):
            return None  # numbers or dates: the first row of data
        split = True
        if start > 0:  # "Marks" over "Internal | External"; over the row names it says nothing
            for i in range(start, end):
                if names[i] and names[i] != over[i]:
                    names[i] = f"{over[i]} {names[i]}"
    if not split:
        return None
    return [n or o for n, o in zip(names, over, strict=True)]


def table_lines(rows: list[list[str | None]]) -> list[TableLine]:
    """One line per row: "Header1: value, Header2: value".

    - A header cell merged over several columns names each of them, and a header may have two
      rows ("Marks" over "Internal | External"): D86. Values of one row under the same name
      stand together: "August-26: 3, 10, 17, 24, 31".

    - The header is the first row with at least two different non-empty cells and no
      paragraph in them (D105). Rows above it (a table title) are kept as plain text.
    - A None in the first column is a cell merged with the one above (pdfplumber gives None
      for covered cells), so it takes the value from above: "Month: August" stays on every
      row of that month.
    - Empty cells are left out; a repeated header row is skipped.
    - A title row inside or above the table ("Even Semester - AY 2026-27") is kept as plain
      text, and every row below it knows it (D80): "Date of Result Declaration, 19.06.2027"
      alone does not say which semester it is about.
    """
    titles = {i for i, raw in enumerate(rows) if _is_title_row(raw, [_clean(c) for c in raw])}
    filled: list[list[str]] = []
    is_title: list[bool] = []
    raws: list[list[str | None]] = []
    above_first = ""
    for at, raw in enumerate(rows):
        cells = [_clean(c) for c in raw]
        if raw and raw[0] is None and above_first:
            cells[0] = above_first
        if cells and cells[0]:
            above_first = cells[0]
        if any(cells):
            filled.append(cells)
            is_title.append(at in titles)
            raws.append(list(raw))
    if not filled:
        return []

    def distinct(row: list[str]) -> list[str]:
        return list(dict.fromkeys(c for c in row if c))

    joined = _join_wrapped_cells(filled, is_title)
    header_at = next(
        (
            i
            for i, r in enumerate(filled)
            if len(distinct(r)) >= 2 and not _has_paragraph(r, _MAX_NAME_WORDS)
        ),
        None,
    )
    if header_at is None:  # one column, only title rows or only paragraphs: plain lines
        return [TableLine(" ".join(distinct(r)), False, None) for r in filled]
    header = [_without_letter_gaps(c) for c in _spread(raws[header_at])]
    body_at = header_at + 1
    more = body_at + 1 < len(filled) and not is_title[body_at]
    if more and (both := _second_header(raws[header_at], raws[body_at])):
        header, body_at = both, body_at + 1
    names = ", ".join(distinct(header))
    lines = [TableLine(" ".join(distinct(r)), False, None) for r in filled[:header_at]]
    above = [" ".join(distinct(r)) for r, t in zip(filled, is_title, strict=True) if t]
    above = above[: sum(is_title[:header_at])]
    title = above[-1] if above else None
    body = filled[body_at:]
    repeated = filled[header_at:body_at]
    for at, row in enumerate(body, start=body_at):
        if row in repeated or at in joined:
            continue
        if is_title[at] and at + 1 < len(filled):  # the last row is never a title
            title = " ".join(distinct(row))
            lines.append(TableLine(title, False, None))
            continue
        parts: list[tuple[str, list[str]]] = []
        for i, cell in enumerate(row):
            if not cell:
                continue
            name = header[i] if i < len(header) else ""
            name = "" if name == cell else name
            if name and parts and parts[-1][0] == name:  # one name over several columns
                parts[-1][1].append(cell)
            else:
                parts.append((name, [cell]))
        if parts:
            text = ", ".join(f"{n}: {', '.join(v)}" if n else ", ".join(v) for n, v in parts)
            lines.append(TableLine(text, True, names, title))
    if not body:  # a header with no rows: keep its text
        lines.append(TableLine(names, False, None))
    return lines


# --- PDF ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Line:
    text: str
    top: float
    size: float = 0.0
    bold: bool = False
    from_picture: bool = False  # D81: read by OCR from a picture on a page with text


@dataclass(frozen=True)
class _Table:
    """One table as found on a page. Its rows become text later (parse_pdf): a table that goes
    on after a page break needs the column names of the page before (D83)."""

    rows: list[list[str | None]]
    edges: tuple[int, ...] = ()  # where its columns start (drawn tables only)


@dataclass
class _Page:
    # in reading order: a line, or one table
    items: list[_Line | _Table]
    is_ocr: bool = False
    had_text: bool = True
    status: str = quality.OK  # D106
    notes: list[str] = field(default_factory=list)

    @property
    def lines(self) -> list[_Line]:
        return [x for x in self.items if isinstance(x, _Line)]


def _without_stray_spaces(page):
    """D83: some PDFs (Word lists with tabs) hold a space drawn on top of a letter; sorted by
    place it splits the word: "Natio nal Youth Day". Such spaces are dropped."""
    lines: dict[int, list[dict]] = {}
    for ch in page.chars:
        if ch["text"].strip():
            lines.setdefault(round(ch["top"] / 4), []).append(ch)
    stray = set()
    for ch in page.chars:
        if ch["text"] != " ":
            continue
        middle, near = (ch["x0"] + ch["x1"]) / 2, round(ch["top"] / 4)
        letters = [c for k in (near - 1, near, near + 1) for c in lines.get(k, ())]
        here = [c for c in letters if abs(c["bottom"] - ch["bottom"]) < 3]
        # D98: or on top of the place where two letters meet: "Fresh ers Orientation"
        under = sum(max(min(c["x1"], ch["x1"]) - max(c["x0"], ch["x0"]), 0) for c in here)
        width = ch["x1"] - ch["x0"]
        if any(c["x0"] + 0.5 < middle < c["x1"] - 0.5 for c in here) or (
            width > 1 and under > 0.7 * width
        ):
            stray.add((ch["x0"], ch["top"]))
    if not stray:
        return page
    return page.filter(
        lambda o: (
            not (
                o.get("object_type") == "char" and o["text"] == " " and (o["x0"], o["top"]) in stray
            )
        )
    )


_LONE_DOT = re.compile(r"^\s*\.(?=\s)|\n\s*\.(?=\n)")


def _with_whole_numbers(row: list[str | None]) -> list[str | None]:
    """D83: "101." wider than its cell: its dot falls into the next one ("101" | ". Expo")."""
    row = list(row)
    for i in range(len(row) - 1):
        number, after = row[i], row[i + 1]
        if number and after and number.strip().isdigit() and _LONE_DOT.search(after):
            row[i], row[i + 1] = f"{number.strip()}.", _LONE_DOT.sub("", after, count=1)
    return row


def _with_open_ends(page, table):
    """A table cut by a page break often has no line above its first row (or below its last
    one): the column lines go on, but that row was outside the table and its cells got mixed
    up. When the column lines go further than the table, the table ends where they end."""
    x0, top, x1, bottom = table.bbox
    borders = {round(x) for r in table.rows for c in r.cells if c for x in (c[0], c[2])}
    upright = [e for e in page.edges if e["orientation"] == "v"]
    highest, lowest = [], []
    for x in borders:
        near = [e for e in upright if abs(e["x0"] - x) <= 2]
        highest += [min((e["top"] for e in near if e["bottom"] >= top - 2), default=top)]
        lowest += [max((e["bottom"] for e in near if e["top"] <= bottom + 2), default=bottom)]

    def end(ends: list[float], drawn: float) -> float:
        far = sorted(e for e in ends if abs(e - drawn) > _OPEN_ROW)
        same = far and far[-1] - far[0] <= _EDGE_SHIFT
        return far[0] if same and len(far) >= 3 and len(far) >= 0.8 * len(ends) else drawn

    first, last = end(highest, top), end(lowest, bottom)
    if (first, last) == (top, bottom):
        return table
    box = (max(x0 - 1, 0), max(first - 1, 0), min(x1 + 1, page.width), min(last + 1, page.height))
    lines = [y for y, drawn in ((first, top), (last, bottom)) if y != drawn]
    whole = page.crop(box, strict=False).find_tables({"explicit_horizontal_lines": lines})
    if len(whole) == 1 and len(whole[0].rows) > len(table.rows):
        return whole[0]
    return table


_OPEN_ROW = 8  # points: shorter than any row with text


def _is_no_fill(obj: dict) -> bool:
    """False for a coloured area without a border: a highlighter mark behind a sentence, the
    white box behind a paragraph, the shade of a cell. Its edges are no table lines. A real
    line is often drawn as a very thin filled box: that one stays."""
    return not (
        obj.get("object_type") == "rect"
        and obj.get("fill")
        and not obj.get("stroke")
        and min(obj["width"], obj["height"]) >= _MAX_LINE_WIDTH
    )


_MAX_LINE_WIDTH = 2.5  # points


def _ruled_tables(page) -> list[tuple[tuple, _Table]]:
    """Tables with drawn lines (2+ rows and 2+ columns): (box, table)."""
    found = []
    page = page.filter(_is_no_fill)  # D106
    for table in page.find_tables():
        table = _with_open_ends(page, table)
        rows = [_with_whole_numbers(r) for r in table.extract()]
        if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
            continue  # a box drawn around a paragraph is not a table
        if any(_has_paragraph(r, _MAX_CELL_WORDS) for r in rows):
            # D105: coloured text boxes give lines too; their text is read as normal text
            continue
        edges = tuple(sorted({round(c[0]) for r in table.rows for c in r.cells if c}))
        found.append((table.bbox, _Table(rows, edges)))
    return found


_EDGE_SHIFT = 3  # points: the same column on the next page
# "2024-25", "31 March 2025": as often a column name as a value, so it decides nothing
_PERIOD = re.compile(
    r"(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+)?\b(?:19|20)\d\d(?:\s*[-\u2013]\s*\d{2,4})?\b(?![./-]\d)"
)


def _header_row(rows: list[list[str | None]]) -> list[str | None] | None:
    """The row table_lines() takes the column names from."""
    return next(
        (
            r
            for r in rows
            if len({_clean(c) for c in r} - {""}) >= 2 and not _has_paragraph(r, _MAX_NAME_WORDS)
        ),
        None,
    )


def _goes_on(before: _Table, header: list[str | None], table: _Table) -> bool:
    """D83: the table is the rest of the one that ended the page before. Its columns are the
    same, and its first row is data: it has numbers or dates where the column names have none.
    (Before, that row became the column names of the whole page: "Gandhi Jayanti: NSS Day".)"""
    first = _header_row(table.rows)
    if first is None or len(first) != len(header):
        return False
    if len(before.edges) != len(table.edges) or any(
        abs(a - b) > _EDGE_SHIFT for a, b in zip(before.edges, table.edges, strict=True)
    ):
        return False
    names, cells = [_clean(c) for c in header], [_clean(c) for c in first]
    if names == cells:
        return False
    return any(
        _DIGITS.search(_PERIOD.sub("", cell)) and not _DIGITS.search(_PERIOD.sub("", name))
        for name, cell in zip(names, cells, strict=True)
    )


def _outside(boxes: list[tuple]) -> Callable[[dict], bool]:
    def keep(obj: dict) -> bool:
        if "x0" not in obj or "top" not in obj:
            return True
        x = (obj["x0"] + obj["x1"]) / 2
        y = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= x <= x1 and top <= y <= bottom for x0, top, x1, bottom in boxes)

    return keep


_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b"
)
# A day with its superscript ordinal ("02nd") as OCR reads it, right before a month name:
#   02nd / 28th      -> the normal suffix
#   02"4 / 03"d      -> a quote plus 1-2 characters (the raised "nd" read as '"4')
#   04t: / 01s;      -> 1-2 letters plus a colon or semicolon
#   0274 / 034 / 0254 -> a zero-padded day plus 1-2 digits (only after a leading 0, so a
#                       year like "2026 December" is never touched)
_OCR_ORDINAL_DATE = re.compile(
    r"\b(?:(?P<padded>0[1-9])\d{1,2}"
    r"|(?P<day>0?[1-9]|[12]\d|3[01])"
    r"(?:st|nd|rd|th|[\"\u201c\u201d'\u2018\u2019`]\s?[0-9A-Za-z]{1,2}|[A-Za-z]{1,2}[:;]))"
    r"(?P<space>[ \t]+)(?P<month>" + _MONTH + ")",
    re.IGNORECASE,
)


def fix_ocr_ordinal_dates(line: str) -> str:
    """'02"4 December 2026', '0254 December', '04t: November', '02nd December' -> '02 December'.

    OCR reads the small raised "nd/st/rd/th" after a day as junk, which hides the real
    date from search and from the answer model (owner's Q4: Circular 10)."""
    return _OCR_ORDINAL_DATE.sub(
        lambda m: f"{m['padded'] or m['day']}{m['space']}{m['month']}", line
    )


def _clean_ocr_line(raw: str) -> str:
    """One OCR line without its ruling marks, or "" if it is noise:
    - runs of dashes, underscores or bars at either end are rulings ("--_--Demo Nagar");
    - fewer than 2 letters/digits, or mostly symbols: specks and rulings;
    - a lone number such as "13.21": the clause-number column, read apart from its text.
    Ordinal dates misread by OCR are repaired ("02"4 December" -> "02 December")."""
    line = " ".join(raw.split()).strip(_EDGE_JUNK + " ")
    alnum = len(_ALNUM.findall(line))
    visible = len(line.replace(" ", ""))
    if alnum < 2 or alnum < visible * 0.5:
        return ""
    if not any(ch.isalpha() for ch in line) and len(line) <= 10 and not _has_date_or_amount(raw):
        return ""  # 9C2 DO2: a line that is only a date ("12.03.2026") or, D97, an amount
        # ("10,000/-" under "Fine of INR") is kept
    # D97: Tesseract prints the dot of a list as "e", "o" or "\u00ab"; no English line starts so
    line = _READ_BULLET.sub("\u2022 ", line)
    return fix_ocr_ordinal_dates(line)


_READ_BULLET = re.compile(r"^[eo\u00ab\u00bb\u00a9\u00ae\u00a2]\s+(?=[A-Za-z]{2})")


def _ocr_lines(text: str) -> list[_Line]:
    """OCR text as clean lines; a blank line becomes an empty _Line (a paragraph break)."""
    lines = []
    for i, raw in enumerate(text.splitlines()):
        if not raw.strip():
            lines.append(_Line("", float(i)))
        elif line := _clean_ocr_line(raw):
            lines.append(_Line(line, float(i)))
    return lines


_SCANNER_STAMP = re.compile(r"scanned\s+(?:with|by)|camscanner|adobe\s+scan", re.IGNORECASE)
_TINY_TEXT_LETTERS = 12  # "Page 1 of 3" has 6 letters; a real text page has far more


def _tiny_text_layer(lines: list[_Line]) -> bool:
    """9C2 DO7: a scan whose only text is a page number or "Scanned with CamScanner" is a
    scan: it gets OCR (before, its tiny text layer made it count as a text page)."""
    letters = sum(ch.isalpha() for ln in lines for ch in ln.text)
    stamp = all(
        _SCANNER_STAMP.search(ln.text) or not any(c.isalpha() for c in ln.text) for ln in lines
    )
    return letters < _TINY_TEXT_LETTERS or stamp


_CID = re.compile(r"\(cid:\d+\)|[\ue000-\uf8ff\ufffd]")


def _unreadable_text(text: str) -> bool:
    """D81: a font without a character map gives "(cid:12)(cid:7)": the page looks right on
    the screen, but its text is lost, so it is read like a scan."""
    marks = len(_CID.findall(text))
    return marks >= 10 and marks > 0.2 * len(_CID.sub("", text).split())


# D81: text inside a picture (a chart, a stamp, a pasted table) on a page with normal text
_MIN_PICTURE = (110, 45)  # points: smaller ones are logos and icons
_MIN_PICTURE_WORDS = 3
_MAX_PICTURES = 40  # in one document: OCR takes about a second each


def _pictures(page, seen: set, words: list[dict], tables: list[tuple]) -> list[tuple]:
    """The boxes of the pictures worth reading: big enough, not seen before (a letterhead on
    every page), and without selectable text on top (a scan that already has its text)."""
    out = []
    for image in page.images:
        x0, x1 = max(image["x0"], 0), min(image["x1"], page.width)
        top, bottom = max(image["top"], 0), min(image["bottom"], page.height)
        if x1 - x0 < _MIN_PICTURE[0] or bottom - top < _MIN_PICTURE[1]:
            continue
        key = (image.get("srcsize"), round(x0), round(top), round(x1), round(bottom))
        inside = sum(x0 <= w["x0"] <= x1 and top <= w["top"] <= bottom for w in words)
        in_table = any(a <= x0 and b <= top and x1 <= c and bottom <= d for a, b, c, d in tables)
        if key in seen or inside >= 5 or in_table or len(seen) >= _MAX_PICTURES:
            continue
        seen.add(key)
        out.append((x0, top, x1, bottom))
    return out


def _placed_text(words: list[dict]) -> str:
    """The words of a picture as lines: "Level 3 | 56"."""
    out: list[str] = []
    for item in page_items(words):
        if isinstance(item, FoundTable):
            out += [row.text for row in table_lines([list(r) for r in item.rows])]
        else:
            out.append(item.text)
    return "\n".join(out)


def _picture_lines(page, box: tuple, ocr: OcrEngine) -> list[_Line]:
    placed = getattr(ocr, "words", None)  # a plain function (tests) gives text only
    try:
        crop = page.crop(box)
        text = _placed_text(placed(crop)) if placed else ocr(crop)
    except OcrError as exc:
        log.warning("ocr_picture_failed", page=page.page_number, error=str(exc))
        return []
    lines = [" ".join(raw.split()).strip(_EDGE_JUNK + " ") for raw in text.splitlines()]
    lines = [x for x in lines if _ALNUM.search(x)]
    words = [w for x in lines for w in x.split() if _REAL_WORD.search(w) or w.isdigit()]
    if len(words) < _MIN_PICTURE_WORDS:
        return []  # a photo
    return [_Line("\n".join(lines), float(box[1]), from_picture=True)]


def _turn_needed(page) -> int:
    """D106: by how many degrees (clockwise) the page must be turned so that most of its
    letters stand upright. 0 for nearly every page."""
    turns: Counter[int] = Counter()
    for ch in page.chars:
        a, b, c, d = ch["matrix"][:4]
        if ch["text"].strip():
            if abs(b) > abs(a) and abs(c) > abs(d):
                turns[90 if b > 0 else 270] += 1
            else:
                turns[180 if a < 0 and d < 0 else 0] += 1
    if not turns:
        return 0
    turn, letters = turns.most_common(1)[0]
    return turn if letters > 0.6 * turns.total() else 0


def _turned_page(data: bytes, number: int, turn: int) -> bytes:
    """One page as its own PDF, turned upright."""
    with closing(pdfium.PdfDocument(data)) as whole, closing(pdfium.PdfDocument.new()) as one:
        one.import_pages(whole, [number - 1])
        page = one[0]
        page.set_rotation((page.get_rotation() + turn) % 360)
        out = io.BytesIO()
        one.save(out)
    return out.getvalue()


def _read_upright(page, data: bytes, ocr: OcrEngine | None, seen: set) -> _Page:
    turn = _turn_needed(page)
    if not turn:
        return _read_page(page, ocr, seen)
    with pdfplumber.open(io.BytesIO(_turned_page(data, page.page_number, turn))) as pdf:
        return _read_page(pdf.pages[0], ocr, seen)


def _is_blank(page) -> bool:
    return not (page.images or page.curves or page.lines or page.rects)


def _read_page(page, ocr: OcrEngine | None, seen_pictures: set | None = None) -> _Page:
    page = _without_stray_spaces(page)
    ruled = _ruled_tables(page)
    boxes = [box for box, _ in ruled]
    text_page = page.filter(_outside(boxes)) if boxes else page
    words = text_page.extract_words(extra_attrs=["size", "fontname"])
    plain = [_Line(s.text, s.top) for s in segments(words)]
    scan = not ruled and (not plain or _tiny_text_layer(plain))
    whole_text = " ".join(w["text"] for w in words)
    lost = _unreadable_text(whole_text)
    if lost and ocr is None:  # D106: "(cid:12)(cid:7)" is never searched
        return _Page([], had_text=False, status=quality.OCR_REQUIRED, notes=[_LOST_LETTERS])
    if not lost and ocr is not None and quality.looks_garbled(whole_text):
        read = _ocr_text(page, ocr)  # D106: a wrong letter table gives "Wkh vwxghqw"
        lost = read is not None and quality.is_better_reading(read, whole_text)
    scan = scan or lost
    if not scan or (plain and ocr is None):
        notes: list[str] = []
        seen = seen_pictures if seen_pictures is not None else set()
        pictures = [] if ocr is None else _pictures(page, seen, words, boxes)
        items: list[_Line | _Table] = []
        for item in page_items(words, [*boxes, *pictures]):
            if isinstance(item, FoundTable):
                items.append(_Table([list(r) for r in item.rows]))
            elif not isinstance(item, Seg):
                items.append(_Line(item.text, item.top, item.size, item.bold))
            elif item.box is not None and item.box < len(boxes):
                items.append(ruled[item.box][1])
            elif item.box is not None and ocr is not None:
                box = pictures[item.box - len(boxes)]
                read_lines = _picture_lines(page, box, ocr)
                items += read_lines
                area = (box[2] - box[0]) * (box[3] - box[1])
                if not read_lines and area > _BIG_PICTURE * page.width * page.height:
                    notes.append("A large picture has no text that could be read.")
        if ocr is not None and len(seen) >= _MAX_PICTURES and page.images:
            notes.append("The document has many pictures; some were not read.")
        if ocr is None and scan and page.images:  # "Page 3" over a scan
            return _Page(items, status=quality.OCR_REQUIRED, notes=[_NEEDS_OCR])
        return _Page(items, status=quality.WARNINGS if notes else quality.OK, notes=notes)
    blank = _is_blank(page) and not lost
    if ocr is None and blank:
        return _Page([], had_text=False, notes=[_EMPTY])
    if ocr is None:
        return _Page([], had_text=False, status=quality.OCR_REQUIRED, notes=[_NEEDS_OCR])
    text = _ocr_text(page, ocr)
    lines = list(_ocr_lines(text or ""))
    status, notes = quality.OK, []
    if text is None:
        status, notes = quality.UNREADABLE, ["OCR failed on this page."]
    elif blank and not any(ln.text for ln in lines):
        notes = [_EMPTY]
    elif not any(ln.text for ln in lines):
        status = quality.UNREADABLE
        notes = ["No text was found. The scan may be blank, too faint or not in English."]
    elif _poor_ocr(text):
        status, notes = quality.WARNINGS, ["The scan is hard to read. Compare it with the file."]
    return _Page(lines, is_ocr=True, had_text=False, status=status, notes=notes)


_EMPTY = "The page is empty."
_LOST_LETTERS = "The letters of this page cannot be copied from the file. It needs OCR."
_NEEDS_OCR = "This page is a scan or a picture. It needs OCR, which is turned off."
_BIG_PICTURE = 0.2  # of the page


def _ocr_text(page, ocr: OcrEngine) -> str | None:
    """None when OCR failed."""
    try:
        return ocr(page)
    except OcrError as exc:
        log.warning("ocr_page_failed", page=page.page_number, error=str(exc))
        return None


def _poor_ocr(text: str) -> bool:
    """Less than half of what OCR printed is a word or a number."""
    parts = [w.strip(_WORD_PUNCTUATION) for w in text.split()]
    parts = [w for w in parts if w]
    good = sum(any(c.isdigit() for c in w) or bool(_REAL_WORD.search(w)) for w in parts)
    return len(parts) >= 10 and good < 0.5 * len(parts)


_DATE_IN_LINE = re.compile(
    r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b",
    re.IGNORECASE,
)
# Amounts: "Rs. 500", "₹ 2,000", "INR 750", "500/-" (9C2 DO1, DO3)
_AMOUNT_IN_LINE = re.compile(r"(?:\brs\.?|₹|\binr\b)\s*\d|\d\s*/-", re.IGNORECASE)


def _has_date_or_amount(text: str) -> bool:
    """A line with a date or an amount is content, never a heading or a letterhead."""
    return bool(_DATE_IN_LINE.search(text) or _AMOUNT_IN_LINE.search(text))


_SERIAL_START = re.compile(r"^\d{1,3}[.)]?\s")
_MAX_OCR_ROW_WORDS = 16


def is_ocr_table_row(text: str) -> bool:
    """A scanned table's row (SPEC D9): "1 BHOGI 14-01-2027 THURSDAY". OCR has no table
    structure, so a short line that starts with a serial number and holds a date counts."""
    return (
        bool(_SERIAL_START.match(text))
        and bool(_DATE_IN_LINE.search(text))
        and len(text.split()) <= _MAX_OCR_ROW_WORDS
    )


# D97: "LEVEL - 3: Serious Misconduct", "Part B - Fees": a named part of the document
_NAMED_PART = re.compile(
    r"(?:level|part|section|chapter|annexure|appendix|schedule|stage|category|phase)"
    r"\s*[-\u2013\u2014]?\s*(?:\d{1,2}|[A-Z]|[IVX]{1,4})\s*(?:$|[:\u2013\u2014-]\s*\S)",
    re.IGNORECASE,
)
_OPEN_END = re.compile(
    r"\b(?:a|an|the|or|and|of|to|by|in|on|at|for|with|within|without|from|as|is|be|any|that)$|[/&(]$"
)


def _is_wrapped_item(items: Sequence, at: int) -> bool:
    """D97: "5. Any act of physical assault, threat of" is the first line of a list item, not a
    heading: it ends in the middle, or the next line goes on in small letters."""
    text = items[at].text
    if text.upper() == text or not _SERIAL_START.match(text):
        return False
    after = next((x for x in items[at + 1 :] if not isinstance(x, _Line) or x.text), None)
    goes_on = isinstance(after, _Line) and after.text[:1].islower()
    return goes_on or bool(_OPEN_END.search(text))


def _is_ocr_heading(text: str) -> bool:
    """OCR has no font sizes. A heading is a short line that is numbered ("12. Ragging",
    up to 7 words) or ALL CAPS, made of real words: "VV VV VV" or "a" AP" are not.
    A line with a date is never a heading: in ALL CAPS holiday lists every row would
    otherwise become a section title and vanish from the text (found in Prompt 8A)."""
    if len(text) > _MAX_OCR_HEADING_CHARS or _DATE_IN_LINE.search(text):
        return False
    words = re.findall(r"[A-Za-z]+", text)
    if not words or max(map(len, words)) < 4 or sum(map(len, words)) / len(words) < 3:
        return False
    if _OCR_NUMBERED_HEADING.match(text) and len(text.split()) <= 7:
        return True
    if _NAMED_PART.match(text) and len(text.split()) <= 10 and not _has_date_or_amount(text):
        return True
    return text.upper() == text


def _is_heading(line: _Line, body_size: float, is_ocr: bool) -> bool:
    text = line.text
    if not any(ch.isalpha() for ch in text) or text.endswith((".", ",", ";", ":")):
        return False
    if GAP in text and not is_ocr:  # D81: "Bill to | Bank": two things on one line
        return False
    if is_ocr:
        return _is_ocr_heading(text)
    if len(text) > _MAX_HEADING_CHARS or _has_date_or_amount(text):
        # 9C2 DO1: "Last date for fee payment: 20 March 2026" in bold is a fact, not a
        # heading (a heading only names the section and the AI never saw it as text).
        return False
    bigger = line.size >= body_size * 1.15
    short_bold = line.bold and line.size >= body_size and len(text.split()) <= 12
    return bigger or short_bold


def _goes_on_as_sentence(items: Sequence, at: int) -> bool:
    """D85: a line in the middle of a bold sentence is not a heading: "Transport, etc.) will
    operate in accordance with the" / "university requirements." The lines after it start
    with a small letter, look the same, and end like a sentence. (A long heading also goes on
    with a small letter, but has no full stop at its end.)"""
    line = items[at]
    for after in items[at + 1 :]:
        if (
            not isinstance(after, _Line)
            or not after.text[:1].islower()
            or (after.size, after.bold) != (line.size, line.bold)
            or not 0 < after.top - line.top <= 1.7 * max(line.size, 1.0)
        ):
            return False
        if after.text.endswith((".", ";")):
            return True
        line = after
    return False


def _closes_a_bracket(before: str, text: str) -> bool:
    """D106: "... of the adviser (Ref: 261st" / "Senate Meeting)": the bold second line is the
    end of the bracket, not a heading."""
    first = text.find(")")
    opened = before.rfind("(") > before.rfind(")")
    return opened and first >= 0 and "(" not in text[:first]


def _same_heading(before: tuple[_Line, int], item: _Line, page: int) -> bool:
    """D81: the second line of a heading that is too long for one line."""
    line, at = before
    close = 0 < item.top - line.top <= 1.7 * max(item.size, 1.0)
    alike = line.size == item.size and line.bold == item.bold
    numbered = bool(re.match(r"\d", item.text))
    return at == page and close and alike and not numbered and len(line.text) >= 25


def _letters(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalpha())


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 0.6 * max(len(a), len(b)):
        return False
    return SequenceMatcher(None, a, b).ratio() >= _SIMILAR


_SYNTHETIC = re.compile(re.escape(SYNTHETIC_MARK), re.IGNORECASE)


class _RepeatedLines:
    """Headers, footers and letterheads: lines found on at least half of the pages (3+).

    - Text pages: the first and the last line, compared exactly (digits ignored).
    - OCR pages: every short line, compared by its letters with a similarity score, because
      OCR misreads the letterhead differently on each page ("Demo Nagar", "Demm
      Nagnr") and puts it in a different place (often after the clause-number column).
    """

    def __init__(self, pages: list[_Page]) -> None:
        self.positions: set[tuple[int, float, str]] = set()  # (page index, line top, text)
        self.words: set[str] = set()  # letterhead words, e.g. {"college", "nagar"}
        if len(pages) < 3:
            return
        need = max(3, len(pages) / 2)
        self._find_page_numbers(pages, need)
        exact: dict[str, list[tuple[int, _Line]]] = {}
        fuzzy: list[tuple[str, list[tuple[int, _Line]]]] = []
        for i, page in enumerate(pages):
            # 9G G-E5: the synthetic-document mark is often a footer on every page; it must
            # stay in the text, or the guard (demo_only.is_synthetic_test) never sees it
            lines = [ln for ln in page.lines if ln.text and not _SYNTHETIC.search(ln.text)]
            if not page.is_ocr:
                # by place on the page: with columns the footer is not the last line read
                lines = sorted((x for x in lines if not x.from_picture), key=lambda x: x.top)
                for ln in {id(x): x for x in lines[:1] + lines[-1:]}.values():
                    exact.setdefault(_DIGITS.sub("#", ln.text), []).append((i, ln))
                continue
            for ln in lines:
                key = _letters(ln.text)
                if not 3 <= len(key) <= _LETTERHEAD_MAX_LETTERS:
                    continue
                if _has_date_or_amount(ln.text):
                    continue  # 9C2 DO3: "Date: 12.03.2026" is not "Date: 18.04.2026"
                group = next((members for rep, members in fuzzy if _similar(rep, key)), None)
                if group is None:
                    fuzzy.append((key, [(i, ln)]))
                else:
                    group.append((i, ln))
        for members in [*exact.values(), *(m for _, m in fuzzy)]:
            if len({i for i, _ in members}) >= need:
                for i, ln in members:
                    self.positions.add((i, ln.top, ln.text))
                    self.words.update(
                        w for w in re.findall(r"[a-z]+", ln.text.lower()) if len(w) > 1
                    )

    def _find_page_numbers(self, pages: list[_Page], need: float) -> None:
        """D106: a number alone near the edge of the page that grows by one from page to page.
        It may stand above another footer line, and it would cut a sentence that goes on over
        the page break."""
        by_shift: dict[int, list[tuple[int, float, str]]] = {}
        for i, page in enumerate(pages):
            lines = sorted((x for x in page.lines if x.text), key=lambda x: x.top)
            for ln in {id(x): x for x in lines[:3] + lines[-3:]}.values():
                if ln.text.isdecimal() and len(ln.text) <= 4 and not ln.from_picture:
                    by_shift.setdefault(int(ln.text) - i, []).append((i, ln.top, ln.text))
        for places in by_shift.values():
            if len({i for i, _, _ in places}) >= need:
                self.positions.update(places)

    def __contains__(self, place: tuple[int, float, str]) -> bool:
        return place in self.positions


def _is_junk_ocr_block(text: str, letterhead_words: set[str]) -> bool:
    """A short OCR block (under 20 words) with fewer than 2 real words or numbers, not
    counting letterhead words: a logo, a stamp or a signature ("CRN DARWN Ww N")."""
    words = [w.strip(_WORD_PUNCTUATION) for w in text.split()]
    if len(words) >= _MIN_OCR_BLOCK_WORDS:
        return False
    meaningful = [
        w
        for w in words
        if any(ch.isdigit() for ch in w)
        or (_REAL_WORD.fullmatch(w) and w.lower() not in letterhead_words)
    ]
    return len(meaningful) < 2


def _flush(
    blocks: list[Block],
    buffer: list[str],
    page: int,
    section: str | None,
    is_ocr: bool,
    letterhead_words: set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """Turn the collected lines into one block and empty the buffer. A tiny OCR block that
    is only a logo, stamp or letterhead is dropped."""
    if buffer and is_ocr and _is_junk_ocr_block(" ".join(buffer), letterhead_words):
        buffer.clear()
    if buffer:
        blocks.append(Block("\n".join(buffer), page, section, is_ocr))
        buffer.clear()


def parse_pdf(data: bytes, *, ocr: OcrEngine | None = None) -> ParsedDocument:
    pages: list[_Page] = []
    sizes: Counter[float] = Counter()
    pictures: set = set()  # already read (a letterhead picture on every page)
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                read = _read_upright(page, data, ocr, pictures)
                pages.append(read)
                if not read.is_ocr:
                    for ln in read.lines:
                        if not ln.from_picture:
                            sizes[ln.size] += len(ln.text)
                page.close()  # frees the page's cached objects
    except SoftTimeLimitExceeded:
        raise  # the 5-minute limit must reach the task, not become "unreadable"
    except Exception as exc:  # pdfminer raises many types for broken or locked files
        raise ParseError(unreadable_pdf(exc)) from exc

    body_size = sizes.most_common(1)[0][0] if sizes else 11.0
    repeated = _RepeatedLines(pages)
    junk_words = repeated.words
    blocks: list[Block] = []
    section: str | None = None
    # D80: (columns, title) of the last table, while nothing but tables followed it: a table
    # that goes on over the page break keeps its title
    open_table: tuple[str, str, int] | None = None  # ... and its page
    # D81: a heading with nothing under it yet. If the next line is a heading too, it would
    # vanish ("Norvale Limited" above "Annual Report 2024-25"): then it is kept as text.
    waiting: tuple[_Line, int] | None = None
    outer: str | None = None  # the section before that heading
    # D83: (page, table, column names) of the last table: the next page may go on with it
    last: tuple[int, _Table, list[str | None]] | None = None

    for number, page in enumerate(pages, start=1):
        buffer: list[str] = []
        for at, item in enumerate(page.items):
            if isinstance(item, _Line) and item.from_picture:
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                blocks.append(Block(f"Text in a picture:\n{item.text}", number, section, True))
                waiting = None
            elif isinstance(item, _Table):  # one block per row
                rows, names = item.rows, _header_row(item.rows)
                if last is not None and last[0] == number - 1 and _goes_on(last[1], last[2], item):
                    rows, names = [last[2], *rows], last[2]
                last = (number, item, names) if names else None
                waiting = None
                above = _title_above(buffer[-1]) if buffer else None
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                for row in table_lines(rows):
                    title = row.title or above
                    if row.is_row and title is None and open_table and open_table[0] == row.header:
                        # D86: only over a page break. A second table on the same page with the
                        # same columns is another table ("Holidays" beside "Festivals")
                        title = open_table[1] if open_table[2] < number else None
                    if row.is_row:
                        open_table = (row.header or "", title, number) if title else None
                    blocks.append(
                        Block(row.text, number, section, page.is_ocr, row.is_row, row.header, title)
                    )
            elif page.is_ocr and is_ocr_table_row(item.text):  # D9: a scanned table's row
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                blocks.append(Block(item.text, number, section, True, True, section))
            elif not item.text:  # paragraph break in OCR text
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
            elif (number - 1, item.top, item.text) in repeated:  # header, footer or letterhead
                continue
            elif _is_heading(item, body_size, page.is_ocr) and not (
                _closes_a_bracket(buffer[-1] if buffer else "", item.text)
                or (_is_wrapped_item if page.is_ocr else _goes_on_as_sentence)(page.items, at)
            ):
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                heading = item
                if waiting is not None and _same_heading(waiting, item, number):
                    heading = replace(item, text=f"{waiting[0].text} {item.text}")
                    waiting = None
                before, waiting = waiting, None
                if before is not None:  # D85: the last line of a page is not under the next one
                    under = heading.text[:300] if before[1] == number else outer
                    blocks.append(Block(before[0].text, before[1], under))
                outer, section = section, heading.text[:300]
                waiting = None if page.is_ocr else (heading, number)
                open_table = None
            else:
                buffer.append(item.text)
                open_table = waiting = None
        _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
    if waiting is not None:
        blocks.append(Block(waiting[0].text, waiting[1], section))
    blocks = _whole_words(blocks)
    return ParsedDocument(
        blocks=blocks,
        page_count=len(pages),
        pages_without_text=sum(1 for p in pages if not p.had_text),
        ocr_pages=sum(1 for p in pages if p.is_ocr and any(ln.text for ln in p.lines)),
        ocr_attempted=any(p.is_ocr for p in pages),
        reports=_reports(pages, blocks),
    )


_BROKEN_WORD = re.compile(r"\b([A-Za-z]+)-(\s+)([a-z]+)\b")
_WORD_OR_PAIR = re.compile(r"[A-Za-z]+(?:-[A-Za-z]+)*")
_OWN_HYPHEN = re.compile(r"non|pre|co|self|semi|ex|post|multi|inter|sub|anti|mid", re.I)
# "mid- and end-semester" is no broken word
_AFTER_A_DASH = re.compile(r"and|or|to|the|of|an?|in|on|for|with|is|are")


def _whole_words(blocks: list[Block]) -> list[Block]:
    """D107: a word broken at the end of a line is written whole again ("engi-" + "neering"):
    the search looks for whole words. The document itself decides: "engineering" stands
    somewhere else in it, or "end-semester" does. A word it has nowhere else is joined only at a
    real line end, and "pre-registration" keeps its hyphen."""
    seen: Counter[str] = Counter()
    for b in blocks:
        seen.update(w.lower() for w in _WORD_OR_PAIR.findall(_BROKEN_WORD.sub(" ", b.text)))

    def whole(m: re.Match[str]) -> str:
        first, gap, rest = m.groups()
        joined, pair = first + rest, f"{first}-{rest}"
        if _AFTER_A_DASH.fullmatch(rest):
            return m[0]
        if seen[joined.lower()] or seen[pair.lower()]:
            return joined if seen[joined.lower()] >= seen[pair.lower()] else pair
        if "\n" not in gap:
            return m[0]  # inside a table cell or a heading it can be a dash
        return pair if _OWN_HYPHEN.fullmatch(first) else joined

    def fixed(text: str | None) -> str | None:
        return _BROKEN_WORD.sub(whole, text) if text else text

    return [
        replace(
            b,
            text=fixed(b.text),
            section=fixed(b.section),
            table_header=fixed(b.table_header),  # the same change as in its rows
            table_title=fixed(b.table_title),
        )
        for b in blocks
    ]


def _reports(pages: list[_Page], blocks: list[Block]) -> list[quality.PageReport]:
    """D106: the status of every page: how it was read, and what its text looks like."""
    texts: dict[tuple[int | None, bool], list[str]] = {}
    for block in blocks:
        texts.setdefault((block.page, block.is_table_row), []).append(block.text)
    out = []
    for number, page in enumerate(pages, start=1):
        method = "ocr" if page.is_ocr else "text" if page.had_text else "none"
        report = quality.PageReport(number, page.status, method, list(page.notes))
        quality.check_text(report, texts.get((number, False), []), texts.get((number, True), []))
        out.append(report)
    return out


# --- DOCX --------------------------------------------------------------------------------


def _is_docx_heading(paragraph: Paragraph) -> bool:
    name = (paragraph.style.name if paragraph.style is not None else "") or ""
    return name == "Title" or name.startswith("Heading")


def parse_docx(data: bytes) -> ParsedDocument:
    try:
        document = docx.Document(io.BytesIO(data))
        items = list(document.iter_inner_content())
    except SoftTimeLimitExceeded:
        raise  # 9C2 DO8: a timeout is "took too long", not "damaged"
    except Exception as exc:
        raise ParseError(UNREADABLE) from exc

    blocks: list[Block] = []
    section: str | None = None
    for item in items:
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if not text:
                continue
            if _is_docx_heading(item):
                section = " ".join(text.split())[:300]
            else:
                blocks.append(Block(text, None, section))
        elif isinstance(item, Table):
            rows = [[cell.text for cell in row.cells] for row in item.rows]
            blocks.extend(
                Block(line.text, None, section, False, line.is_row, line.header, line.title)
                for line in table_lines(rows)
            )
    return ParsedDocument(blocks=blocks, page_count=None)
