"""9E E2: questions AskDesk can't answer from published documents, answered with a fixed reply
and no LLM call.

- "personal": the asker's own records (my attendance, marks, CGPA, fee due, hall ticket number,
  "did I pass", Hinglish "meri attendance kitni hai"). The documents only hold rules; the
  reply points to the ERP portal and a coordinator.
- "refused": another person's records or contact details ("Ravi's marks", "phone number of
  student Arjun"), for every role.

Rule questions stay normal questions: "how much attendance do I NEED", "how do I pay my fees",
"where can I download my hall ticket", "attendance kitna chahiye". The patterns are narrow on
purpose: a missed personal question still gets a grounded answer or "not found"; a rule
question wrongly caught here would get no answer at all.
"""

import re
from typing import Literal

OWN_RECORD_MESSAGE = (
    "AskDesk answers from published rules and circulars; it can't see personal records like "
    "your attendance, marks or fees. Check the ERP portal or ask your department office."
)
OTHER_PERSON_MESSAGE = (
    "AskDesk can't share marks, attendance or contact details of other people. It answers "
    "questions about the college's published rules and circulars."
)

_RECORD = (
    r"(?:attendance|marks?|grades?|cgpa|sgpa|gpa|results?|percentage|backlogs?|"
    r"fees?\s+(?:due|pending|balance)|dues|hall\s*ticket(?:\s+(?:number|no\.?))?|"
    r"time\s*table|timetable)"
)
_DETAILS = r"(?:marks?|attendance|results?|grades?|cgpa|phone|mobile|number|address|email|contact)"

# Words that make it a question about the rules, not a request for someone's record.
_RULE_CUE = re.compile(
    r"\b(?:need|needed|required|requirement|minimum|maximum|rules?|policy|how\s+(?:do|can|to|should)|"
    r"where|when|last\s+date|deadline|procedure|process|apply|download|pay|online|portal|"
    r"condon\w*|appeal\w*|enough\s+to|shortage|"  # D93: a rule, also with "my attendance"
    r"can\s+i|should\s+i|chahiye|kab|kaise|kahan|"
    # D99: "what do I get if my attendance is too low?", "am I eligible with my CGPA?"
    r"if|agar|eligib\w*|allowed|qualif\w*|too\s+(?:low|high)|(?:must|do|should|may|could)\s+i)\b"
    # "my CGPA is 7.2, ...": who gives the value asks about the rule
    rf"|\bmy\s+{_RECORD}\s+(?:is|are|was|=|:)?\s*(?:only\s+|about\s+)?\d",
    re.IGNORECASE,
)

_OWN_STRONG = [
    re.compile(
        rf"\b(?:what\s+(?:is|are)|show|tell\s+me|give\s+me)\s+(?:me\s+)?my\s+{_RECORD}\b", re.I
    ),
    re.compile(rf"\bhow\s+much\s+{_RECORD}\s+(?:do\s+i\s+have|have\s+i\s+got|i\s+have)\b", re.I),
    re.compile(r"\b(?:fees?|amount)\s+(?:is\s+)?(?:pending|due)\s+(?:for|from)\s+me\b", re.I),
    re.compile(r"\b(?:did\s+i|have\s+i)\s+(?:pass|passed|fail|failed|clear|cleared)\b", re.I),
    re.compile(r"\bam\s+i\s+(?:detained|debarred|passed|failed)\b", re.I),
    # Hinglish: "meri attendance kitni hai", "mera result ... kitne marks aaye"
    re.compile(
        rf"\b(?:meri|mera|mere)\s+{_RECORD}\b.*\b(?:kitn[aie]|kya\s+hai|batao|dikhao|aaye)\b", re.I
    ),
]
_OWN_WEAK = re.compile(rf"\b(?:my|mine|meri|mera|mere)\s+{_RECORD}\b", re.I)

# Not people: offices, the college, groups, time words, branches.
_NOT_A_PERSON = {
    "a",
    "an",
    "the",
    "student",
    "students",
    "college",
    "colleges",
    "university",
    "department",
    "dept",
    "hod",
    "hods",
    "teacher",
    "teachers",
    "faculty",
    "professor",
    "principal",
    "registrar",
    "dean",
    "director",
    "office",
    "exam",
    "exams",
    "examination",
    "cell",
    "library",
    "hostel",
    "warden",
    "accounts",
    "admission",
    "admissions",
    "transport",
    "bus",
    "today",
    "tomorrow",
    "semester",
    "sem",
    "year",
    "class",
    "branch",
    "saal",
    "is",
    "us",
    "sab",
    "sabke",
    "har",
    "kisi",
    "kis",
    "mere",
    "meri",
    "mera",
    "apne",
    "apni",
    "apna",
    "cse",
    "ece",
    "eee",
    "mech",
    "me",
    "civil",
    "it",
    "aiml",
    "bba",
    "mba",
    "mtech",
    "btech",
    "everyone",
    "everybody",
    "my",
    "your",
    "our",
    "their",
    "his",
    "her",
    "its",
    "college's",
    "din",
    "dino",
    "mahine",
    "hafte",
    "week",
    "weeks",
    "month",
    "months",
    "day",
    "days",
    "subject",
    "subjects",
    "lab",
    "labs",
    "theory",
    "practical",
    "internal",
    "internals",
    "external",
    "final",
    "mid",
    "pichle",
    "agle",
    "last",
    "next",
    "this",
    "that",
    "total",
    "overall",
    "minimum",
    "maximum",
    "required",
    "office's",
    "department's",
    "hod's",
}

_OTHER_PATTERNS = [
    # "Ravi's marks", "Kiran's phone number"
    re.compile(rf"\b(?P<name>[a-z]+)'s\s+(?:\w+\s+)?{_DETAILS}\b", re.I),
    # "phone number of student Arjun", "mobile number of Ankit", "address of student Meena"
    re.compile(
        r"\b(?:phone|mobile|contact|cell)\s*(?:number|no\.?|num)?\s+of\s+(?:the\s+|a\s+)?"
        r"(?:student\s+)?(?P<name>[a-z]+)",
        re.I,
    ),
    re.compile(r"\baddress\s+of\s+(?:the\s+|a\s+)?(?:student\s+)?(?P<name>[a-z]+)", re.I),
    # Hinglish: "ravi ke marks"
    re.compile(rf"\b(?P<name>[a-z]+)\s+(?:ke|ki|ka)\s+{_DETAILS}\b", re.I),
]


# 9G G-E2: a narrow rule instead of a growing list. A request for someone's record names a
# person and asks for the record itself; "DBMS ka result kab aayega", "M.Tech ke marks kaise
# calculate hote hain" and "contact number of placement office" are about the rules, a course
# or an office.
# (a) when / how / rule words: the question is about the process, not a record lookup
_PROCESS_CUE = re.compile(
    r"\b(?:kab|kaise|kaisa|when|how|rules?|policy|calculat\w*|process|procedure|"
    r"aaye(?:ga|gi|nge)|aaeg[ai]|aayeg[ai]|declar\w*|publish\w*|releas\w*|announc\w*)\b",
    re.IGNORECASE,
)
# (c) roles and offices: their contact details are public ("the coordinator's phone number")
_ROLE_OR_OFFICE = {
    "office",
    "cell",
    "desk",
    "helpdesk",
    "section",
    "coordinator",
    "controller",
    "incharge",
    "in-charge",
    "placement",
    "placements",
    "chairman",
    "chairperson",
    "secretary",
    "officer",
    "counsellor",
    "counselor",
    "mentor",
}


def _name_like(question: str, match: re.Match) -> bool:
    """(b) B.Tech, Ph.D (a dot next to the word) and course codes in capitals (DBMS) are not
    names; nor is a role or office word, or a word followed by one ("placement office")."""
    word = match.group("name")
    start, end = match.span("name")
    if question[start - 1 : start] == "." or question[end : end + 1] == ".":
        return False
    if len(word) >= 2 and word.isupper():
        return False
    lower = word.lower()
    if lower in _NOT_A_PERSON or lower in _ROLE_OR_OFFICE:
        return False
    following = question[end:].split()
    return not (following and following[0].lower().strip("?.,'s") in _ROLE_OR_OFFICE)


def _names_a_person(question: str) -> bool:
    if _PROCESS_CUE.search(question):
        return False
    return any(
        _name_like(question, match)
        for pattern in _OTHER_PATTERNS
        for match in pattern.finditer(question)
    )


def classify(question: str) -> Literal["personal", "refused"] | None:
    """ "refused" for someone else's records, "personal" for the asker's own, else None."""
    text = " ".join(question.split())
    if _names_a_person(text):
        return "refused"
    if any(p.search(text) for p in _OWN_STRONG):
        return "personal"
    if _OWN_WEAK.search(text) and not _RULE_CUE.search(text):
        return "personal"
    return None


def close_call(question: str) -> bool:
    """9G G-E2: a refusal only the Hinglish "<word> ke marks" pattern made: the word may be a
    subject or a course, so the chat offers the coordinator button. "Kiran's phone number" and
    "phone number of student Arjun" are clear (no offer: staff aren't asked for other people's
    records)."""
    text = " ".join(question.split())
    if classify(text) != "refused":
        return False
    clear = _OTHER_PATTERNS[:3]  # "X's ...", "phone number of (student) X", "address of X"
    return not any(_name_like(text, m) for p in clear for m in p.finditer(text))


def reply_for(kind: str) -> str:
    return OWN_RECORD_MESSAGE if kind == "personal" else OTHER_PERSON_MESSAGE
