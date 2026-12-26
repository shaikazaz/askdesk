"""Questions about what a row of a table says besides its date (DECISIONS D98).

- "is the date of the board meeting final or tentative?": the row, or the title of its table;
- "is the date printed for the sports day correct?": this row checked, not the whole document;
- "who organises the tech fest?": the office in the row;
- "all last dates in October": the rows that are deadlines, no meetings and no events;
- "which events start in December and end in January?": the first and the last day apart.

Like services/day_questions.py: every reader gives None when a word of the question is left that
it does not understand. No document, college, department or date is named here."""

import re
from collections.abc import Sequence

from app.services.date_audit import OWN_MISTAKE, audit
from app.services.plan import (
    CHECK_WORDS,
    COUNTER,
    Fact,
    Plan,
    fact_of,
    has_office,
    named_scopes,
    short_names,
    without_months,
    words_of,
)
from app.services.rows import UNSURE, Row, last_day, old_and_new, plain
from app.services.window import (
    _NAMES,
    Window,
    dates_left,
    days_named,
    month_window,
    window_in,
    without_window,
)

MAX_SHOWN = 12  # rows of one name; more of them means that the name was not understood
MAX_LISTED = 200
EVENT_WORDS = words_of(
    "events event activities activity programmes programme programs program functions function "
    "held organised organized happen happening anything planned going fall falls"
)
_ACADEMIC_YEAR = re.compile(r"\b20\d\d\s*[-\u2010-\u2015/]\s*(?:20)?\d\d\b")


def core(name: str) -> frozenset[str]:
    """The words of a name without its number: "25th Lecture" and "Lecture 24" are one series."""
    return words_of(COUNTER.sub(" ", name))


def rows_called(phrase: str, rows: Sequence[Row]) -> list[Row]:
    """The rows whose name has all words of the phrase and the fewest others. Several only when
    they are one thing: the same name, or the same name with another number."""
    label = _ACADEMIC_YEAR.search(phrase)
    phrase = _ACADEMIC_YEAR.sub(" ", phrase)
    dated = [r for r in rows if r.cells and r.period]
    for number in re.findall(r"\b\d+-[A-Za-z]+", phrase):  # "the 05-Day training"
        dated = [r for r in dated if number.lower() in r.name.lower()] or dated
    if label and (named := [r for r in dated if label[0] in r.name]):
        dated = named  # "the odd semester 2027-28" in the calendar of the year before
    elif scopes := named_scopes(phrase):
        dated = [r for r in dated if r.semester in scopes]
    wanted = words_of(without_months(phrase))
    if wanted == {"start"} and re.search(r"\bsem", phrase, re.I):
        wanted |= {"class"}
    if not wanted:
        return []
    fits = []
    for row in dated:
        names = [words_of(row.name), *map(words_of, short_names(row.name))]
        left = [len(n - wanted) for n in names if wanted <= n]
        if left and min(left) <= max(2, len(wanted)):
            fits.append((min(left), row))
    if not fits and len(wanted) > 1:
        # a PDF that prints two words as one: "3-Daysworkshop on history"
        fits = [(0, r) for r in dated if all(w in _joined(r.name) for w in wanted)]
    least = min((n for n, _ in fits), default=0)
    best = [r for n, r in fits if n == least]
    one = len({core(r.name) for r in best}) == 1
    return best if one and len(best) <= MAX_SHOWN else []


def _joined(name: str) -> str:
    return "".join(plain(name).split())


def _quoted(title: str) -> str:
    return f'"{" ".join(title.split())}"'


# --- how sure is the date? ----------------------------------------------------------------------

_SURE = (
    r"(?:tentative(?:ly)?|provisional(?:ly)?|confirmed|final(?:i[sz]ed)?|fixed|definite|certain)"
)
_ASKS_SURE = re.compile(
    r"^\W*(?:is|are|was|were|has|have)\s+(?P<what>.+?)\s+(?:been\s+)?"
    r"(?:(?:only|still|already|officially|marked(?:\s+as)?|just|now)\s+)*"
    rf"{_SURE}(?:\s*(?:,|/|or)\s*(?:(?:only|still|just)\s+)?(?:not|{_SURE}))?"
    r"(?:\s+(?:yet|already|now|or\s+not))?\W*$",
    re.I,
)


def by_sure(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _ASKS_SURE.search(question)
    if not m or not (found := rows_called(m["what"], rows)):
        return None
    marked = [r for r in found if r.status or UNSURE.search(r.text)]
    one = len(found) == 1
    these = "this date" if one else "these dates"
    if not marked:
        lead = (
            f"The document does not mark {these} as tentative. It does not say that "
            f"{'it is' if one else 'they are'} final either:"
        )
    elif len(marked) < len(found):
        lead = f"The document marks {len(marked)} of these {len(found)} dates as tentative:"
    else:
        word = marked[0].status or UNSURE.search(marked[0].text)[1].lower()
        by = {r.title for r in marked if r.status}
        where = f", in the title of the table: {_quoted(by.pop())}" if len(by) == 1 else ""
        lead = f"{word.capitalize()}, not final. The document marks {these} so{where}:"
    return Plan("status", [fact_of(r, None) for r in found], lead=lead)


# --- is this one date right? --------------------------------------------------------------------

_DOUBTS = re.compile(
    r"\b(?:correct\w*|right|valid|wrong\w*|incorrect|invalid|match\w*|mismatch\w*|problems?|issues?|"
    r"mistakes?|errors?|misprint\w*|typos?|(?:in)?consisten\w*|exists?|real|fits?|possible|"
    r"impossible|suspicious)\b",
    re.I,
)
_YES_OR_NO = re.compile(r"^\W*(?:is|are|does|do|has|have|was|were|can|could|check)\b", re.I)
_ABOUT_DATE = re.compile(r"\b(?:dates?|weekdays?|days?)\b", re.I)
_DOUBT_WORDS = CHECK_WORDS | words_of(
    "right valid correct matches match problem problems issue issues consistent exist exists real "
    "fit fits possible weekday weekdays its really actually with"
)


def by_doubt(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "Does the weekday of the board meeting match its date?" """
    asks = _YES_OR_NO.search(question) and _DOUBTS.search(question) and _ABOUT_DATE.search(question)
    if not asks or OWN_MISTAKE.search(question) or days_named(question, years):
        return None
    question = re.sub(r"\bdays?\s+of\s+the\s+week\b", "weekday", question, flags=re.I)
    kept = [w for w in question.split() if not (own := words_of(w)) or not own <= _DOUBT_WORDS]
    found = rows_called(" ".join(kept), rows)
    if not found or not all(r.days for r in found):
        return None
    wrong = {(r.hit.chunk.id, r.text) for r, _ in audit(rows)[0]}
    bad = [r for r in found if (r.hit.chunk.id, r.text) in wrong]
    plan = Plan("status", [fact_of(r, None) for r in found])
    if bad:
        some = "This date looks" if len(found) == 1 else f"{len(bad)} of these {len(found)} look"
        plan.lead = (
            f"{some} wrong. It is shown exactly as printed; please confirm it with the office:"
        )
    else:
        plan.lead = (
            "Nothing looks wrong here. AskDesk compared the date with the calendar and with the "
            "rows around it:"
        )
    return plan


# --- which office? ------------------------------------------------------------------------------

_ASKS_OFFICE = re.compile(
    r"^\W*(?:who|(?:which|what)\s+(?:department|office|directorate|school|unit|club|body|cent(?:re|er))s?)"
    r"\s+(?:(?:is|are|was|were|will|will\s+be)\s+)?(?:organi[sz]\w*|conduct\w*|host\w*|runs?|running|"
    r"responsible\s+for|in\s+charge\s+of|handles?|handling)"
    r"\s+(?P<what>[^?]+?)(?:,?\s+and\s+when(?:\s+is\s+it(?:\s+held)?)?)?\W*$",
    re.I,
)


def by_office(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _ASKS_OFFICE.search(question)
    if not m or window_in(question, years) or month_window(question, years):
        return None
    found = rows_called(m["what"], rows)
    if not found or not all(map(has_office, found)):
        return None
    return Plan("series", [fact_of(r, None) for r in found])


# --- all last dates of a month or a semester ----------------------------------------------------

_DUE = re.compile(
    r"\b(?:(?:last|due|closing|cut-?off)\s+(?:dates?|days?)|deadlines?|due\s+by)\b", re.I
)
_DUE_REST = EVENT_WORDS | words_of("academic there come coming up upcoming important")


def is_deadline(row: Row) -> bool:
    return bool(_DUE.search(row.name))


def by_deadlines(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "What are the deadlines in October?": a meeting or a workshop that month is none."""
    if not _DUE.search(question):
        return None
    window = window_in(question, years) or month_window(question, years)
    scopes = named_scopes(question)
    if not window and not scopes:
        return None
    rest = _DUE.sub(" ", without_window(question, [window]) if window else question)
    if words_of(rest) - _DUE_REST or dates_left(rest) or re.search(r"\b(?:who|why|how)\b", rest):
        return None
    asked = [
        r
        for r in rows
        if r.cells and r.days
        and (not scopes or r.semester in scopes)
        and (not window or window.has(r.days))
    ]  # fmt: skip
    due = [r for r in asked if is_deadline(r)]
    if not due or len(due) > MAX_LISTED:
        return None
    title = due[0].hit.document.title or "The document"
    when = f" {window.text}" if window else f" for the {' and the '.join(scopes)} semester"
    count = "1 last date" if len(due) == 1 else f"{len(due)} last dates"
    due.sort(key=lambda r: (r.semester or "", r.days) if not window else ("", r.days))
    plan = Plan("list", [fact_of(r, r.semester) for r in due], lead=f"{title} has {count}{when}:")
    if ends := [r for r in asked if r.semester and len(r.days) > 1 and r not in due]:
        periods = "1 period" if len(ends) == 1 else f"{len(ends)} periods"
        plan.note = (
            f'Not counted: {periods} with a first and a last day, for example "{ends[0].name}".'
        )
    return plan


# --- the first day here, the last day there -----------------------------------------------------

_EDGE_IN = re.compile(
    r"\b(?P<edge>start|begin|commence|end|finish|conclude)(?:s|ing|ning|es)?\s+(?:in|during)\s+"
    rf"(?P<month>{_NAMES}(?:\s*,?\s*20\d\d\b)?)",
    re.I,
)


def by_edges(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "Which events start in December 2026 and end in January 2027?" """
    found = list(_EDGE_IN.finditer(question))
    if not 1 <= len(found) <= 2 or words_of(_EDGE_IN.sub(" ", question)) - EVENT_WORDS:
        return None
    limits: list[tuple[bool, Window]] = []
    for m in found:
        if (window := month_window(m["month"], years)) is None:
            return None
        limits.append((m["edge"].lower() in ("start", "begin", "commence"), window))
    loose = [r for r in rows if r.cells and r.days and r.semester is None]
    fits = [
        r
        for r in loose
        if all(
            w.start <= (r.days[0] if first else last_day(r.days)) <= w.end for first, w in limits
        )
    ]  # fmt: skip
    if not loose or len(fits) > MAX_LISTED:
        return None
    fits.sort(key=lambda r: r.days)
    say = " and ".join(f"{'start' if first else 'end'} in {w.start:%B %Y}" for first, w in limits)
    title = loose[0].hit.document.title or "The document"
    if not fits:  # every entry was compared, so "none" is an answer
        near = [r for r in loose if any(w.has(r.days) for _, w in limits)]
        if not near:
            return None  # a time the document says nothing about
        checked = f"AskDesk compared the dates of {len(loose)} entries"
        fact = Fact("", checked, (near[0], near[-1]), True)
        return Plan("list", [fact], lead=f"{title} has no entry with this: {say}.")
    entries = "1 entry" if len(fits) == 1 else f"{len(fits)} entries"
    return Plan("list", [fact_of(r, None) for r in fits], lead=f"{title}, {say}: {entries}.")


# --- moved by how many days? (D99) --------------------------------------------------------------

_MOVED = re.compile(
    r"\b(?:moved|postponed|delayed|shifted|pushed(?:\s+back)?|extended|advanced|rescheduled|"
    r"brought\s+forward|changed)\b",
    re.I,
)
_HOW_FAR = re.compile(
    r"\b(?:by\s+)?how\s+(?:many\s+(?:calendar\s+)?(?:days?|weeks?)|much|long|far)\b", re.I
)


def by_move(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "By how many days was the result moved?": the row prints an earlier and a revised date."""
    if not _MOVED.search(question) or not _HOW_FAR.search(question):
        return None
    both = [r for r in rows if len(old_and_new(r)) == 2]
    found = rows_called(_HOW_FAR.sub(" ", _MOVED.sub(" ", question)), both)
    if not found or len(found) > MAX_SHOWN:
        return None
    facts = []
    for row in found:
        old, new = old_and_new(row)
        n = (new - old).days
        way = "later" if n > 0 else "earlier"
        text = f"{row.name}: from {old:%d.%m.%Y} to {new:%d.%m.%Y}, {abs(n)} days {way}"
        facts.append(Fact("", text, (row,), True))
    return Plan("gap", facts)


_EDGE_ON = re.compile(
    r"^\W*(?:which|what)\s+(?P<what>[\w\s/&-]+?)\s+(?:will\s+)?"
    r"(?P<edge>start|begin|commence|end|finish)(?:s|ing|es)?\s+on\s+(?P<day>.+)$",
    re.I,
)


def by_edge_day(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """D99: "Which exams start on 5 January 2027?": every row of that first day."""
    m = _EDGE_ON.search(question)
    days = [w.start for w in days_named(m["day"], years)] if m else []
    if not m or len(days) != 1:
        return None
    wanted = words_of(m["what"]) - EVENT_WORDS
    first = m["edge"].lower() in ("start", "begin", "commence")
    fits = [
        r
        for r in {r.text: r for r in rows if r.cells and r.days}.values()
        if (r.days[0] if first else last_day(r.days)) in days and wanted <= words_of(r.about)
        and (len(r.days) > 1 or not first)
    ]  # fmt: skip
    if not fits or len(fits) > MAX_SHOWN:
        return None
    return Plan("list", [fact_of(r, None) for r in fits])


# --- first or last of a series, one week or month, an office and its days (D99) -------------------

_SERIES_EDGE = re.compile(
    r"^\W*(?:when|on\s+(?:which|what)\s+(?:day|date))\s+(?:does|do|did|will|is|was)\s+(?:the\s+)?"
    r"(?:(?P<one>last|first|final)\s+(?!dates?\b|days?\b)(?P<a>[\w\s'&-]+?)(?:\s+(?:held|scheduled|planned))?"
    r"|(?P<b>[\w\s'&-]+?)\s+(?P<deed>meet|held|take\s+place)\s+for\s+the\s+(?P<two>last|first|final)"
    r"\s+time)(?:\s+(?:in|of|this)\s+(?:this\s+|the\s+)?(?:academic\s+)?year)?\W*$",
    re.I,
)


_NTH = re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I)


def by_series_edge(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "When does the safety board meet for the last time?": one of a numbered series."""
    m = _SERIES_EDGE.search(question)
    found = rows_called(m["a"] or m["b"], rows) if m else []
    # a numbered series, not one deadline that each semester has once
    if len(found) < 2 or not all(r.days and _NTH.search(r.name) for r in found):
        return None
    if len({r.hit.document.id for r in found}) > 1:
        return None
    pick = min if (m["one"] or m["two"]).lower() == "first" else max
    edge = pick(r.days[0] for r in found)
    return Plan("series", [fact_of(r, None) for r in found if r.days[0] == edge])


_SAME_SPAN = re.compile(
    r"^\W*(?:are|is|do|does|will|were)\s+(?:the\s+)?(?P<a>.+?)\s+and\s+(?:the\s+)?(?P<b>.+?)\s+"
    r"(?:both\s+)?(?:(?:fall|take\s+place|happen|held|be)\s+)?(?:in|on)\s+the\s+same\s+"
    r"(?P<span>day|date|week|month)\W*$",
    re.I,
)


def by_same_span(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "Are the open day and the lamp fair in the same week?": Monday to Sunday is a week."""
    m = _SAME_SPAN.search(question)
    pair = [rows_called(m[k], rows) for k in ("a", "b")] if m else []
    # an event of several days can touch two weeks; one listed twice on the same day is clear
    if len(pair) != 2 or any(len({d for r in p for d in r.days}) != 1 for p in pair):
        return None
    if not all(r.days for p in pair for r in p) or pair[0][0] is pair[1][0]:
        return None
    one, two = pair[0][0], pair[1][0]
    a, b, span = one.days[0], two.days[0], m["span"].lower()
    same = (
        a.isocalendar()[:2] == b.isocalendar()[:2] if span == "week"
        else (a.year, a.month) == (b.year, b.month) if span == "month"
        else a == b
    )  # fmt: skip
    kind = "day" if span == "date" else span
    lead = f"{'Yes' if same else 'No, not'}{',' if same else ''} in the same {kind}:"
    return Plan("series", [fact_of(r, None) for r in (one, two)], lead=lead)


_OFFICE_AND_DAYS = re.compile(
    r"^\W*which\s+(?:department|office|directorate|school|centre|center)\s+"
    r"(?:holds?|conducts?|organi[sz]es?|runs?|hosts?|arranges?)\s+(?:the\s+)?(?P<what>.+?),?\s+and\s+"
    r"(?:when|on\s+(?:which|what)\s+(?:days?|dates?))(?:\s+is\s+it)?\W*$",
    re.I,
)


def by_office_and_days(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _OFFICE_AND_DAYS.search(question)
    found = rows_called(m["what"], rows) if m else []
    if not found or not all(has_office(r) and r.days for r in found):
        return None
    return Plan("series", [fact_of(r, None) for r in found])


READERS = (
    by_series_edge,
    by_same_span,
    by_office_and_days,
    by_edge_day,
    by_sure,
    by_doubt,
    by_office,
    by_deadlines,
    by_edges,
    by_move,
)


# --- a meeting is no deadline -------------------------------------------------------------------

_HAS_LIMIT = re.compile(
    r"\b(?:last|deadline|due|submi\w+|regist\w+|appl\w+|window|closing|payment|end)\b", re.I
)


def no_deadline_note(question: str, plan: Plan) -> str:
    """ "What is the deadline for the board meeting?": its date is the day it takes place."""
    if (
        not _DUE.search(question)
        or not plan.facts
        or plan.kind not in ("fields", "codes", "series")
    ):
        return ""
    rows = [f.rows[0] for f in plan.facts]
    if any(not r.cells or r.semester or _HAS_LIMIT.search(r.name) for r in rows):
        return ""
    if len(rows) > 1:
        return "The document prints these as the days they take place, not as deadlines."
    what = "meeting" if re.search(r"\bmeeting\b", rows[0].name, re.I) else "event"
    return f"The document prints this as the day of the {what} itself, not as a deadline."
