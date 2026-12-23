"""What a document is about (D84): a short fixed list for the library's filters.

Staff choose the category; when they don't, the title decides. The category never hides a
document from search and never changes an answer: it only helps people browse."""

import re

CATEGORIES = {
    "exams": "Examinations",
    "calendar": "Academic calendar",
    "holidays": "Holidays",
    "attendance": "Attendance and leave",
    "fees": "Fees and scholarships",
    "admissions": "Admissions and registration",
    "events": "Events",
    "hostel": "Hostel and transport",
    "placements": "Placements and internships",
    "policy": "Rules and policies",
    "other": "Other",
}

# The first match wins: "Holiday list and exam dates" is a holiday list by its first word,
# but a calendar that names a semester is a calendar.
_RULES = (
    ("calendar", r"calendar"),
    ("holidays", r"holidays?|vacation"),
    ("exams", r"exam\w*|results?|hall tickets?|grades?|grading|evaluation|revaluation|arrears?"),
    ("attendance", r"attendance|on[- ]duty|leave|absent\w*"),
    ("fees", r"fees?|scholarships?|refunds?|payments?|tuition"),
    ("placements", r"placements?|internships?|recruit\w*|career\w*"),
    ("hostel", r"hostels?|mess|transport|bus(?:es)?"),
    ("admissions", r"admissions?|registration|enrol\w*|readmission"),
    ("policy", r"polic(?:y|ies)|rules?|regulations?|guidelines?|code of conduct|handbook"),
    ("events", r"events?|fest\w*|workshops?|seminars?|conference|orientation|convocation|club"),
)
_COMPILED = tuple((key, re.compile(rf"\b(?:{pattern})\b", re.I)) for key, pattern in _RULES)


def guess_category(title: str) -> str:
    text = re.sub(r"[_\W]+", " ", title)
    return next((key for key, pattern in _COMPILED if pattern.search(text)), "other")
