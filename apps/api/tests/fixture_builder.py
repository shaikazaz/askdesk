"""Builds small, public PDF and DOCX files for tests. No file from private/ is ever used.

    build_pdf([[Para("Title", size=18, bold=True), Para("Body text ...")], [...page 2...]])
    build_docx([("h1", "Rules"), ("p", "Body ..."), ("table", [["Day", "Exam"], ...])])

Run `python -m tests.fixture_builder` to (re)write the committed files in tests/fixtures
at the repo root (FIXTURES_DIR inside Docker).
"""

import io
import os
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


def _pdf_escape(text: str) -> bytes:
    raw = text.encode("cp1252")  # WinAnsiEncoding, the standard PDF font encoding
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _page_stream(paras: list[Para]) -> bytes:
    out = []
    y = 760.0
    for para in paras:
        width = int(85 * 11 / para.size)  # Helvetica: about 85 characters per line at 11 pt
        for line in textwrap.wrap(para.text, width) or [""]:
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


def build_pdf(pages: list[list[Para]]) -> bytes:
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


FIXTURE_FILES = {
    "exam_rules_v1.pdf": lambda: exam_rules_pdf(1),
    "exam_rules_v2.pdf": lambda: exam_rules_pdf(2),
    "library_handbook.docx": library_handbook_docx,
}


def main() -> None:
    target = fixtures_dir()
    target.mkdir(parents=True, exist_ok=True)
    for name, make in FIXTURE_FILES.items():
        (target / name).write_bytes(make())
        print(f"wrote {target / name}")


if __name__ == "__main__":
    main()
