"""Write the 9E demo circulars into database/seeds/demo_docs/ (9E E4). FICTIONAL documents in the
layout of a college circular: text letterhead, reference number, date line, subject, numbered
paragraphs,
ruled tables with S. No. / Activity / Date(s) / Day, "Copy to" and a signature block, with
"Fictional document for the AskDesk demo" on every page. Content: scripts/demo_circulars.py.

reportlab is not part of the app; it is installed in a throwaway container:

    docker compose run --rm -v ./database/seeds/demo_docs:/out api sh -c \\
        "uv pip install --python /opt/venv/bin/python reportlab==4.4.4 && \\
         python scripts/make_demo_circulars.py --out /out"
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from scripts import demo_circulars as c
from tests.fixture_builder import build_scanned_pdf

rl_config.invariant = 1  # no creation time or random id: the same content gives the same file

S = {
    "uni": ParagraphStyle(
        "uni", fontName="Times-Bold", fontSize=17, alignment=TA_CENTER, leading=21
    ),
    "place": ParagraphStyle(
        "place", fontName="Times-Roman", fontSize=11, alignment=TA_CENTER, leading=14
    ),
    "title": ParagraphStyle(
        "title", fontName="Times-Bold", fontSize=13, alignment=TA_CENTER, leading=17
    ),
    "body": ParagraphStyle(
        "body",
        fontName="Times-Roman",
        fontSize=12,
        alignment=TA_JUSTIFY,
        leading=15,
        firstLineIndent=30,
        spaceAfter=5,
    ),
    "plain": ParagraphStyle("plain", fontName="Times-Roman", fontSize=12, leading=14.5),
    "subj": ParagraphStyle(
        "subj",
        fontName="Times-Bold",
        fontSize=12,
        leading=15,
        leftIndent=36,
        firstLineIndent=-30,
        spaceAfter=5,
    ),
    "sign": ParagraphStyle(
        "sign", fontName="Times-Bold", fontSize=12, alignment=TA_RIGHT, leading=15
    ),
    "signr": ParagraphStyle(
        "signr", fontName="Times-Roman", fontSize=12, alignment=TA_RIGHT, leading=14
    ),
    "cell": ParagraphStyle("cell", fontName="Times-Roman", fontSize=10.5, leading=13),
    "cellb": ParagraphStyle("cellb", fontName="Times-Bold", fontSize=10.5, leading=13),
    "tiny": ParagraphStyle("tiny", fontName="Times-Roman", fontSize=9.5, leading=11.5),
}


def footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica-Oblique", 7.5)
    canvas.setFillColor(colors.HexColor("#666666"))
    canvas.drawCentredString(A4[0] / 2, 12 * mm, c.FOOTER)
    canvas.drawRightString(A4[0] - 20 * mm, 7 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build(out: Path, name: str, title: str, story: list) -> None:
    SimpleDocTemplate(
        str(out / name),
        pagesize=A4,
        leftMargin=22 * mm,
        rightMargin=22 * mm,
        topMargin=14 * mm,
        bottomMargin=22 * mm,
        title=title,
        author="AskDesk demo (fictional)",
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    print("made", name)


def head(kind: str, nn: int, date: str, heading: str) -> list:
    ref = c.REF.format(kind=kind, nn=nn)
    t = Table(
        [
            [
                Paragraph(f"<b>{ref}</b>", S["plain"]),
                Paragraph(
                    f"<b>Date: {date}</b>",
                    ParagraphStyle("r", parent=S["plain"], alignment=TA_RIGHT),
                ),
            ]
        ],
        colWidths=[110 * mm, 56 * mm],
    )
    t.setStyle(
        TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])
    )
    return [
        Paragraph(c.COLLEGE, S["uni"]),
        Paragraph(c.PLACE, S["place"]),
        Spacer(1, 8),
        t,
        Spacer(1, 10),
        Paragraph(f"<u>{heading}</u>", S["title"]),
        Spacer(1, 8),
    ]


def sign() -> list:
    half = (len(c.COPY_TO) + 1) // 2
    names = [Paragraph(f"{i}. {n}", S["tiny"]) for i, n in enumerate(c.COPY_TO, 1)]
    left, right = (
        names[:half],
        names[half:] + [Paragraph("", S["tiny"])] * (half - len(names[half:])),
    )
    copy = Table([[a, b] for a, b in zip(left, right, strict=True)], colWidths=[83 * mm, 83 * mm])
    copy.setStyle(
        TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0)])
    )
    return [
        Spacer(1, 10),
        Paragraph("Sd/-", S["sign"]),
        Paragraph("Registrar", S["signr"]),
        Paragraph("AskDesk Demo College", S["signr"]),
        Spacer(1, 6),
        Paragraph("<b>Copy to:</b>", S["tiny"]),
        copy,
    ]


def grid(rows: list[list[str]], widths: list[float]) -> Table:
    data = [
        [Paragraph(str(cell), S["cellb"] if r == 0 else S["cell"]) for cell in row]
        for r, row in enumerate(rows)
    ]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8E8E8")),
            ]
        )
    )
    return t


def calendar_rows(items) -> list[list[str]]:
    rows = [["S. No.", "Activity", "Date(s)", "Day"]]
    for i, (what, a, b) in enumerate(items, 1):
        if b:
            rows.append([f"{i}.", what, f"{a} to<br/>{b}", f"{c.day(a)} to<br/>{c.day(b)}"])
        else:
            rows.append([f"{i}.", what, a, c.day(a)])
    return rows


def calendar(out: Path, revised: bool) -> None:
    even = c.EVEN_V2 if revised else c.EVEN_V1
    nn, date = (18, "20.11.2026") if revised else (5, "01.07.2026")
    story = head(
        "Circular", nn, date, "ACADEMIC CALENDAR (REVISED)" if revised else "ACADEMIC CALENDAR"
    )
    story += [
        Paragraph(
            "Sub: Academic Calendar for the Academic Year 2026\u20132027 (B.Tech, all branches) "
            + ("\u2013 Revised \u2013 Reg." if revised else "\u2013 Reg."),
            S["subj"],
        )
    ]
    if revised:
        story += [
            Paragraph(
                "Ref: ADC/Reg. Off/Circular/05/2026\u201327, dated: 01st July 2026", S["subj"]
            ),
            Spacer(1, 4),
            Paragraph(
                "In partial modification of the Academic Calendar cited above, the Even Semester "
                "schedule is revised as given below. The winter break is extended to 10th January "
                "2027 and classes of the Even Semester commence on 11th January 2027. The Odd "
                "Semester schedule is unchanged.",
                S["body"],
            ),
        ]
    else:
        story += [
            Spacer(1, 4),
            Paragraph(
                "The Academic Calendar for the Academic Year 2026\u20132027 is hereby notified "
                "for all B.Tech students. Heads of the Department are requested to plan the "
                "teaching and the assessments accordingly.",
                S["body"],
            ),
        ]
    story += [
        Paragraph("<b>Odd Semester</b>", S["plain"]),
        Spacer(1, 4),
        grid(calendar_rows(c.ODD), [14, 78, 40, 34]),
        PageBreak(),
        Paragraph("<b>Even Semester</b>", S["plain"]),
        Spacer(1, 4),
        grid(calendar_rows(even), [14, 78, 40, 34]),
        Spacer(1, 10),
        Paragraph(
            "<b>1.</b> A minimum of 75% attendance in each course is required to write its "
            "End-Semester Examination (see the Student Attendance Policy).",
            S["plain"],
        ),
        Spacer(1, 4),
        Paragraph(
            "<b>2.</b> Holidays are as per the List of Holidays notified separately.", S["plain"]
        ),
    ]
    story += sign()
    build(
        out,
        "academic-calendar-2026-27-revised.pdf" if revised else "academic-calendar-2026-27.pdf",
        "Academic Calendar 2026-27" + (" (Revised)" if revised else ""),
        story,
    )


def holidays(out: Path) -> None:
    rows = [["S. No.", "Occasion", "Date", "Day"]]
    rows += [
        [f"{i}.", what, date, c.day(date)] for i, (what, date) in enumerate(c.HOLIDAYS_2027, 1)
    ]
    story = head("Circular", 21, "01.12.2026", "CIRCULAR")
    story += [
        Paragraph("Sub: List of Holidays for the Calendar Year 2027 \u2013 Reg.", S["subj"]),
        Spacer(1, 4),
        Paragraph(
            "The following days are declared holidays for the students and staff of the College "
            "in the calendar year 2027. Second Saturdays and Sundays are holidays as usual.",
            S["body"],
        ),
        grid(rows, [14, 72, 40, 40]),
        Spacer(1, 8),
        Paragraph(
            "If a holiday is moved by the Government, a separate circular will be issued.",
            S["body"],
        ),
    ]
    story += sign()
    build(out, "holidays-2027.pdf", "List of Holidays 2027", story)


def corrigendum(out: Path) -> None:
    rows = [
        ["S. No.", "Occasion", "Printed as", "Read as", "Day"],
        ["6.", "Ugadi", c.UGADI_PRINTED, c.UGADI_CORRECT, c.day(c.UGADI_CORRECT)],
    ]
    story = head("Circular", 22, "10.12.2026", "CORRIGENDUM")
    story += [
        Paragraph("Sub: Corrigendum to the List of Holidays 2027 \u2013 Reg.", S["subj"]),
        Paragraph(
            "Ref: ADC/Reg. Off/Circular/21/2026\u201327, dated: 01st December 2026 "
            "(List of Holidays 2027)",
            S["subj"],
        ),
        Spacer(1, 4),
        Paragraph(
            f"In the List of Holidays 2027 circulated vide the reference cited above, the date of "
            f"Ugadi was printed as {c.UGADI_PRINTED} ({c.day(c.UGADI_PRINTED)}). It may be read as "
            f"{c.UGADI_CORRECT} ({c.day(c.UGADI_CORRECT)}).",
            S["body"],
        ),
        grid(rows, [14, 46, 34, 34, 38]),
        Spacer(1, 8),
        Paragraph("All other holidays remain unchanged.", S["body"]),
    ]
    story += sign()
    build(out, "holidays-2027-corrigendum.pdf", "Corrigendum to the List of Holidays 2027", story)


def lab_exams(out: Path, branch: str, labs, nn: int, name: str) -> None:
    rows = [["S. No.", "Laboratory", "Date", "Day", "Session"]]
    rows += [[f"{i}.", lab, date, c.day(date), s] for i, (lab, date, s) in enumerate(labs, 1)]
    full = {"ECE": "Electronics and Communication Engineering", "ME": "Mechanical Engineering"}[
        branch
    ]
    story = head("Circular", nn, "10.12.2026", "CIRCULAR")
    story += [
        Paragraph(
            f"Sub: Laboratory End Examinations, Odd Semester AY 2026\u20132027 "
            f"\u2013 B.Tech {branch} \u2013 Reg.",
            S["subj"],
        ),
        Spacer(1, 4),
        Paragraph(
            f"The Laboratory End Examinations of the Odd Semester for the students of B.Tech "
            f"{full} ({branch}) will be held as per the schedule below. This circular applies only "
            f"to {branch} students; other branches will receive their own schedule.",
            S["body"],
        ),
        grid(rows, [14, 70, 28, 28, 26]),
        Spacer(1, 8),
        Paragraph(
            "<b>1.</b> Sessions: Forenoon (FN) 09:30 AM to 12:30 PM; Afternoon (AN) 02:00 PM to "
            "05:00 PM.",
            S["plain"],
        ),
        Spacer(1, 4),
        Paragraph(
            "<b>2.</b> Students must bring their laboratory record, signed by the lab in-charge. "
            "Students without a signed record will not be allowed to write the examination.",
            S["plain"],
        ),
        Spacer(1, 4),
        Paragraph(
            "<b>3.</b> Students who are absent for a laboratory examination will appear in the "
            "supplementary examination window.",
            S["plain"],
        ),
    ]
    story += sign()
    build(out, name, f"Laboratory End Examinations - B.Tech {branch}", story)


def attendance(out: Path) -> None:
    story = head("Circular", 8, "15.07.2026", "STUDENT ATTENDANCE POLICY")
    story += [
        Paragraph(
            "Sub: Student Attendance Policy for the Academic Year 2026\u20132027 \u2013 Reg.",
            S["subj"],
        ),
        Spacer(1, 4),
        Paragraph(
            "<b>1. Minimum attendance.</b> A student must have at least 75% attendance in each "
            "course to write the End-Semester Examination of that course. Attendance is counted "
            "course by course, not as an average.",
            S["body"],
        ),
        Paragraph(
            "<b>2. Condonation.</b> A student with attendance between 65% and 75% in a course may "
            "apply for condonation on medical grounds only, with a medical certificate and a fee "
            "of Rs. 500 per course, within 7 days of the publication of the attendance shortage "
            "list.",
            S["body"],
        ),
        Paragraph(
            "<b>3. Detention.</b> A student with less than 65% attendance in a course is detained "
            "in that course and must register for it again in a later semester.",
            S["body"],
        ),
        Paragraph(
            "<b>4. On-duty (OD).</b> Days spent on college events with the prior approval of the "
            "Head of the Department are counted as present.",
            S["body"],
        ),
        Paragraph(
            "<b>5. Medical leave (ML).</b> Medical leave is not counted as present; it is "
            "considered only for condonation under item 2.",
            S["body"],
        ),
        Paragraph(
            "<b>6. Example.</b> If 40 classes are held in a course, a student must attend at "
            "least 30 of them (75%).",
            S["body"],
        ),
    ]
    story += sign()
    build(out, "attendance-policy-2026-27.pdf", "Student Attendance Policy 2026-27", story)


def bus_scan(out: Path) -> None:
    (out / "bus-timings-2026.pdf").write_bytes(build_scanned_pdf([c.BUS_LINES], font_px=30))
    print("made bus-timings-2026.pdf (scanned)")


def write_manifest(out: Path) -> None:
    """demo_docs.json comes from make_demo_docs.manifest() (one source for every test)."""
    from scripts import make_demo_docs

    text = json.dumps(make_demo_docs.manifest(), indent=2) + "\n"
    (out / "demo_docs.json").write_text(text, encoding="utf-8")
    print("updated demo_docs.json")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    out = Path(parser.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    calendar(out, revised=False)
    calendar(out, revised=True)
    holidays(out)
    corrigendum(out)
    lab_exams(out, "ECE", c.ECE_LABS, 24, "ece-lab-exams-2026.pdf")
    lab_exams(out, "ME", c.ME_LABS, 25, "me-lab-exams-2026.pdf")
    attendance(out)
    bus_scan(out)
    write_manifest(out)


if __name__ == "__main__":
    main()
