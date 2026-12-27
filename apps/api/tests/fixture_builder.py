"""Builds small, public PDF and DOCX files for tests. No file from private/ is ever used.

    build_pdf([[Para("Title", size=18, bold=True), Para("Body text ...")], [...page 2...]])
    build_docx([("h1", "Rules"), ("p", "Body ..."), ("table", [["Day", "Exam"], ...])])

Run `python -m tests.fixture_builder` to (re)write the committed files in tests/fixtures
at the repo root (FIXTURES_DIR inside Docker).
"""

import io
import os
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

import docx

API_DIR = Path(__file__).resolve().parents[1]


def fixtures_dir() -> Path:
    """Repo-root tests/fixtures. Inside Docker, docker compose mounts it at FIXTURES_DIR."""
    explicit = os.environ.get("FIXTURES_DIR")
    if explicit:
        return Path(explicit)
    return API_DIR.parent.parent / "tests" / "fixtures"


@dataclass(frozen=True)
class Para:
    text: str
    size: float = 11
    bold: bool = False


@dataclass(frozen=True)
class Grid:
    """A ruled table on a PDF page (SPEC C6 tests). Put it in a page list like a Para."""

    rows: list[list[str]]
    col_width: float = 150
    row_height: float = 20
    size: float = 10
    open_top: bool = False  # no line above the first row (cut by a page break)
    open_bottom: bool = False
    x: float = 72  # left edge
    beside: bool = False  # next to the table before it, not under it
    # a row given as a tuple with one text is one cell merged over all columns


@dataclass(frozen=True)
class Draw:
    """Raw drawing commands: coloured boxes, turned text, columns (D106)."""

    ops: str


def write_at(x: float, y: float, text: str, *, turn: str = "1 0 0 1") -> str:
    """One line of text at a place; turn "0 1 -1 0" is written from bottom to top."""
    return f"BT /F1 11 Tf {turn} {x:g} {y:g} Tm ({text}) Tj ET"


def _pdf_escape(text: str) -> bytes:
    raw = text.encode("cp1252")  # WinAnsiEncoding, the standard PDF font encoding
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _grid_ops(grid: "Grid", y: float) -> tuple[list[bytes], float]:
    """Draw a ruled table (cell borders + text). pdfplumber finds tables by these lines."""
    out = [b"0.5 w"]
    columns = max(len(row) for row in grid.rows)
    for r, row in enumerate(grid.rows):
        bottom = y - (r + 1) * grid.row_height
        width = grid.col_width * (columns if isinstance(row, tuple) else 1)
        for c, cell in enumerate(row):
            x = grid.x + c * width
            top, right = bottom + grid.row_height, x + width
            no_top = grid.open_top and r == 0
            no_bottom = grid.open_bottom and r == len(grid.rows) - 1
            if no_top or no_bottom:  # only the column lines and the other end
                sides = [(x, bottom, x, top), (right, bottom, right, top)]
                sides += [] if no_top else [(x, top, right, top)]
                sides += [] if no_bottom else [(x, bottom, right, bottom)]
                out += [b"%g %g m %g %g l S" % side for side in sides]
            else:
                out.append(b"%g %g %g %g re S" % (x, bottom, width, grid.row_height))
            if cell:
                out.append(
                    b"BT /F1 %g Tf %g %g Td (%s) Tj ET"
                    % (grid.size, x + 4, bottom + 6, _pdf_escape(cell))
                )
    return out, y - len(grid.rows) * grid.row_height - 20


def _page_stream(paras: list) -> bytes:
    out = []
    y = above = 760.0
    for para in paras:
        if isinstance(para, Draw):
            out.append(para.ops.encode("cp1252"))
            continue
        if isinstance(para, Grid):
            start, under = (above, y) if para.beside else (y, y)
            above = start
            ops, y = _grid_ops(para, start)
            y = min(y, under)
            out.extend(ops)
            continue
        width = int(85 * 11 / para.size)  # Helvetica: about 85 characters per line at 11 pt
        lines = para.text.split("\n") if "\n" in para.text else textwrap.wrap(para.text, width)
        for line in lines or [""]:
            if y < 50:
                raise ValueError("too much text for one page")
            font = "F2" if para.bold else "F1"
            out.append(
                b"BT /%s %g Tf 72 %g Td (%s) Tj ET"
                % (font.encode(), para.size, y, _pdf_escape(line))
            )
            y -= para.size * 1.5
        y -= para.size * 0.5  # paragraph gap
    return b"\n".join(out)


def build_pdf(pages: list[list]) -> bytes:
    """A valid PDF with real (selectable) text. An empty page list item = a page with no text."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # /Pages, filled in below
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for paras in pages:
        stream = _page_stream(paras)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        content_id = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>" % content_id
        )
        kids.append(len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(b"%d 0 obj\n%s\nendobj\n" % (number, body))
    xref = buf.tell()
    buf.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        buf.write(b"%010d 00000 n \n" % off)
    buf.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    )
    return buf.getvalue()


def build_scanned_pdf(pages: list[list[str]], *, dpi: int = 200, font_px: int = 40) -> bytes:
    """A PDF whose pages are only pictures of text, like a scan: no selectable text at all.
    Each string is one line of text drawn on a white A4-sized image."""
    from PIL import Image, ImageDraw, ImageFont  # Pillow comes with pdfplumber

    font = ImageFont.load_default(size=font_px)
    images = []
    for lines in pages:
        image = Image.new("L", (int(8.27 * dpi), int(11.69 * dpi)), 255)
        draw = ImageDraw.Draw(image)
        y = 150
        for line in lines:
            if line:
                draw.text((150, y), line, fill=0, font=font)
            y += int(font_px * 1.7)
        images.append(image)
    buf = io.BytesIO()
    images[0].save(buf, "PDF", resolution=dpi, save_all=True, append_images=images[1:])
    return buf.getvalue()


def merge_pdfs(*pdfs: bytes) -> bytes:
    """One PDF with the pages of all the given PDFs, in order (e.g. text page + scanned page)."""
    import pypdfium2 as pdfium  # comes with pdfplumber

    merged = pdfium.PdfDocument.new()
    for data in pdfs:
        merged.import_pages(pdfium.PdfDocument(data))
    buf = io.BytesIO()
    merged.save(buf)
    return buf.getvalue()


def build_docx(items: list[tuple]) -> bytes:
    """items: ("title", text) | ("h1"/"h2", text) | ("p", text) | ("table", [[cell, ...], ...])."""
    document = docx.Document()
    for kind, value in items:
        if kind == "title":
            document.add_heading(value, level=0)
        elif kind in ("h1", "h2"):
            document.add_heading(value, level=int(kind[1]))
        elif kind == "p":
            document.add_paragraph(value)
        elif kind == "table":
            table = document.add_table(rows=len(value), cols=len(value[0]))
            for r, row in enumerate(value):
                for c, cell in enumerate(row):
                    table.cell(r, c).text = cell
        else:
            raise ValueError(kind)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


# --- The committed public fixtures (made-up college, made-up rules) -------------------------

COLLEGE = "Sunrise Institute of Technology"


def exam_rules_pdf(version: int) -> bytes:
    attendance = "75" if version == 1 else "80"
    hall_ticket_days = "3" if version == 1 else "5"
    date = "2025-07-01" if version == 1 else "2025-12-01"
    return build_pdf(
        [
            [
                Para(f"{COLLEGE}: Examination Rules", size=18, bold=True),
                Para(f"Issued on {date}. Applies to all B.Tech students."),
                Para("1. Eligibility", size=14, bold=True),
                Para(
                    f"Students need at least {attendance}% attendance in each course to sit the "
                    "end-semester examination. Students below this limit must apply to the Dean "
                    "for condonation. Medical certificates must be submitted within 7 days of "
                    "the absence."
                ),
                Para("2. Hall tickets", size=14, bold=True),
                Para(
                    f"Hall tickets are issued {hall_ticket_days} days before the first "
                    "examination. Collect them from the department office between 10 a.m. and "
                    "4 p.m. A student without a hall ticket cannot enter the examination hall."
                ),
            ],
            [
                Para("3. Conduct in the examination hall", size=14, bold=True),
                Para(
                    "Mobile phones, smart watches and notes are not allowed in the examination "
                    "hall. Students must be seated 15 minutes before the start. Nobody may leave "
                    "during the first 30 minutes. Malpractice is reported to the examination "
                    "committee, which decides the penalty."
                ),
                Para("4. Results and revaluation", size=14, bold=True),
                Para(
                    "Results are published on the student portal within 30 days. A student may "
                    "apply for revaluation within 10 days of the results. The fee is Rs. 500 per "
                    "course."
                ),
            ],
        ]
    )


def library_handbook_docx() -> bytes:
    return build_docx(
        [
            ("title", f"{COLLEGE}: Library Handbook"),
            ("p", "This handbook explains how to use the central library."),
            ("h1", "Opening hours"),
            (
                "p",
                "The library is open from 8 a.m. to 10 p.m. on working days. On Sundays it opens "
                "from 10 a.m. to 4 p.m. It is closed on public holidays.",
            ),
            ("h1", "Borrowing books"),
            (
                "p",
                "Undergraduate students may borrow 4 books for 14 days. A book can be renewed "
                "twice if nobody has reserved it. The fine for a late book is Rs. 2 per day.",
            ),
            ("h2", "Loan limits"),
            (
                "table",
                [
                    ["Member", "Books", "Days"],
                    ["Undergraduate", "4", "14"],
                    ["Postgraduate", "6", "30"],
                    ["Faculty", "10", "90"],
                ],
            ),
        ]
    )


def academic_calendar_pdf() -> bytes:
    """A text PDF with a ruled table, like the academic calendars (SPEC C6 tables)."""
    return build_pdf(
        [
            [
                Para(f"{COLLEGE}: Academic Calendar 2025-26", size=16, bold=True),
                Para("Odd semester dates for all B.Tech programmes."),
                Grid(
                    [
                        ["Date", "Day", "Event"],
                        ["14 Jul 2025", "Monday", "Classes begin"],
                        ["15 Aug 2025", "Friday", "Independence Day holiday"],
                        ["22 Sep 2025", "Monday", "Mid-semester exams begin"],
                        ["17 Nov 2025", "Monday", "End-semester exams begin"],
                    ]
                ),
                Para("Dates may change. Check the notice board for updates."),
            ]
        ]
    )


def holiday_list_scan_pdf() -> bytes:
    """A scanned one-page holiday list: only a picture of text (SPEC C6 OCR)."""
    return build_scanned_pdf(
        [
            [
                "HOLIDAY LIST 2025",
                "",
                "The college is closed on these days.",
                "Republic Day on 26 January.",
                "Independence Day on 15 August.",
                "Gandhi Jayanti on 2 October.",
            ]
        ]
    )


FIXTURE_FILES = {
    "exam_rules_v1.pdf": lambda: exam_rules_pdf(1),
    "exam_rules_v2.pdf": lambda: exam_rules_pdf(2),
    "library_handbook.docx": library_handbook_docx,
    "academic_calendar_table.pdf": academic_calendar_pdf,
    "holiday_list_scan.pdf": holiday_list_scan_pdf,
}


def main(force: bool = False) -> None:
    """Write missing fixture files (all of them with --force)."""
    target = fixtures_dir()
    target.mkdir(parents=True, exist_ok=True)
    for name, make in FIXTURE_FILES.items():
        path = target / name
        if path.exists() and not force:
            continue
        path.write_bytes(make())
        print(f"wrote {path}")


if __name__ == "__main__":
    main(force="--force" in sys.argv)
