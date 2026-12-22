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
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import docx
import pdfplumber
from celery.exceptions import SoftTimeLimitExceeded
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.logging import get_logger
from app.ingest.ocr import OcrError
from app.services.demo_only import SYNTHETIC_MARK
from app.services.files import DOCX_MIME, PDF_MIME

log = get_logger("app.ingest.parsing")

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


def table_lines(rows: list[list[str | None]]) -> list[TableLine]:
    """One line per row: "Header1: value, Header2: value".

    - The header is the first row with at least two different non-empty cells. Rows above
      it (a table title) are kept as plain text.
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
    if not filled:
        return []

    def distinct(row: list[str]) -> list[str]:
        return list(dict.fromkeys(c for c in row if c))

    header_at = next((i for i, r in enumerate(filled) if len(distinct(r)) >= 2), None)
    if header_at is None:  # one column, or only title rows: plain lines
        return [TableLine(" ".join(distinct(r)), False, None) for r in filled]
    header = filled[header_at]
    names = ", ".join(distinct(header))
    lines = [TableLine(" ".join(distinct(r)), False, None) for r in filled[:header_at]]
    above = [" ".join(distinct(r)) for r, t in zip(filled, is_title, strict=True) if t]
    above = above[: sum(is_title[:header_at])]
    title = above[-1] if above else None
    body = filled[header_at + 1 :]
    for at, row in enumerate(body, start=header_at + 1):
        if row == header:
            continue
        if is_title[at] and at + 1 < len(filled):  # the last row is never a title
            title = " ".join(distinct(row))
            lines.append(TableLine(title, False, None))
            continue
        parts = []
        for i, cell in enumerate(row):
            if not cell:
                continue
            name = header[i] if i < len(header) else ""
            parts.append(f"{name}: {cell}" if name and name != cell else cell)
        if parts:
            lines.append(TableLine(", ".join(parts), True, names, title))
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


@dataclass
class _Page:
    lines: list[_Line]
    tables: list[tuple[float, list[TableLine]]] = field(default_factory=list)  # (top, rows)
    is_ocr: bool = False
    had_text: bool = True


def _pdf_lines(page) -> list[_Line]:
    lines = []
    for raw in page.extract_text_lines(return_chars=True, strip=True):
        chars = [c for c in raw["chars"] if c["text"].strip()]
        text = raw["text"].strip()
        if not chars or not text:
            continue
        lines.append(
            _Line(
                text=text,
                top=float(raw["top"]),
                size=round(max(c["size"] for c in chars), 1),
                bold=all("bold" in (c.get("fontname") or "").lower() for c in chars),
            )
        )
    return lines


def _page_tables(page) -> tuple[list[tuple[float, list[TableLine]]], list[tuple]]:
    """Real tables (2+ rows and 2+ columns) as (top, row texts), and their boxes."""
    found = []
    boxes = []
    for table in page.find_tables():
        rows = table.extract()
        if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
            continue  # a box drawn around a paragraph is not a table
        found.append((float(table.bbox[1]), table_lines(rows)))
        boxes.append(table.bbox)
    return found, boxes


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
    if not any(ch.isalpha() for ch in line) and len(line) <= 10 and not _DATE_IN_LINE.search(line):
        return ""  # 9C2 DO2: but a line that is only a date ("12.03.2026") is kept
    return fix_ocr_ordinal_dates(line)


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


def _read_page(page, ocr: OcrEngine | None) -> _Page:
    tables, boxes = _page_tables(page)
    text_page = page.filter(_outside(boxes)) if boxes else page
    lines = _pdf_lines(text_page)
    if tables or (lines and not (ocr is not None and _tiny_text_layer(lines))):
        return _Page(lines, tables)
    if ocr is None:
        return _Page([], had_text=False)
    try:
        text = ocr(page)
    except OcrError as exc:
        log.warning("ocr_page_failed", page=page.page_number, error=str(exc))
        text = ""
    return _Page(_ocr_lines(text), is_ocr=True, had_text=False)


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
    return text.upper() == text


def _is_heading(line: _Line, body_size: float, is_ocr: bool) -> bool:
    text = line.text
    if not any(ch.isalpha() for ch in text) or text.endswith((".", ",", ";", ":")):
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
        self.positions: set[tuple[int, float]] = set()  # (page index, line top)
        self.words: set[str] = set()  # letterhead words, e.g. {"college", "nagar"}
        if len(pages) < 3:
            return
        need = max(3, len(pages) / 2)
        exact: dict[str, list[tuple[int, _Line]]] = {}
        fuzzy: list[tuple[str, list[tuple[int, _Line]]]] = []
        for i, page in enumerate(pages):
            # 9G G-E5: the synthetic-document mark is often a footer on every page; it must
            # stay in the text, or the guard (demo_only.is_synthetic_test) never sees it
            lines = [ln for ln in page.lines if ln.text and not _SYNTHETIC.search(ln.text)]
            if not page.is_ocr:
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
                    self.positions.add((i, ln.top))
                    self.words.update(
                        w for w in re.findall(r"[a-z]+", ln.text.lower()) if len(w) > 1
                    )

    def __contains__(self, place: tuple[int, float]) -> bool:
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
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                read = _read_page(page, ocr)
                pages.append(read)
                if not read.is_ocr:
                    for ln in read.lines:
                        sizes[ln.size] += len(ln.text)
                page.close()  # frees the page's cached objects
    except SoftTimeLimitExceeded:
        raise  # the 5-minute limit must reach the task, not become "unreadable"
    except Exception as exc:  # pdfminer raises many types for broken or locked files
        raise ParseError(UNREADABLE) from exc

    body_size = sizes.most_common(1)[0][0] if sizes else 11.0
    repeated = _RepeatedLines(pages)
    junk_words = repeated.words
    blocks: list[Block] = []
    section: str | None = None
    # D80: (columns, title) of the last table, while nothing but tables followed it: a table
    # that goes on over the page break keeps its title
    open_table: tuple[str, str] | None = None
    for number, page in enumerate(pages, start=1):
        items: list[tuple[float, _Line | list[TableLine]]] = [(ln.top, ln) for ln in page.lines]
        items += page.tables
        items.sort(key=lambda item: item[0])
        buffer: list[str] = []
        for _top, item in items:
            if isinstance(item, list):  # a table: one block per row
                above = _title_above(buffer[-1]) if buffer else None
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                for row in item:
                    title = row.title or above
                    if row.is_row and title is None and open_table and open_table[0] == row.header:
                        title = open_table[1]
                    if row.is_row:
                        open_table = (row.header or "", title) if title else None
                    blocks.append(
                        Block(row.text, number, section, page.is_ocr, row.is_row, row.header, title)
                    )
            elif page.is_ocr and is_ocr_table_row(item.text):  # D9: a scanned table's row
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                blocks.append(Block(item.text, number, section, True, True, section))
            elif not item.text:  # paragraph break in OCR text
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
            elif (number - 1, item.top) in repeated:  # header, footer or letterhead
                continue
            elif _is_heading(item, body_size, page.is_ocr):
                _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
                section = item.text[:300]
                open_table = None
            else:
                buffer.append(item.text)
                open_table = None
        _flush(blocks, buffer, number, section, page.is_ocr, junk_words)
    return ParsedDocument(
        blocks=blocks,
        page_count=len(pages),
        pages_without_text=sum(1 for p in pages if not p.had_text),
        ocr_pages=sum(1 for p in pages if p.is_ocr and any(ln.text for ln in p.lines)),
        ocr_attempted=any(p.is_ocr for p in pages),
    )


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
