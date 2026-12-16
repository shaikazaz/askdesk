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

import docx
import pdfplumber
from celery.exceptions import SoftTimeLimitExceeded
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.logging import get_logger
from app.ingest.ocr import OcrError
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

OcrEngine = Callable[[object], str]  # a pdfplumber page -> its text


class ParseError(Exception):
    """The file can never be parsed as it is (no retry helps)."""


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None  # 1-based; None for DOCX (Word files have no fixed pages)
    section: str | None
    is_ocr: bool = False


@dataclass(frozen=True)
class ParsedDocument:
    blocks: list[Block]
    page_count: int | None
    pages_without_text: int = 0  # pages with no selectable text (scans), before OCR
    ocr_pages: int = 0  # of those, pages where OCR found text
    ocr_attempted: bool = False

    def full_text(self) -> list[tuple[int | None, str]]:
        return [(b.page, b.text) for b in self.blocks]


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


def table_rows_to_text(rows: list[list[str | None]]) -> list[str]:
    """One line per row: "Header1: value, Header2: value".

    - The header is the first row with at least two different non-empty cells. Rows above
      it (a table title) are kept as plain text.
    - A None in the first column is a cell merged with the one above (pdfplumber gives None
      for covered cells), so it takes the value from above: "Month: August" stays on every
      row of that month.
    - Empty cells are left out; a repeated header row is skipped.
    """
    filled: list[list[str]] = []
    above_first = ""
    for raw in rows:
        cells = [_clean(c) for c in raw]
        if raw and raw[0] is None and above_first:
            cells[0] = above_first
        if cells and cells[0]:
            above_first = cells[0]
        filled.append(cells)
    filled = [r for r in filled if any(r)]
    if not filled:
        return []

    def distinct(row: list[str]) -> list[str]:
        return list(dict.fromkeys(c for c in row if c))

    header_at = next((i for i, r in enumerate(filled) if len(distinct(r)) >= 2), None)
    if header_at is None:  # one column, or only title rows: plain lines
        return [" ".join(distinct(r)) for r in filled]
    header = filled[header_at]
    lines = [" ".join(distinct(r)) for r in filled[:header_at]]
    body = filled[header_at + 1 :]
    for row in body:
        if row == header:
            continue
        parts = []
        for i, cell in enumerate(row):
            if not cell:
                continue
            name = header[i] if i < len(header) else ""
            parts.append(f"{name}: {cell}" if name and name != cell else cell)
        if parts:
            lines.append(", ".join(parts))
    if not body:  # a header with no rows: keep its text
        lines.append(", ".join(distinct(header)))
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
    tables: list[tuple[float, list[str]]] = field(default_factory=list)  # (top, row texts)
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


def _page_tables(page) -> tuple[list[tuple[float, list[str]]], list[tuple]]:
    """Real tables (2+ rows and 2+ columns) as (top, row texts), and their boxes."""
    found = []
    boxes = []
    for table in page.find_tables():
        rows = table.extract()
        if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
            continue  # a box drawn around a paragraph is not a table
        found.append((float(table.bbox[1]), table_rows_to_text(rows)))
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


def _ocr_lines(text: str) -> list[_Line]:
    """OCR text as lines; a blank line becomes an empty _Line (a paragraph break).
    Lines with fewer than 2 letters or digits are OCR noise (specks, rulings) and dropped."""
    lines = []
    for i, raw in enumerate(text.splitlines()):
        line = " ".join(raw.split())
        if not line:
            lines.append(_Line("", float(i)))
        elif len(_ALNUM.findall(line)) >= 2:
            lines.append(_Line(line, float(i)))
    return lines


def _read_page(page, ocr: OcrEngine | None) -> _Page:
    tables, boxes = _page_tables(page)
    text_page = page.filter(_outside(boxes)) if boxes else page
    lines = _pdf_lines(text_page)
    if lines or tables:
        return _Page(lines, tables)
    if ocr is None:
        return _Page([], had_text=False)
    try:
        text = ocr(page)
    except OcrError as exc:
        log.warning("ocr_page_failed", page=page.page_number, error=str(exc))
        text = ""
    return _Page(_ocr_lines(text), is_ocr=True, had_text=False)


def _is_heading(line: _Line, body_size: float, is_ocr: bool) -> bool:
    text = line.text
    if not any(ch.isalpha() for ch in text) or text.endswith((".", ",", ";", ":")):
        return False
    if is_ocr:  # no font sizes in OCR text: only short ALL-CAPS lines count as headings
        letters = [ch for ch in text if ch.isalpha()]
        return len(text) <= _MAX_OCR_HEADING_CHARS and len(letters) >= 4 and text.upper() == text
    if len(text) > _MAX_HEADING_CHARS:
        return False
    bigger = line.size >= body_size * 1.15
    short_bold = line.bold and line.size >= body_size and len(text.split()) <= 12
    return bigger or short_bold


def _repeated_edge_lines(pages: list[_Page]) -> set[str]:
    """Lines (digits ignored) found at the top or bottom of at least half of the pages."""
    if len(pages) < 3:
        return set()
    seen: Counter[str] = Counter()
    for page in pages:
        lines = [ln for ln in page.lines if ln.text]
        seen.update({_DIGITS.sub("#", ln.text) for ln in (lines[:1] + lines[-1:])})
    return {text for text, n in seen.items() if n >= max(3, len(pages) / 2)}


def _flush(
    blocks: list[Block], buffer: list[str], page: int, section: str | None, is_ocr: bool
) -> None:
    """Turn the collected lines into one block and empty the buffer."""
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
    noise = _repeated_edge_lines(pages)
    blocks: list[Block] = []
    section: str | None = None
    for number, page in enumerate(pages, start=1):
        items: list[tuple[float, _Line | list[str]]] = [(ln.top, ln) for ln in page.lines]
        items += page.tables
        items.sort(key=lambda item: item[0])
        buffer: list[str] = []
        for _top, item in items:
            if isinstance(item, list):  # a table: one block per row
                _flush(blocks, buffer, number, section, page.is_ocr)
                blocks.extend(Block(row, number, section, page.is_ocr) for row in item)
            elif not item.text:  # paragraph break in OCR text
                _flush(blocks, buffer, number, section, page.is_ocr)
            elif _DIGITS.sub("#", item.text) in noise:
                continue
            elif _is_heading(item, body_size, page.is_ocr):
                _flush(blocks, buffer, number, section, page.is_ocr)
                section = item.text[:300]
            else:
                buffer.append(item.text)
        _flush(blocks, buffer, number, section, page.is_ocr)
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
            blocks.extend(Block(text, None, section) for text in table_rows_to_text(rows))
    return ParsedDocument(blocks=blocks, page_count=None)
