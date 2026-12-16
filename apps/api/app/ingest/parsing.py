"""Turns a stored file into text blocks with their page and section (SPEC C2).

- PDF: pdfplumber, one page at a time (each page is released after use: low memory).
  A line counts as a heading when its font is clearly bigger than the body text, or it is
  a short bold line. Lines repeated at the top or bottom of most pages (running headers,
  "Page 3 of 9") are dropped.
- DOCX: python-docx, in document order. Heading and Title styles start a new section.
  Each table row becomes one block ("cell | cell | cell"), so rows are never cut apart.

Errors raise ParseError with a message staff can read; the caller marks the document failed.
"""

import io
import re
from collections import Counter
from dataclasses import dataclass

import docx
import pdfplumber
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.services.files import DOCX_MIME, PDF_MIME

NO_TEXT = "No selectable text was found. The file may be a scan or a photo; OCR is not turned on."
UNREADABLE = "The file could not be read. It may be damaged or password-protected."

_MAX_HEADING_CHARS = 120
_DIGITS = re.compile(r"\d+")


class ParseError(Exception):
    """The file can never be parsed as it is (no retry helps)."""


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None  # 1-based; None for DOCX (Word files have no fixed pages)
    section: str | None


@dataclass(frozen=True)
class ParsedDocument:
    blocks: list[Block]
    page_count: int | None
    pages_without_text: int = 0

    def full_text(self) -> list[tuple[int | None, str]]:
        return [(b.page, b.text) for b in self.blocks]


def parse_document(data: bytes, mime_type: str) -> ParsedDocument:
    if mime_type == PDF_MIME:
        parsed = parse_pdf(data)
    elif mime_type == DOCX_MIME:
        parsed = parse_docx(data)
    else:
        raise ParseError(f"Unsupported file type: {mime_type}")
    if not any(b.text.strip() for b in parsed.blocks):
        raise ParseError(NO_TEXT)
    return parsed


# --- PDF ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Line:
    text: str
    size: float
    bold: bool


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
                size=round(max(c["size"] for c in chars), 1),
                bold=all("bold" in (c.get("fontname") or "").lower() for c in chars),
            )
        )
    return lines


def _is_heading(line: _Line, body_size: float) -> bool:
    text = line.text
    if len(text) > _MAX_HEADING_CHARS or not any(ch.isalpha() for ch in text):
        return False
    if text.endswith((".", ",", ";")):
        return False
    bigger = line.size >= body_size * 1.15
    short_bold = line.bold and line.size >= body_size and len(text.split()) <= 12
    return bigger or short_bold


def _repeated_edge_lines(pages: list[list[_Line]]) -> set[str]:
    """Lines (digits ignored) found at the top or bottom of at least half of the pages."""
    if len(pages) < 3:
        return set()
    seen: Counter[str] = Counter()
    for lines in pages:
        edges = {_DIGITS.sub("#", ln.text) for ln in (lines[:1] + lines[-1:])}
        seen.update(edges)
    return {text for text, n in seen.items() if n >= max(3, len(pages) / 2)}


def parse_pdf(data: bytes) -> ParsedDocument:
    pages: list[list[_Line]] = []
    sizes: Counter[float] = Counter()
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                lines = _pdf_lines(page)
                pages.append(lines)
                for ln in lines:
                    sizes[ln.size] += len(ln.text)
                page.close()  # frees the page's cached objects
    except Exception as exc:  # pdfminer raises many types for broken or locked files
        raise ParseError(UNREADABLE) from exc

    body_size = sizes.most_common(1)[0][0] if sizes else 11.0
    noise = _repeated_edge_lines(pages)
    blocks: list[Block] = []
    section: str | None = None
    empty_pages = 0
    for number, lines in enumerate(pages, start=1):
        if not lines:
            empty_pages += 1
        buffer: list[str] = []
        for ln in lines:
            if _DIGITS.sub("#", ln.text) in noise:
                continue
            if _is_heading(ln, body_size):
                if buffer:
                    blocks.append(Block("\n".join(buffer), number, section))
                    buffer = []
                section = ln.text[:300]
            else:
                buffer.append(ln.text)
        if buffer:
            blocks.append(Block("\n".join(buffer), number, section))
    return ParsedDocument(blocks=blocks, page_count=len(pages), pages_without_text=empty_pages)


# --- DOCX --------------------------------------------------------------------------------


def _is_docx_heading(paragraph: Paragraph) -> bool:
    name = (paragraph.style.name if paragraph.style is not None else "") or ""
    return name == "Title" or name.startswith("Heading")


def _row_text(row) -> str:
    cells: list[str] = []
    for cell in row.cells:
        text = " ".join(cell.text.split())
        if not cells or cells[-1] != text:  # merged cells repeat their text: keep it once
            cells.append(text)
    return " | ".join(c for c in cells if c)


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
            for row in item.rows:
                text = _row_text(row)
                if text:
                    blocks.append(Block(text, None, section))
    return ParsedDocument(blocks=blocks, page_count=None)
