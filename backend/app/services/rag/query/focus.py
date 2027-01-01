"""What a question points at, read by code before the search (SPEC D2; DECISIONS D80).

The owner's failed questions of 22 Dec 2026: "compare the exams of both semesters" filled the
8 source places with calendars of four academic years, so Circular 14, ranked 10th, never
reached the LLM; "compare the amended academic calendar with Circular 14" got the wrong page
of the calendar. Three things are read from the question's own words (no LLM, no request):

- the academic year: named ("AY 2027-28", "2027"), else the current one. A document whose
  title names another year goes after the others (it is never hidden);
- the documents named ("Circular 14", "the amended academic calendar"): each gets its best
  chunks at the top;
- the parts ("... in the odd semester and when are ...", "both semesters"): each part is
  searched on its own too, so one part cannot take every place.
"""

import datetime as dt
import re
from collections.abc import Callable, Iterable, Sequence

_DASH = r"\s*[-\u2010-\u2015/]\s*"
_AY = re.compile(rf"(?<!\d)(20\d{{2}}){_DASH}(?:20)?(\d{{2}})(?!\d|{_DASH}\d)")
_YEAR = re.compile(r"(?<![\d./-])(20\d{2})(?![\d-])")
_OTHER_YEAR = re.compile(
    r"\b(?:last|previous|past|next|coming|earlier|old|older|every|each|all)\s+(?:academic\s+)?"
    r"(?:years?|ay)\b|\bpichl\w+\s+saal\b|\bagl\w+\s+saal\b",
    re.I,
)
_NEXT_SEMESTER = re.compile(r"\b(?:next|upcoming|coming|agl\w+)\s+sem\w*", re.I)


def academic_years_in(text: str) -> set[int]:
    """{2026} for "AY 2026-27" or "2026\u20132027"; "2027-03" (a month) is not one."""
    return {
        int(m.group(1))
        for m in _AY.finditer(text)
        if int(m.group(2)) == (int(m.group(1)) + 1) % 100
    }


def academic_year_of(day: dt.date) -> int:
    return day.year if day.month >= 7 else day.year - 1


def years_asked(question: str, today: dt.date) -> set[int] | None:
    """The academic years (by first year) the question is about; None: any."""
    named = academic_years_in(question)
    if named:
        return named
    if _OTHER_YEAR.search(question):
        return None
    years = {int(y) for y in _YEAR.findall(question)}
    if years:  # "in January 2027" is in AY 2026-27, "in August 2027" in AY 2027-28
        return {y - 1 for y in years} | years
    current = academic_year_of(today)
    if _NEXT_SEMESTER.search(question) and today.month < 7:
        return {current, current + 1}
    return {current}


def is_other_year(title: str, years: set[int] | None) -> bool:
    """The title names only academic years the question is not about."""
    in_title = academic_years_in(title)
    return bool(years and in_title and not in_title & years)


# --- documents named in the question ----------------------------------------------------------

_KINDS = r"circular|notification|notice|order|memo"
_NUMBERED = re.compile(rf"\b({_KINDS})s?\s*(?:no\.?|number|#|:)?\s*0*(\d{{1,4}})\b", re.I)
# "Circular 14 and 15", "circulars 14, 15 & 16"
_MORE_NUMBERS = re.compile(
    r"\s*(?:,|and|&|or|vs\.?|with)\s*0*(\d{1,3})\b(?!\s*[a-z]{3,}\w*\s*\d{4})", re.I
)
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}\s+")
_WORD = re.compile(r"[a-z0-9]+")
_DOCUMENT_NOUN = frozenset(
    ["calendar", "policy", "guidelines", "timelines", "corrigendum", "handbook", "syllabus"]
)
_MIN_TITLE_WORDS = 3


def numbered_documents(question: str) -> set[tuple[str, int]]:
    """{("circular", 14)}: documents named by their number."""
    found: set[tuple[str, int]] = set()
    for m in _NUMBERED.finditer(question):
        kind = m.group(1).lower()
        found.add((kind, int(m.group(2))))
        rest = question[m.end() :]
        while more := _MORE_NUMBERS.match(rest):
            found.add((kind, int(more.group(1))))
            rest = rest[more.end() :]
    return found


def _title_words(title: str) -> list[str]:
    return _WORD.findall(_DATE_PREFIX.sub("", title).lower())


def _title_run(asked: list[str], title: list[str]) -> int:
    """How many words of the title's start the question says; 0 when too few to name it:
    three, or two that end with a word like "calendar" ("academic calendar", but not
    "student attendance")."""
    if len(title) < 2:
        return 0
    best = 0
    for i in range(len(asked)):
        run = 0
        while i + run < len(asked) and run < len(title) and asked[i + run] == title[run]:
            run += 1
        best = max(best, run)
    enough = best >= min(_MIN_TITLE_WORDS, len(title)) or (best == 2 and title[1] in _DOCUMENT_NOUN)
    return best if enough else 0


def named_documents[K](
    question: str, titles: Iterable[tuple[K, str]], years: set[int] | None = None
) -> list[K]:
    """The ids of the documents the question names, by number or by title. Of several titles
    that fit, the closest counts ("amended academic calendar" is not every calendar), and a
    title of another academic year does not."""
    numbered = numbered_documents(question)
    asked = _WORD.findall(question.lower())
    out: list[K] = []
    runs: dict[K, int] = {}
    for key, title in titles:
        first = _NUMBERED.match(_DATE_PREFIX.sub("", title))  # the title's own number
        if first:
            if (first.group(1).lower(), int(first.group(2))) in numbered:
                out.append(key)
        elif not is_other_year(title, years) and (run := _title_run(asked, _title_words(title))):
            runs[key] = run
    longest = max(runs.values(), default=0)
    return out + [key for key, run in runs.items() if run == longest]


# --- the parts of a question ------------------------------------------------------------------

_ASKING = (
    r"when|what|whats|how|where|which|who|why|explain|calculate|tell|list|give|also|"
    r"is|are|can|do|does|will|kab|kitna|kitne|kya|kahan"
)
_PART = re.compile(
    rf"(?:[?;]|\.\s|,)?\s*(?:\b(?:and|also|then|aur)\b\s*,?\s*)+(?=(?:{_ASKING})\b)"
    rf"|[?;,]\s*(?=(?:{_ASKING})\b)|[?;]\s+",
    re.I,
)
_SEMESTER = re.compile(r"\b(odd|even)(\s+sem\w*)?", re.I)
_BOTH = re.compile(r"\b(?:both|two|each|all)\s+(?:the\s+)?sem\w*", re.I)
_CARRIED = re.compile(
    rf"\b(?:odd|even)\s+sem\w*|\b(?:AY\s*)?20\d{{2}}{_DASH}(?:20)?\d{{2}}(?!\d)|\b20\d{{2}}\b", re.I
)
MAX_PARTS = 4
_MIN_PART_WORDS = 3
# D106: "Explain the categories, their credit limits, whether NP counts, and the exceptions"
_LISTED = re.compile(r"\s*[,;]\s*(?:(?:and|or|also)\b\s*)?", re.I)
_SENTENCE = re.compile(r"(?<=[.?!])\s+(?=[A-Z])")
_HOW_TO_ANSWER = re.compile(
    # "Also include the page" says how to answer; "Also explain the limit" asks (D108)
    r"(?:(?:please|also)\s+)*(?:include|return|show|give|provide|cite|mention|use|answer|"
    r"preserve|present|treat|count|do not|don't|only|for each|if)\b",
    re.I,
)
MAX_LISTED = 5


def _listed_things(question: str) -> list[str]:
    """The things that the sentences of a long question list with commas; [] when none lists
    three. "Return the date, the department and the page" says how to answer: that is nothing to
    search for."""
    out: list[str] = []
    for sentence in _SENTENCE.split(question):
        if _HOW_TO_ANSWER.match(sentence):
            continue
        things: list[str] = []
        short: list[str] = []  # "Explain FR, FF, DX, II and DR grades" is one thing
        for piece in _LISTED.split(sentence):
            short.append(piece)
            if len(piece.split()) >= _MIN_PART_WORDS:
                things.append(", ".join(short).strip(" ,.;?"))
                short = []
        out += things if len(things) >= 3 else [sentence.strip(" ,.;?")]
    return out[:MAX_LISTED] if _LISTED.search(question) and len(out) >= 3 else []


def question_parts(question: str) -> list[str]:
    """Searches for the parts of a question with several; [] for a question with one."""
    pieces = [p.strip(" ,.;?") for p in _PART.split(question) if p and p.strip(" ,.;?")]
    pieces = [p for p in pieces if len(p.split()) >= _MIN_PART_WORDS]
    parts: list[str] = []
    odd_even = {m.group(1).lower() for m in _SEMESTER.finditer(question)}
    two_semesters = bool(_BOTH.search(question)) or odd_even == {"odd", "even"}
    listed = [] if two_semesters else _listed_things(question)
    if len(listed) > len(pieces):
        pieces = listed
    if len(pieces) > 1:
        shared = list(dict.fromkeys(m.group(0) for m in _CARRIED.finditer(question)))
        semesters = {s.lower()[:3] for s in shared if s.lower().startswith(("odd", "even"))}
        for piece in pieces:
            # what the whole question fixes ("odd semester", "2026-27") belongs to each part,
            # unless it names two semesters and the part must keep its own
            add = [
                s
                for s in shared
                if s.lower() not in piece.lower()
                and not (s.lower().startswith(("odd", "even")) and len(semesters) > 1)
            ]
            parts.append(" ".join([piece, *add]))
    if two_semesters:
        plain = _BOTH.sub(" ", _SEMESTER.sub(" ", question))
        plain = re.sub(r"\s+", " ", re.sub(r"\b(?:and|or)\s+(?=and\b|or\b|$)", " ", plain)).strip()
        parts = [f"{plain} odd semester", f"{plain} even semester", *parts]
    return list(dict.fromkeys(parts))[: max(MAX_PARTS, len(listed))]


# --- the ranking ------------------------------------------------------------------------------


def focus_ranking[H](
    hits: Sequence[H],
    best_of_named: Sequence[Sequence[H]],
    *,
    title_of: Callable[[H], str],
    key_of: Callable[[H], object],
    years: set[int] | None,
) -> list[H]:
    """The named documents' best chunks first (one of each, then the second of each ...), then
    the search's own order, then the documents of other academic years. Nothing is dropped."""
    first: list[H] = []
    for place in range(max((len(b) for b in best_of_named), default=0)):
        first += [b[place] for b in best_of_named if place < len(b)]
    seen: set = set()
    now: list[H] = []
    later: list[H] = []
    for at, hit in enumerate([*first, *hits]):
        if key_of(hit) in seen:
            continue
        seen.add(key_of(hit))
        other = at >= len(first) and is_other_year(title_of(hit), years)
        (later if other else now).append(hit)
    return now + later
