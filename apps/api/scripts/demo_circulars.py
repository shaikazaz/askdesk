"""The 9E demo circulars as data (9E E4). Everything is FICTIONAL: "AskDesk Demo College" does
not exist; no real person, office address, logo or reference format is used. Every weekday is
computed from its date, never typed.

make_demo_circulars.py renders these with reportlab; tests/test_demo_circulars.py checks the
dates and weekdays, and (in CI) the rendered PDFs.
"""

import datetime as dt

COLLEGE = "ASKDESK DEMO COLLEGE"
PLACE = "Demo Nagar - 500 000 (fictional)"
FOOTER = "Fictional document for the AskDesk demo. AskDesk Demo College does not exist."
REF = "ADC/Reg. Off/{kind}/{nn:02d}/2026\u201327"
COPY_TO = [
    "Dean (Academics)",
    "Controller of Examinations",
    "All Heads of the Department",
    "All Faculty Members",
    "All Students",
    "File",
]


def d(text: str) -> dt.date:
    return dt.datetime.strptime(text, "%d.%m.%Y").date()


def day(text: str) -> str:
    return d(text).strftime("%A")


def long_date(text: str) -> str:
    x = d(text)
    n = x.day
    suffix = "th" if 11 <= n <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n:02d}{suffix} {x.strftime('%B %Y')}"


# --- Academic Calendar 2026-27 and its revision --------------------------------------------

ODD = [
    ("Commencement of Classes (Odd Semester)", "20.07.2026", None),
    ("Last Date for Course Add / Drop", "31.07.2026", None),
    ("Mid-Term Examinations", "14.09.2026", "19.09.2026"),
    ("Last Day of Teaching", "20.11.2026", None),
    ("End-Semester Examinations", "30.11.2026", "12.12.2026"),
    ("Laboratory End Examinations", "21.12.2026", "24.12.2026"),
]
EVEN_V1 = [
    ("Winter Break for Students", "26.12.2026", "03.01.2027"),
    ("Commencement of Classes (Even Semester)", "04.01.2027", None),
    ("Mid-Term Examinations", "22.02.2027", "27.02.2027"),
    ("Last Day of Teaching", "23.04.2027", None),
    ("End-Semester Examinations", "03.05.2027", "15.05.2027"),
    ("Declaration of Results", "07.06.2027", None),
    ("Summer Term", "14.06.2027", "10.07.2027"),
]
EVEN_V2 = [
    ("Winter Break for Students", "26.12.2026", "10.01.2027"),
    ("Commencement of Classes (Even Semester)", "11.01.2027", None),
    ("Mid-Term Examinations", "01.03.2027", "06.03.2027"),
    ("Last Day of Teaching", "30.04.2027", None),
    ("End-Semester Examinations", "10.05.2027", "22.05.2027"),
    ("Declaration of Results", "14.06.2027", None),
    ("Summer Term", "21.06.2027", "17.07.2027"),
]

# --- Holidays 2027 and the corrigendum ------------------------------------------------------

HOLIDAYS_2027 = [
    ("New Year's Day", "01.01.2027"),
    ("Sankranti", "14.01.2027"),
    ("Republic Day", "26.01.2027"),
    ("Holi", "22.03.2027"),
    ("Good Friday", "26.03.2027"),
    ("Ugadi", "08.04.2027"),  # printed wrongly: the corrigendum makes it 07.04.2027
    ("Independence Day", "15.08.2027"),
    ("Gandhi Jayanti", "02.10.2027"),
    ("Dussehra", "09.10.2027"),
    ("Deepavali", "29.10.2027"),
    ("Christmas", "25.12.2027"),
]
UGADI_PRINTED, UGADI_CORRECT = "08.04.2027", "07.04.2027"

# --- Branch circulars (9E E1) --------------------------------------------------------------

ECE_LABS = [
    ("Electronic Devices and Circuits Lab", "21.12.2026", "FN"),
    ("Digital Logic Design Lab", "22.12.2026", "FN"),
    ("Signals and Systems Lab", "23.12.2026", "AN"),
    ("Microprocessors and Interfacing Lab", "24.12.2026", "FN"),
]
ME_LABS = [
    ("Workshop Practice", "21.12.2026", "AN"),
    ("Fluid Mechanics Lab", "22.12.2026", "FN"),
    ("Thermal Engineering Lab", "23.12.2026", "FN"),
]

# --- Bus timings (the scanned notice, OCR) ------------------------------------------------

BUS_LINES = [
    "ASKDESK DEMO COLLEGE - TRANSPORT OFFICE",
    "NOTICE: College Bus Timings from 03.08.2026",
    "Route 1 (City Bus Stand): leaves Gate 1 at 7:30 AM, reaches college 8:20 AM.",
    "Route 2 (Railway Station): leaves Gate 1 at 7:45 AM, reaches college 8:25 AM.",
    "Evening return: all buses leave the college at 4:45 PM.",
    "On Saturdays buses return at 1:15 PM.",
    "Bus pass fee: Rs. 9,000 for the year. Pay at the Accounts Office.",
    "Fictional document for the AskDesk demo.",
]


def all_dated_rows() -> list[tuple[str, str]]:
    """Every (label, dd.mm.yyyy) shown with a weekday, for the date test."""
    rows = []
    for label, a, b in ODD + EVEN_V1 + EVEN_V2:
        rows.append((label, a))
        if b:
            rows.append((label, b))
    rows += [*HOLIDAYS_2027, ("Ugadi (correct)", UGADI_CORRECT)]
    rows += [(lab, date) for lab, date, _ in ECE_LABS + ME_LABS]
    return rows


# The "Try these" questions: one per feature, answered by seeded verified answers (0 LLM
# calls). Every answer is written from the documents above; dates carry computed weekdays.
TRY_THESE = [
    {
        "question": "When should I reach the exam hall?",
        "answer": "Reach the examination hall 45 minutes before the "
        "exam starts. If you arrive more "
        "than 10 minutes after the start, you can't write the exam. (Revised rules of 15 Jun 2026; "
        "the earlier rules said 30 minutes.)",
        "sources": ["exam-rules-2026-revised.pdf"],
        "feature": "versions",
    },
    {
        "question": "When do Even Semester classes start?",
        "answer": f"Even Semester classes start on 11 January 2027 "
        f"({day('11.01.2027')}). The revised "
        "Academic Calendar (Circular 18, 20 Nov 2026) moved this from 4 January 2027; the winter "
        "break now runs until 10 January 2027.",
        "sources": ["academic-calendar-2026-27-revised.pdf"],
        "feature": "revised calendar",
    },
    {
        "question": "Is Ugadi 2027 on 8 April?",
        "answer": f"No. The corrigendum (Circular 22, 10 Dec 2026) "
        f"corrects the List of Holidays 2027: "
        f"Ugadi is on 7 April 2027 ({day(UGADI_CORRECT)}), not 8 April.",
        "sources": ["holidays-2027-corrigendum.pdf"],
        "feature": "corrigendum",
    },
    {
        "question": "When are the ECE lab exams?",
        "answer": f"The ECE laboratory end examinations run from 21 "
        f"December 2026 ({day('21.12.2026')}) "
        f"to 24 December 2026 ({day('24.12.2026')}). Bring your lab record signed by the lab "
        "in-charge. This circular is for B.Tech ECE students.",
        "sources": ["ece-lab-exams-2026.pdf"],
        "feature": "branch",
    },
    {
        "question": "attendance kitna chahiye exam likhne ke liye?",
        "answer": "You need at least 75% attendance in each course to write its end-semester exam. "
        "Between 65% and 75%, you can ask for condonation on "
        "medical grounds with a certificate and "
        "a fee of Rs. 500 per course. Below 65% you are detained in that course.",
        "sources": ["attendance-policy-2026-27.pdf"],
        "feature": "Hinglish",
    },
    {
        "question": "40 classes held, how many can I miss?",
        "answer": "With the 75% rule you must attend 30 of the 40 "
        "classes (75% of 40 = 30), so you can "
        "miss at most 10 classes (40 - 30 = 10). Condonation between 65% and 75% is possible only "
        "on medical grounds.",
        "sources": ["attendance-policy-2026-27.pdf"],
        "feature": "maths",
    },
    {
        "question": "What time does the college bus leave Gate 1?",
        "answer": "Route 1 (City Bus Stand) leaves Gate 1 at 7:30 AM and Route 2 (Railway Station) "
        "at 7:45 AM. In the evening all buses leave the college at 4:45 PM (1:15 PM on Saturdays). "
        "This notice is a scan, so its text was read by OCR.",
        "sources": ["bus-timings-2026.pdf"],
        "feature": "scan (OCR)",
    },
    {
        "question": "How much is the supplementary exam fee?",
        "answer": "Rs. 750 per course, paid before the hall tickets are issued (revised rules of "
        "15 Jun 2026; it was Rs. 500 before).",
        "sources": ["exam-rules-2026-revised.pdf"],
        "feature": "versions",
    },
]


# --- The manifest entries (make_demo_docs.manifest() adds them) -----------------------------

NEW_DOCS = [
    {
        "file": "academic-calendar-2026-27.pdf",
        "title": "Academic Calendar 2026-27",
        "doc_date": "2026-07-01",
    },
    {
        "file": "academic-calendar-2026-27-revised.pdf",
        "title": "Academic Calendar 2026-27 (Revised)",
        "doc_date": "2026-11-20",
        "replaces": "academic-calendar-2026-27.pdf",
    },
    {
        "file": "attendance-policy-2026-27.pdf",
        "title": "Student Attendance Policy 2026-27",
        "doc_date": "2026-07-15",
    },
    {
        "file": "bus-timings-2026.pdf",
        "title": "College Bus Timings 2026-27",
        "doc_date": "2026-08-01",
    },
    {"file": "holidays-2027.pdf", "title": "List of Holidays 2027", "doc_date": "2026-12-01"},
    {
        "file": "holidays-2027-corrigendum.pdf",
        "title": "Corrigendum to the List of Holidays 2027",
        "doc_date": "2026-12-10",
    },
    {
        "file": "ece-lab-exams-2026.pdf",
        "title": "Laboratory End Examinations - B.Tech ECE",
        "doc_date": "2026-12-10",
        "applies_to": {"programmes": ["ECE"]},
    },
    {
        "file": "me-lab-exams-2026.pdf",
        "title": "Laboratory End Examinations - B.Tech ME",
        "doc_date": "2026-12-10",
        "applies_to": {"programmes": ["ME"]},
    },
]
PROFILE_OPTIONS = {
    "programmes": ["CSE", "ECE", "EEE", "ME", "Civil"],
    "years": [1, 2, 3, 4],
    "levels": ["UG"],
}


def plain_pdf(name: str) -> bytes:
    """A simple text version of a circular (no reportlab), for tests that seed a workspace:
    the same facts, so the seed, search and the Try-these answers can be checked offline."""
    from tests.fixture_builder import Para, build_pdf, build_scanned_pdf

    def rows(items):
        out = []
        for label, a, b in items:
            out.append(f"{label}: {a} ({day(a)})" + (f" to {b} ({day(b)})" if b else ""))
        return out

    lines = {
        "academic-calendar-2026-27.pdf": ["Academic Calendar 2026-27", *rows(ODD), *rows(EVEN_V1)],
        "academic-calendar-2026-27-revised.pdf": [
            "Academic Calendar 2026-27 (Revised)",
            *rows(ODD),
            *rows(EVEN_V2),
        ],
        "holidays-2027.pdf": [
            "List of Holidays 2027",
            *[f"{h}: {x} ({day(x)})" for h, x in HOLIDAYS_2027],
        ],
        "holidays-2027-corrigendum.pdf": [
            "Corrigendum to the List of Holidays 2027",
            f"Ugadi was printed as {UGADI_PRINTED}. It may be read as "
            f"{UGADI_CORRECT} ({day(UGADI_CORRECT)}).",
        ],
        "ece-lab-exams-2026.pdf": [
            "Laboratory End Examinations for B.Tech ECE students",
            *[f"{lab}: {x} ({day(x)}) {s}" for lab, x, s in ECE_LABS],
        ],
        "me-lab-exams-2026.pdf": [
            "Laboratory End Examinations for B.Tech ME students",
            *[f"{lab}: {x} ({day(x)}) {s}" for lab, x, s in ME_LABS],
        ],
        "attendance-policy-2026-27.pdf": [
            "Student Attendance Policy 2026-27",
            "A student must have at least 75% attendance in each course to write the exam.",
            "Between 65% and 75% condonation on medical grounds with a fee of Rs. 500 per course.",
        ],
    }
    if name == "bus-timings-2026.pdf":
        return build_scanned_pdf([BUS_LINES], font_px=30)
    return build_pdf(
        [[Para(COLLEGE, size=14, bold=True), *[Para(x) for x in lines[name]], Para(FOOTER, size=8)]]
    )
