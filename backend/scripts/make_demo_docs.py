"""Write the public demo documents into database/seeds/demo_docs/ (SPEC A8, K1).

Everything here is FICTIONAL: "AskDesk Demo College" does not exist, and the documents
hold no real names, phone numbers or email addresses. They are committed to the repo and
loaded into the public demo workspace by `python -m app.seed_demo`.

Run (writes the PDFs and demo_docs.json):
    docker compose run --rm -v ./database/seeds/demo_docs:/out api \
        python scripts/make_demo_docs.py --out /out
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import demo_circulars
from tests.fixture_builder import Grid, Para, build_pdf

COLLEGE = "AskDesk Demo College"
NOTE = (
    "Sample document for the AskDesk demo. The college, its people and every detail in "
    "this document are fictional."
)


def title(text: str) -> Para:
    return Para(text, size=16, bold=True)


def heading(text: str) -> Para:
    return Para(text, size=12, bold=True)


def exam_rules(revised: bool) -> bytes:
    report, late = ("45 minutes", "10 minutes") if revised else ("30 minutes", "15 minutes")
    supplementary, reval_days = ("Rs. 750", "10 days") if revised else ("Rs. 500", "7 days")
    page1 = [
        title(f"{COLLEGE} - Examination Rules 2026" + (" (Revised)" if revised else "")),
        Para(NOTE, size=9),
        Para(
            "Issued by the Examination Cell on 15 June 2026. These rules replace the "
            "Examination Rules issued on 10 January 2026 from the end-semester exams of "
            "July 2026."
            if revised
            else "Issued by the Examination Cell on 10 January 2026 for all exams of the "
            "academic year 2025-26."
        ),
        heading("1. Reporting time"),
        Para(
            f"Students must reach the examination hall {report} before the exam starts. "
            f"Students who arrive more than {late} after the start are not allowed to write "
            "the exam."
        ),
        heading("2. Hall ticket and ID card"),
        Para(
            "Every student must carry the printed hall ticket and the college ID card. A "
            "student without a hall ticket can get a duplicate from the Examination Cell for "
            "a fee of Rs. 100."
        ),
        heading("3. Mobile phones and devices"),
        Para(
            "Mobile phones, smart watches and calculators with memory are not allowed in the "
            "examination hall. Phones must be switched off and left in the bags at the "
            "entrance of the hall."
            + (
                " From July 2026 the college is not responsible for phones left in bags."
                if revised
                else ""
            )
        ),
    ]
    page2 = [
        heading("4. Malpractice"),
        Para(
            "A student found copying, talking to another student or carrying written material "
            "will have the exam cancelled. The case is sent to the Discipline Committee, which "
            "decides the penalty within two weeks."
        ),
        heading("5. Supplementary exams"),
        Para(
            "Students who fail a course can write the supplementary exam in the next exam "
            f"window. The fee is {supplementary} per course, paid before the hall tickets are "
            "issued."
        ),
        heading("6. Revaluation"),
        Para(
            f"Students can apply for revaluation within {reval_days} of the results. The fee "
            "is Rs. 300 per course. The higher of the two marks is kept."
        ),
    ]
    if revised:
        page2.append(heading("7. What changed in this revision"))
        page2.append(
            Para(
                "Reporting time is now 45 minutes (was 30 minutes). Late entry is allowed only "
                "up to 10 minutes (was 15 minutes). The supplementary exam fee is now Rs. 750 "
                "(was Rs. 500). Revaluation requests are accepted for 10 days (was 7 days)."
            )
        )
    return build_pdf([page1, page2])


HOLIDAYS = [
    ("26 January 2026", "Monday", "Republic Day"),
    ("4 March 2026", "Wednesday", "Holi"),
    ("20 March 2026", "Friday", "Eid al-Fitr"),
    ("3 April 2026", "Friday", "Good Friday"),
    ("15 August 2026", "Saturday", "Independence Day"),
    ("2 October 2026", "Friday", "Gandhi Jayanti"),
    ("9 November 2026", "Monday", "Diwali"),
    ("25 December 2026", "Friday", "Christmas"),
]


def holiday_list() -> bytes:
    page = [
        title(f"{COLLEGE} - Holiday List 2026"),
        Para(NOTE, size=9),
        Para(
            "The college is closed on the days below. Classes missed because of a holiday are "
            "not made up on Sundays. Hostels and the library stay open on all holidays except "
            "Diwali and Christmas."
        ),
        Grid([["Date", "Day", "Holiday"], *[list(row) for row in HOLIDAYS]]),
        Para(
            "Holidays that depend on the moon (Holi, Eid al-Fitr and Diwali) may move by one "
            "day. Any change will be announced by a circular at least three days before."
        ),
    ]
    return build_pdf([page])


def library_rules() -> bytes:
    page = [
        title(f"{COLLEGE} - Library Rules"),
        Para(NOTE, size=9),
        heading("Opening hours"),
        Para(
            "The central library is open from 8:00 AM to 8:00 PM, Monday to Saturday. It is "
            "closed on Sundays and college holidays. During the end-semester exam weeks the "
            "reading hall stays open until 10:00 PM."
        ),
        heading("Borrowing books"),
        Para(
            "Students can borrow up to 4 books at a time for 14 days. A book can be renewed "
            "once for another 14 days if nobody has reserved it. Reference books, journals and "
            "question paper collections cannot be taken out of the library."
        ),
        heading("Late return and lost books"),
        Para(
            "The fine for a late return is Rs. 2 per book per day. A student who loses a book "
            "must replace it with a new copy or pay twice its price. Borrowing stops while a "
            "fine is unpaid."
        ),
        heading("Conduct"),
        Para(
            "Keep silence in the reading hall. Food is not allowed inside the library. Show "
            "your college ID card at the entrance every time you enter."
        ),
    ]
    return build_pdf([page])


def fee_faq() -> bytes:
    page1 = [
        title(f"{COLLEGE} - Fee Payment: Questions and Answers"),
        Para(NOTE, size=9),
        heading("When is the semester fee due?"),
        Para(
            "The fee for the odd semester is due by 31 July 2026. The fee for the even "
            "semester is due by 31 December 2026."
        ),
        heading("What happens if I pay late?"),
        Para(
            "A late fee of Rs. 50 per day is added for up to 30 days after the due date. After "
            "30 days the student's name is removed from the class rolls until the fee and the "
            "late fee are paid."
        ),
        heading("How can I pay?"),
        Para(
            "Pay online through the student portal by UPI, net banking or debit card. Cash and "
            "cheques are not accepted. The receipt appears in the portal within one working day."
        ),
        heading("Can I pay in two parts?"),
        Para(
            "Yes. Students can ask the Accounts Office to pay in two instalments. The first "
            "half is due on the normal date and the second half within 45 days after it. No "
            "late fee is charged on an approved instalment."
        ),
        heading("Will I get a refund if I leave?"),
        Para(
            "If you leave before classes start, the full fee is refunded except a processing "
            "charge of Rs. 1,000. After classes start, the fee is not refunded."
        ),
    ]
    return build_pdf([page1])


# file, title, document date, the file it replaces (same version group), builder
DOCUMENTS = [
    (
        "exam-rules-2026.pdf",
        "Examination Rules 2026",
        "2026-01-10",
        None,
        lambda: exam_rules(False),
    ),
    (
        "exam-rules-2026-revised.pdf",
        "Examination Rules 2026 (Revised)",
        "2026-06-15",
        "exam-rules-2026.pdf",
        lambda: exam_rules(True),
    ),
    ("holiday-list-2026.pdf", "Holiday List 2026", "2026-01-02", None, holiday_list),
    ("library-rules.pdf", "Library Rules", "2026-02-01", None, library_rules),
    ("fee-payment-faq.pdf", "Fee Payment: Questions and Answers", "2026-03-01", None, fee_faq),
]

# 9E E4: the chat's "Try these" buttons, one per feature (answered by seeded verified answers)
EXAMPLE_QUESTIONS = [t["question"] for t in demo_circulars.TRY_THESE]


def manifest() -> dict:
    return {
        "about": "Fictional public demo documents for the AskDesk demo workspace (SPEC A8).",
        "example_questions": EXAMPLE_QUESTIONS,
        "documents": [
            {"file": f, "title": t, "doc_date": d, **({"replaces": r} if r else {})}
            for f, t, d, r, _ in DOCUMENTS
        ]
        + demo_circulars.NEW_DOCS,  # 9E E4: made by scripts/make_demo_circulars.py (reportlab)
        "profile_options": demo_circulars.PROFILE_OPTIONS,
        "try_these": [
            {k: t[k] for k in ("question", "answer", "sources")} for t in demo_circulars.TRY_THESE
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="/demo_docs", help="folder to write into")
    parser.add_argument(
        "--placeholders",
        action="store_true",
        help="also write simple text versions of the 9E circulars (tests; no reportlab)",
    )
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, _title, _date, _replaces, build in DOCUMENTS:
        (out / name).write_bytes(build())
    if args.placeholders:
        for item in demo_circulars.NEW_DOCS:
            (out / item["file"]).write_bytes(demo_circulars.plain_pdf(item["file"]))
    (out / "demo_docs.json").write_text(json.dumps(manifest(), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(DOCUMENTS)} PDFs and demo_docs.json to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
