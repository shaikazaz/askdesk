"""What a question needs, and the facts code can take from the documents itself (DECISIONS D83).

The owner's failed questions of 23 Dec 2026, one cause each:
- "events of the Directorate of Student Affairs in January and February": the rows stood on
  three pages of an 11-page table; the AI read two of them and said "not found";
- "the odd semester result date": two documents print two dates, the AI saw one;
- "regular and arrear exams of both semesters": the answer had two of the four and nobody
  noticed.

So, before the AI answers, code reads three things from the question and the documents:

1. `Needs`: what a complete answer must have ("odd semester, regular", ...). After the answer
   the same list is checked; a missing part is searched again or named as missing.
2. `RowChoice`: the table rows that fit the names and the months in the question.
3. `Difference`: the same fact with another date in another document.

Everything is general: no document, college or date is named here. Every piece comes from
permissions.visible_chunks(), the one permission filter (SPEC D1), through the caller.
"""

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import product
from types import SimpleNamespace

from app.services.context import Source
from app.services.datecheck import _MONTHS, find_dates
from app.services.dates import MONTHS
from app.services.day_questions import read_day_question
from app.services.durations import dates_in, ranges_in
from app.services.focus import academic_years_in, is_other_year
from app.services.grounding import missing_parts, without_missing
from app.services.periods import Period, inside, outside_note, without_period
from app.services.plan import (
    Fact,
    Plan,
    asks_length,
    closest_facts,
    enough_words,
    make_plan,
    named_scopes,
    semester_periods,
    words_of,
)
from app.services.request import form_words, whole_parts
from app.services.row_questions import no_deadline_note
from app.services.rows import (
    ODD_EVEN,
    SERIAL,
    WEEKDAY,
    WORD,
    Row,
    cells_of,
    plain,
    rows_of,
    semester_of,
)
from app.services.search import SearchHit
from app.services.window import Window, dates_left, days_named, window_in, without_window

# --- 1. what a complete answer needs ----------------------------------------------------------

# Words that split one question into several: naming two of a line asks for each of them.
_KINDS: tuple[tuple[tuple[str, str], ...], ...] = (
    (("odd semester", r"\bodd\b"), ("even semester", r"\beven\b")),
    (("regular", r"\bregular\b"), ("arrear", r"\b(?:arr?ears?|arrers?|supplementary)\b")),
    (("theory", r"\btheory\b"), ("practical", r"\b(?:practicals?|lab)\b")),
    (("UG", r"\b(?:ug|undergraduate)\b"), ("PG", r"\b(?:pg|postgraduate)\b")),
    (("boys", r"\b(?:boys?|men)\b"), ("girls", r"\b(?:girls?|women)\b")),
)
_BOTH_SEMESTERS = re.compile(r"\b(?:both|two|each|all)\s+(?:the\s+)?sem\w*", re.I)
MAX_NEEDS = 6


@dataclass(frozen=True)
class Need:
    label: str  # "odd semester, regular"
    words: tuple[str, ...]  # one pattern for each word that must be there


def needs_of(question: str) -> list[Need]:
    """[] for a question about one thing. "Compare the regular and arrear exams of both
    semesters" needs four: each semester with each kind."""
    groups = []
    for at, kinds in enumerate(_KINDS):
        named = [k for k in kinds if re.search(k[1], question, re.I)]
        if at == 0 and _BOTH_SEMESTERS.search(question):
            named = list(kinds)
        if len(named) > 1:
            groups.append(named)
    if not groups:
        return []
    needs = [
        Need(", ".join(label for label, _ in one), tuple(word for _, word in one))
        for one in product(*groups)
    ]
    return needs if len(needs) <= MAX_NEEDS else []


_MARKER = re.compile(r"\[S(\d+)\]")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")
_MISSING = re.compile(r"\bnot in the documents\b|\bnot (?:given|stated|mentioned|found)\b", re.I)


def _level(line: str) -> int:
    """How deep a line stands: "Odd semester:" is above "- Start: 4 January", also when both
    begin at the left edge."""
    text = line.strip()
    if text.startswith("#"):
        return len(text) - len(text.lstrip("#")) - 10
    kind = 2 if _BULLET.match(line) else 0 if re.search(r":\W*$|^\*\*[^*]+\*\*$", text) else 1
    return 3 * (len(line) - len(line.lstrip())) + kind


def _as_heading(plain: str) -> str:
    """A heading for both ("Odd and even semester exams:") does not say which one a line is."""
    for kinds in _KINDS:
        if sum(bool(re.search(word, plain, re.I)) for _, word in kinds) > 1:
            for _, word in kinds:
                plain = re.sub(word, " ", plain, flags=re.I)
    return plain


def _statements(answer: str, sources: Mapping[int, Source]) -> list[tuple[str, bool]]:
    """(text, says a fact) for every line, with the headings it stands under and the titles of
    its sources: "Start: 4 January 2027 [S9]" under "Regular examinations", from "Revised
    schedule, odd semester"."""
    out: list[tuple[str, bool]] = []
    above: list[tuple[int, str]] = []
    group: list[int] = []  # lines of the block that wait for the marker at its end
    for line in answer.splitlines():
        if not line.strip():
            continue
        level = _level(line)
        while above and above[-1][0] >= level:
            above.pop()
            group = []
        cited = [sources[int(n)] for n in _MARKER.findall(line) if int(n) in sources]
        titles = " ".join(f"{s.title} {s.section or ''}" for s in cited)
        plain = _MARKER.sub(" ", line)
        text = " ".join([*(t for _, t in above), plain, titles])
        fact = bool(re.search(r"\d", _BULLET.sub("", plain))) or bool(_MISSING.search(plain))
        out.append((text, fact))
        if cited:
            for i in group:
                out[i] = (f"{out[i][0]} {titles}", out[i][1])
            group = []
        else:
            group.append(len(out) - 1)
        above.append((level, _as_heading(plain)))
    return out


def unmet(needs: Sequence[Need], answer: str, sources: Mapping[int, Source]) -> list[Need]:
    """The parts of the question no line of the answer is about."""
    if not needs:
        return []
    lines = [text for text, fact in _statements(answer, sources) if fact]
    return [n for n in needs if not any(all(re.search(w, x, re.I) for w in n.words) for x in lines)]


# A small model took the row "Mid-Term Examinations" for "the regular examinations" (own-01).
_MID = re.compile(r"\bmid[\s\-\u2010-\u2014]*(?:term|sem)", re.I)
_FINAL = re.compile(
    r"\b(?:regular|arr?ears?|supplementary|final|end[\s\-\u2010-\u2014]*(?:term|sem)\w*)\b", re.I
)
_EXAM = re.compile(r"\b(?:exam\w*|assessments?)\b", re.I)


def _asks_final_exams(question: str) -> bool:
    return bool(_FINAL.search(question) and _EXAM.search(question) and not _MID.search(question))


def exam_kind_note(question: str, sources: Sequence[Source]) -> list[str]:
    if not _asks_final_exams(question) or not any(_MID.search(s.content) for s in sources):
        return []
    return [
        "the sources also have MID-TERM examinations. They are not the regular examinations: "
        '"regular" means the end-term (end-semester) row. Never give mid-term dates here'
    ]


def without_midterm_dates(answer: str, question: str, sources: Mapping[int, Source]) -> str:
    """Drops a line that gives the dates of a mid-term row under another name, and a heading
    that has nothing left under it. A missing part is honest; a wrong exam date is not."""
    if not _asks_final_exams(question):
        return answer
    rows = [line for s in sources.values() for line in s.content.splitlines()]
    mid = [r for r in rows if _MID.search(r) and not _FINAL.search(r)]
    if not mid:
        return answer
    days = {d for row in rows for _, _, d in dates_in(row)}
    mid_days = [{d for _, _, d in dates_in(r)} for r in mid]
    other_days = [{d for _, _, d in dates_in(r)} for r in rows if r not in mid]
    lines = answer.splitlines()
    about = iter(_statements(answer, sources))
    wrong = set()
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        text, _ = next(about)
        said = {d for _, _, d in dates_in(line, days)}
        if (
            said
            and not _MID.search(text)
            and any(said <= d for d in mid_days)
            and not any(said <= d for d in other_days)
        ):
            wrong.add(i)
    if not wrong:
        return answer
    for i in sorted(wrong, reverse=True):  # the heading above, when nothing else is under it
        above = next((j for j in range(i - 1, -1, -1) if lines[j].strip()), None)
        below = next((j for j in range(i + 1, len(lines)) if lines[j].strip()), None)
        while below in wrong:
            below = next((j for j in range(below + 1, len(lines)) if lines[j].strip()), None)
        if (
            above is not None
            and _level(lines[above]) < _level(lines[i])
            and not _MARKER.search(lines[above])
            and (below is None or _level(lines[below]) <= _level(lines[above]))
        ):
            wrong.add(above)
    return "\n".join(line for i, line in enumerate(lines) if i not in wrong)


# --- 2. the table rows that fit the question --------------------------------------------------

_LISTS = re.compile(
    r"\b(?:list|lists|all|every|which|what|name|names|show|find|identify|give|how many)\b", re.I
)
_MONTH_NAME = "|".join(
    (
        *MONTHS,
        *["jan", "feb", "mar", "apr", "jun", "jul", "aug", "sept", "sep", "oct", "nov", "dec"],
    )
)
_MONTH_YEAR = re.compile(
    rf"(?P<day>\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?)?\b(?P<month>{_MONTH_NAME})\b\.?"
    r"(?!\s+\d{1,2}(?!\d))(?:,?\s*(?P<year>20\d\d))?",
    re.I,
)
_SPAN = re.compile(r"\b(?:between|from|through|to|till|until)\b|[\u2013\u2014]|\s-\s", re.I)
# words that say "a list", not which rows: with only these left the choice is complete
_PLAIN_WORDS = """
    a an the of in on at by for from to and or with during between their its is are was were
    be been do does did i me my we you please can could tell give show list name names find
    identify what which who when all any every each complete full event events programme
    programmes program programs activity activities item items entry entries date dates day
    days detail details organised organized organising organizing conducted conducting hosted
    hosting running doing arranging arranged held
    scheduled planned planning happening celebrated major main important chronological order
    year academic ay semester calendar according include including there how many total number
    per as their month months january february march april may june july august september
    october november december jan feb mar apr jun jul aug sep sept oct nov dec will have has
    university college institute department exact exactly correct precise them
    organise organize host conduct hold holds run runs across throughout over whole entire
"""
_PLAIN = frozenset(_PLAIN_WORDS.split())
MAX_ROWS = 40  # for the AI to read; a list that code writes itself is never cut (D96)
MAX_LISTED = 200
ROW_DOCUMENTS = 5


def months_asked(question: str, years: set[int] | None) -> list[tuple[dt.date, dt.date]]:
    """The months the question names, as date ranges: "January and February 2027", "between
    September and December 2026", "from September 2026 to April 2027". Without a year: of the
    one academic year the question is about (July to June). [] when it names a single day."""
    if window := window_in(question, years):  # D96: "from 3 August to 30 November 2026"
        return [(window.start, window.end)]
    found = list(_MONTH_YEAR.finditer(question))
    # "may" is a month only with a year, or next to another month
    found = [m for m in found if m["month"] != "may" or m["year"] or len(found) > 1]
    if not found or any(m["day"] for m in found):
        return []
    marks: list[list[int | None]] = [
        [_MONTHS[m["month"][:3].lower()], int(m["year"]) if m["year"] else None] for m in found
    ]
    for i in range(len(marks) - 2, -1, -1):  # "January and February 2027"
        month, year = marks[i]
        after_month, after_year = marks[i + 1]
        if year is None and after_year is not None:
            marks[i][1] = after_year - (1 if month > after_month else 0)
    first_year = min(years) if years else None
    whole = []
    for month, year in marks:
        if year is None and first_year is not None and len(years or ()) == 1:
            year = first_year if month >= 7 else first_year + 1
        if year is None:
            return []
        last = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
        whole.append((dt.date(year, month, 1), last))
    if len(whole) == 2 and whole[0] < whole[1]:
        between = question[found[0].end() : found[1].start()]
        before = question[: found[0].start()].lower().rstrip()
        if _SPAN.search(between) or before.endswith(("between", "from")):
            return [(whole[0][0], whole[1][1])]
    return whole


def _in_months(row: Row, months: Sequence[tuple[dt.date, dt.date]]) -> bool:
    if not row.days or not (when := row.period):
        return False
    return any(when[0] <= last and first <= when[1] for first, last in months)


def _without_day(row: Row, months: Sequence[tuple[dt.date, dt.date]]) -> bool:
    """D98: it prints only a month, and that month is asked for."""
    when = None if row.days else row.period
    return bool(when) and any(when[0] <= last and first <= when[1] for first, last in months)


@dataclass(frozen=True)
class RowChoice:
    rows: list[Row]
    named: str  # the cell value the question names ("Directorate of Student Affairs"), or ""
    complete: bool  # code understood the whole question: these rows ARE the answer
    title: str
    periods: tuple[Period, ...] = ()  # D95: "during the odd semester": the dates that count
    outside: int = 0  # rows of the same name before or after them
    window: Window | None = None  # D96: the days the question itself names
    no_day: tuple[Row, ...] = ()  # D98: of the same name and time, with only a month printed

    @property
    def when(self) -> str:
        """ " from 03.08.2026 to 30.11.2026", and that an event partly inside counts too."""
        if not self.window:
            return ""
        partly = any(self.window.cuts(r.days) for r in self.rows)
        return f" {self.window.text}" + (" (at least one day inside)" if partly else "")

    @property
    def of_an_office(self) -> bool:
        """The question names whose rows it wants, not the thing itself ("Room Booking")."""
        return bool(self.named) and any(plain(r.name) != plain(self.named) for r in self.rows)

    def proof(self) -> list[Row]:
        return [r for p in self.periods for r in (p.first, p.last)] + list(self.no_day)

    def missing_in(self, answer: str) -> list[Row]:
        """The rows the answer does not name (most words of the name must be there)."""
        said = set(plain(answer).split())
        out = []
        for row in self.rows:
            words = [w for w in plain(row.name).split() if len(w) > 2]
            if words and sum(w in said for w in words) < 0.7 * len(words):
                out.append(row)
        return out


_OFFICE = re.compile(
    r"^(directorate|department|office|school|cent(?:re|er)|division|faculty|board|cell) of "
)


def _short_name(value: str, asked: str) -> str:
    """D89: people say "Student Affairs events" and "the Commerce department" for the
    "Directorate of Student Affairs" and the "Department of Commerce"."""
    words = plain(value)
    head = _OFFICE.match(words)
    if not head:
        return ""
    own = words[head.end() :]
    said = f"{own} {head[1]}", *([own] if " " in own else [])
    return own if any(f" {s} " in asked for s in said) else ""


_EVENTS = re.compile(r"\b(?:events?|activit\w+|program\w*|celebrations?|functions?)\b", re.I)


def _by_initials(question: str, values: Sequence[str]) -> str:
    """D96: "ECE events", and no glossary entry: the one office whose own words begin so."""
    said = set(re.findall(r"\b[A-Z]{3,6}\b", question))
    fits = []
    for value in values:
        words = plain(value)
        if (head := _OFFICE.match(words)) and find_dates(value) == []:
            own = [w for w in words[head.end() :].split() if w not in ("of", "and", "the", "for")]
            if "".join(w[0] for w in own).upper() in said:
                fits.append(value)
    return fits[0] if len({plain(v) for v in fits}) == 1 else ""


def _is_code(value: str, question: str) -> bool:
    """D96: "Which events are organised by AITI?": an office with a name of one word, written
    in capitals in the document and in the question."""
    return bool(re.fullmatch(r"[A-Z]{3,8}", value.strip())) and bool(
        re.search(rf"\b{value.strip()}\b", question)
    )


def _named_value(asked: str, rows: Sequence[Row], question: str = "") -> str:
    """The longest cell value (two words or more) the question says word for word."""
    best = ""
    for row in rows:
        for value in row.cells.values():
            words = plain(value)
            if (
                len(words) > len(plain(best))
                and (" " in words or _is_code(value, question))
                # D89: "February 2027", the date of an event to be fixed, names no office
                and not all(w in _PLAIN or w.isdigit() for w in words.split())
                and not find_dates(value)
                and f" {words} " in asked
            ):
                best = value
    return best


def choose_rows(
    question: str,
    pieces: Mapping[object, Sequence[SearchHit]],
    *,
    years: set[int] | None = None,
    also: Sequence[str] = (),
) -> RowChoice | None:
    """pieces: the text pieces of the best documents, best document first. also: the question
    with its abbreviations written out (glossary, SPEC D8)."""
    months = months_asked(question, years)
    window = window_in(question, years)
    days = [] if window or months else days_named(question, years)  # "on 3 September 2026"
    if days:
        months = [(d.start, d.end) for d in days]
    if not _LISTS.search(question) and not (months and _EVENTS.search(question)):
        return None
    windows = [window] if window else days
    asked = " " + " | ".join(plain(t) for t in [question, *also]) + " "
    found: list[RowChoice] = []
    for hits in list(pieces.values())[:ROW_DOCUMENTS]:
        title = hits[0].document.title if hits else ""
        if not hits or is_other_year(title, years):
            continue
        rows = [r for r in rows_of(hits) if r.cells]
        named = _named_value(asked, rows, question)
        if not named and _EVENTS.search(question):
            values = dict.fromkeys(v for r in rows for v in r.cells.values())
            named = max((v for v in values if _short_name(v, asked)), key=len, default="")
            named = named or _by_initials(question, list(values))
        if not named and not months:
            continue
        fits = [
            r
            for r in rows
            if (not months or _in_months(r, months))
            and (not named or any(plain(named) in plain(v) for v in r.cells.values()))
        ]
        if not named:  # only months: the rows must also be about the question's topic
            topic = {w[:5] for w in set(plain(question).split()) - _PLAIN if len(w) > 3}
            topic -= {w for w in topic if w.isdigit()}
            fits = [r for r in fits if any(w[:5] in topic for w in plain(r.about).split())]
        by_name = [
            r for r in rows if named and any(plain(named) in plain(v) for v in r.cells.values())
        ]
        periods, all_of_it = (
            _semester_of_rows(question, fits, rows, pieces) if not months else ([], 0)
        )
        if periods:
            fits = inside(periods, fits)
        elif periods == [] and not months:
            fits = _of_semester(question, fits)
        asked_days = months or [(p.start, p.end) for p in periods or ()]
        no_day = tuple(r for r in by_name if _without_day(r, asked_days))
        if not fits:  # D98: "November 2031 (3rd week)" is all the document says
            fits, no_day = list(no_day), ()
        if not fits or len(fits) > MAX_LISTED:
            continue
        columns = {w for r in fits for name in r.cells for w in plain(name).split()}
        # abbreviations in the question ("CSE") belong to the name found through `also`
        # the sentences that ask for the rows: "I'm planning activities. Show me all events of
        # the Directorate ..." has its request in the second one (D86)
        asking = [q for q in re.split(r"(?<=[.?!])\s+", question) if _asks_rows(q, named)]
        limits = without_window(" ".join(asking) or question, windows)
        left = set(plain(without_period(limits)).split())
        left -= _PLAIN | columns | set(plain(named).split())
        left -= {w for w in left if w.isdigit() or (named and _is_short_for(w, named))}
        if all(plain(r.name) != plain(named) for r in fits):
            # D89: "all events of this office, with weekdays, in chronological order": how to
            # show them (D88). A question that names a record itself is the planner's
            layout, _ = form_words(words_of, [r.name for r in fits])
            left -= {w for w in left if words_of(w) <= layout}
        # D96: a day that is still named is a limit nobody applied: this is no complete list
        understood = bool(named) and not left and periods is not None and not dates_left(limits)
        if not understood and len(fits) > MAX_ROWS:
            continue
        outside = max(all_of_it - len(fits), 0)
        outside = max(outside - len(no_day), 0)
        limits_to = windows or [Window(a, b, "") for a, b in months]
        shown = limits_to[0] if len(limits_to) == 1 else None
        found.append(
            RowChoice(fits, named, understood, title, tuple(periods or ()), outside, shown, no_day)
        )
    if not found:
        return None
    # the newest of the documents that have (nearly) all of them: an old calendar may list more
    most = max(len(c.rows) for c in found)
    return max(
        (c for c in found if len(c.rows) * 2 >= most),
        key=lambda c: (bool(c.named), c.rows[0].hit.document.doc_date or dt.date.min),
    )


def _semester_of_rows(
    question: str,
    fits: Sequence[Row],
    rows: Sequence[Row],
    pieces: Mapping[object, Sequence[SearchHit]],
) -> tuple[list[Period] | None, int]:
    """(the dates of the semester the question names, how many rows there were). []: it names
    none, or the rows stand under a semester themselves. None: its dates are unknown."""
    if any(r.semester for r in fits):
        return [], 0
    periods = semester_periods(question, rows)
    if periods is None:  # the events in one document, the semester's dates in the calendar
        for hits in pieces.values():
            if periods := semester_periods(question, rows_of(hits)):
                break
    return periods, len(fits)


def _of_semester(question: str, fits: Sequence[Row]) -> list[Row]:
    named = named_scopes(question)
    return [r for r in fits if not named or r.semester in named]


def _asks_rows(sentence: str, named: str) -> bool:
    return bool(
        "?" in sentence or _LISTS.search(sentence) or (named and plain(named) in plain(sentence))
    )


def _is_short_for(word: str, name: str) -> bool:
    letters = "".join(w[0] for w in plain(name).split() if w not in ("of", "and", "the", "for"))
    return len(word) > 1 and letters.endswith(word)


# --- 3. the same fact with another date in another document -----------------------------------

_SAME = {
    "commencement": "start", "commence": "start", "commences": "start", "begin": "start",
    "begins": "start", "beginning": "start", "starts": "start", "starting": "start",
    "opening": "start", "closing": "end", "ends": "end", "ending": "end", "final": "last",
}  # fmt: skip
_EMPTY_WORDS = """
    the and for from with this that these those will shall are was were been have has not all
    any date dates day days window period semester academic year sem details detail students
    student requested take note above accordingly hereby prepare number schedule monday
    tuesday wednesday thursday friday saturday sunday january february march april may june
    july august september october november december alternate
"""
_EMPTY = frozenset(_EMPTY_WORDS.split())
_OLD_COLUMN = re.compile(r"\b(?:earlier|old|original|previous|existing|before)\b", re.I)
_SENTENCE = re.compile(r"(?<=[a-z)\d]\.)\s+(?=[A-Z])|(?<=\))\s*\.\s+")
MIN_FACT_WORDS = 2
_MAX_FACT = 260


@dataclass(frozen=True)
class DatedFact:
    hit: SearchHit
    label: str
    words: frozenset[str]
    semester: str | None
    days: tuple[dt.date, ...]
    shown: str  # the dates as printed


@dataclass(frozen=True)
class Difference:
    label: str
    facts: list[DatedFact]  # one for each document


def _stems(text: str) -> frozenset[str]:
    words = (_SAME.get(w, w) for w in WORD.findall(text.lower()))
    return frozenset(w[:5] for w in words if len(w) > 2 and not w.isdigit() and w not in _EMPTY)


def _facts_in(hit: SearchHit) -> list[DatedFact]:
    title = hit.document.title or ""
    under = semester_of(hit.chunk.section or "") or semester_of(title)
    out = []
    for line in hit.chunk.content.splitlines():
        cells = cells_of(line)
        if not cells and not find_dates(line):
            under = semester_of(line) or under
            continue
        if cells:
            now = {k: v for k, v in cells.items() if not _OLD_COLUMN.search(k)}
            texts = [", ".join(v for v in now.values() if not SERIAL.match(v))]
        else:
            texts = _SENTENCE.split(line)
        for text in texts:
            dates = find_dates(text)
            if not dates or len(text) > _MAX_FACT:
                continue
            label = text
            for d in reversed(dates):
                label = label[: d.start] + " " + label[d.end :]
            label = re.sub(rf"\(?\b{WEEKDAY}\b\)?", " ", label, flags=re.I)
            words = _stems(label)
            if len(words) >= MIN_FACT_WORDS:
                out.append(
                    DatedFact(
                        hit,
                        " ".join(label.split()).strip(" ,.:;-"),
                        words,
                        semester_of(text) or under,
                        tuple(dict.fromkeys(d.day for d in dates)),
                        " to ".join(dict.fromkeys(d.text for d in dates)),
                    )
                )
    return out


_VERSION_WORD = re.compile(r"\b(?:amended|revised|updated|corrected|final|new|v\d+)\b", re.I)


def _same_paper(title: str) -> tuple[str, frozenset[int]]:
    """ "Amended Academic Calendar for AY 2026-2027" and "2026-07-02 Academic Calendar AY
    2026-27" are two editions of one paper."""
    words = re.findall(r"[a-z]{3,}", _VERSION_WORD.sub(" ", title).lower())
    return " ".join(w for w in words if w != "for"), frozenset(academic_years_in(title))


def older_editions(documents: Sequence) -> set:
    """The ids of documents with a newer, amended edition beside them: their dates are the old
    ones, not a second opinion."""
    old = set()
    for d in documents:
        for other in documents:
            newer = (other.doc_date or dt.date.min) > (d.doc_date or dt.date.min)
            if (
                newer
                and _VERSION_WORD.search(other.title or "")
                and _same_paper(other.title or "") == _same_paper(d.title or "")
                and _same_paper(d.title or "")[1]
            ):
                old.add(d.id)
    return old


# The question is about the old edition itself, or about what changed.
_ASKS_OLD = re.compile(
    r"\b(?:original|old|older|earlier|previous)\s+(?:\w+\s+){0,2}"
    r"(?:calendar|version|edition|schedule|circular|document|dates?|notice|one)\b"
    r"|\bwhat (?:has |was |is |have )?changed\b|\bun-?amended\b"
    r"|\bbefore the (?:amend\w*|revision|change)\b",
    re.I,
)


def asks_for_old(question: str) -> bool:
    return bool(_ASKS_OLD.search(question))


def current_editions(question: str, hits: Sequence[SearchHit]) -> list[SearchHit]:
    """D83: "Amended Calendar AY 2026-27" beside "Calendar AY 2026-27", both published: the
    pieces of the older one leave the ranking, so an old date is never given as today's.
    (The clean way is to upload the amended file as a new version of the first, SPEC B5.)"""
    if asks_for_old(question):
        return list(hits)
    old = older_editions(list({h.document.id: h.document for h in hits}.values()))
    return [h for h in hits if h.document.id not in old]


def differences(
    question: str,
    pieces: Mapping[object, Sequence[SearchHit]],
    years: set[int] | None = None,
) -> list[Difference]:
    """The facts the question asks for that two documents date differently. A fact is asked for
    when the question has all the words of its label ("Date of Result Declaration"). Strict on
    purpose: a missed difference is what we had before, a wrong one would confuse."""
    asked = _stems(question)
    semesters = {m.lower() for m in ODD_EVEN.findall(question)}
    if _BOTH_SEMESTERS.search(question):
        semesters = {"odd", "even"}
    facts: list[DatedFact] = []
    old = older_editions([hits[0].document for hits in pieces.values() if hits])
    for hits in pieces.values():
        if not hits or hits[0].document.id in old:
            continue
        if is_other_year(hits[0].document.title or "", years):
            continue
        for hit in hits:
            for fact in _facts_in(hit):
                if not fact.words <= asked:
                    continue
                if semesters and fact.semester not in semesters:
                    continue
                if years and not any(_in_academic_year(fact.days[0], y) for y in years):
                    continue
                facts.append(fact)
    groups: list[list[DatedFact]] = []
    for fact in sorted(facts, key=lambda f: len(f.words)):
        home = next(
            (
                g
                for g in groups
                if g[0].semester == fact.semester
                and len(g[0].days) == len(fact.days)
                and len(g[0].words & fact.words) >= MIN_FACT_WORDS
                and g[0].words <= fact.words
            ),
            None,
        )
        if home is None:
            groups.append([fact])
        else:
            home.append(fact)
    out = []
    for group in groups:
        by_document: dict[object, dict[tuple, DatedFact]] = {}
        for fact in group:
            by_document.setdefault(fact.hit.document.id, {}).setdefault(fact.days, fact)
        if any(len(found) > 1 for found in by_document.values()):
            continue  # one document has several dates for these words: not one fact
        one_each = [next(iter(found.values())) for found in by_document.values()]
        if len({f.days for f in one_each}) > 1:
            one_each.sort(key=lambda f: f.hit.document.doc_date or dt.date.min, reverse=True)
            out.append(Difference(group[0].label, one_each))
    return out


def _in_academic_year(day: dt.date, first_year: int) -> bool:
    return dt.date(first_year, 6, 1) <= day <= dt.date(first_year + 1, 8, 31)


# --- all three for one question ---------------------------------------------------------------


@dataclass
class Evidence:
    needs: list[Need] = field(default_factory=list)
    rows: RowChoice | None = None
    differences: list[Difference] = field(default_factory=list)
    plan: Plan | None = None  # D86: every fact the question asks for, looked up in the rows
    closest: list[Row] = field(default_factory=list)  # near the question, when it has no plan
    # D91: every text piece of the documents that count, to look rows up by meaning
    pieces: Mapping[object, Sequence[SearchHit]] = field(default_factory=dict, repr=False)

    @property
    def direct(self) -> bool:
        """The rows are the whole answer: no AI is needed to write it."""
        rows = self.rows and self.rows.complete and self.rows.named
        return bool(rows or (self.plan and (self.plan.complete or self.plan.disputed)))

    def notes(self, sources: Sequence[Source]) -> list[str]:
        """For the answer prompt, with the numbers the sources got."""
        number = {s.chunk_id: s.n for s in sources}
        notes = []
        if self.needs:
            notes.append(
                "a complete answer has a separate line for each of: "
                + "; ".join(n.label for n in self.needs)
            )
        if self.rows:
            ids = {r.hit.chunk.id for r in self.rows.rows}
            used = ", ".join(f"S{n}" for i, n in number.items() if i in ids)
            if used and self.rows.complete:
                notes.append(
                    f"AskDesk chose the {len(self.rows.rows)} table rows that fit the question; "
                    f"they are in {used}. Name every one with its date"
                )
            elif used:
                notes.append(f"AskDesk chose table rows that may fit the question: {used}")
        if self.plan and not (self.rows and self.plan.open):
            facts = [
                f"{f.group}: {f.text} [S{n}]"
                for f in self.plan.facts
                if (n := number.get(f.rows[0].hit.chunk.id))
            ]
            if facts and self.plan.open:
                notes.append(
                    "these are all table rows for the days the question names; use the ones that "
                    "fit it: " + "; ".join(facts)
                )
            elif facts:
                notes.append("AskDesk looked up these facts in the tables: " + "; ".join(facts))
            if self.plan.missing:
                notes.append(
                    "still to be found in the sources, or to be named as missing: "
                    + "; ".join(self.plan.missing)
                )
            if self.plan.conflicts:
                notes.append("another document gives a different date for one of them: say both")
        for d in self.differences:
            said = [
                f'{f.shown} in "{f.hit.document.title}" [S{number[f.hit.chunk.id]}]'
                for f in d.facts
                if f.hit.chunk.id in number
            ]
            if len(said) > 1:
                notes.append(
                    f'the documents give different dates for "{d.label}": {"; ".join(said)}. '
                    "Say each date with its document (rule 5)"
                )
        return notes

    @property
    def certain(self) -> bool:
        """Code alone can answer: a search that looks weak must not stop it."""
        return bool(
            self.differences
            or (self.rows and self.rows.complete)
            or (self.plan and (self.plan.complete or self.plan.looked_up))
        )

    def hits(self) -> list[SearchHit]:
        """The pieces the answer cannot do without, for the AI to read first. Of a long table
        only the chosen rows: eight rows from three pages, not three pages."""
        first = {f.hit.chunk.id: f.hit for d in self.differences for f in d.facts}
        by_piece: dict[object, list[Row]] = {}
        chosen = [*self.rows.rows, *self.rows.proof()] if self.rows else []
        if self.plan and not (self.rows and self.plan.open):
            # D87: a cell value named in the question ("Examination Registration") chose its two
            # rows, and nothing pointed the AI to the other facts the plan had found
            chosen += self.plan.rows()
        for row in {(r.hit.chunk.id, r.text): r for r in chosen}.values():
            by_piece.setdefault(row.hit.chunk.id, []).append(row)
        for one, rows in by_piece.items():
            chunk = rows[0].hit.chunk
            part = SimpleNamespace(
                id=one,
                content=_with_titles(rows),
                page=chunk.page,
                section=chunk.section,
                is_ocr=chunk.is_ocr,
                token_count=None,
                chunk_index=chunk.chunk_index,
            )
            first.setdefault(one, SearchHit(part, rows[0].hit.document, 0.0, None, None, None))
        return list(first.values())

    def route(self) -> str:
        """D87: why code did or did not answer alone, in one line."""
        if self.direct:
            return "code: every asked fact was found in the table rows"
        if self.plan is None:
            return "AI: the question is not a list of facts that code can look up"
        if self.plan.open:
            return "AI: the question has a limit that code can't judge"
        if self.plan.missing:
            return "AI: code found no row for: " + "; ".join(self.plan.missing)
        return "AI: the found rows are not the whole answer"

    def fields(self) -> list[dict]:
        """D87: the answer fields the question asks for, each found (where) or missing."""
        plan = self.plan
        if plan is None or not (plan.looked_up or plan.missing):
            return [{"field": n.label, "found": None, "pages": []} for n in self.needs]
        found = [
            {
                "field": f"{f.rows[0].name} ({f.group})" if f.group else f.rows[0].name,
                "found": f.text,
                "pages": sorted({r.hit.chunk.page for r in f.rows if r.hit.chunk.page}),
            }
            for f in plan.facts
        ]
        return found + [{"field": m, "found": None, "pages": []} for m in plan.missing]

    def trace(self) -> dict:
        """For the staff "why this answer?" view."""
        return {
            "route": self.route(),
            "fields": self.fields(),
            "needs": [n.label for n in self.needs],
            "rows": {
                "named": self.rows.named,
                "document": self.rows.title,
                "window": self.rows.window.text if self.rows.window else None,
                "complete": self.rows.complete,
                "rows": [r.text for r in self.rows.rows],
            }
            if self.rows
            else None,
            "plan": self.plan.trace() if self.plan else None,
            "closest": [r.line() or r.text for r in self.closest],
            "differences": [
                {
                    "label": d.label,
                    "dates": [{"title": f.hit.document.title, "date": f.shown} for f in d.facts],
                }
                for d in self.differences
            ],
        }


def _with_titles(rows: Sequence[Row]) -> str:
    """The chosen rows with the title they stand under. Without it "Examination Registration,
    21.04.2027" did not say its semester, and the AI had to guess (D88). Rows without a title
    come first: below another table's title they would seem to belong to it."""
    lines, title = [], ""
    for row in sorted(rows, key=lambda r: bool(r.under)):
        if row.under != title:
            lines.append(row.under)
        title = row.under
        lines.append(row.text)
    return "\n".join(lines)


def _day(document) -> str:
    day = document.doc_date
    return f"{day.day} {day:%b %Y}" if day else "no date"


def unsaid_facts(answer: str, evidence: Evidence, number: Mapping[object, int]) -> list[Fact]:
    """The looked-up facts whose dates the answer does not give. A fact that two documents
    date differently is told with both dates below (`differences`)."""
    told = [set(f.days) for d in evidence.differences for f in d.facts]
    facts = [
        (f, {d for r in f.rows for d in r.days})
        for f in evidence.plan.looked_up
        if all(r.hit.chunk.id in number for r in f.rows)
    ]
    said = {d for _, _, d in dates_in(answer, [d for _, days in facts for d in days])}
    return [f for f, days in facts if not days <= said and days not in told]


def left_open(answer: str, plan: Plan) -> list[str]:
    """What the plan found no row for and no line of the AI's answer is about."""
    said = words_of(answer)
    return [
        m
        for m in plan.missing
        if (words := words_of(m)) and len(words & said) < enough_words(len(words))
    ]


def _told(part: str, facts: Sequence[Fact]) -> bool:
    """Is what the answer calls missing among these facts?"""
    words, semester = words_of(part), semester_of(part)
    return any(
        (not semester or f.rows[0].semester in (semester, None))
        and (words <= (name := words_of(f.rows[0].name)) or name <= words)
        for f in facts
    )


_RELATIVE = re.compile(r"\b(?:before|after|until|till|by|than|not|instead|earlier|later)\b", re.I)


def _rows_named_in(answer: str, sources: Mapping[int, Source]) -> list[Fact]:
    """D88: without a plan, the dated table rows of the sources whose whole name the answer
    says. The number check only asks "does this number stand in the cited source?"."""
    said = words_of(answer)
    out: dict[tuple, Fact] = {}
    for s in sources.values():
        document = SimpleNamespace(id=s.document_id, title=s.title, doc_date=None)
        chunk = SimpleNamespace(id=s.chunk_id, content=s.content, page=s.page, section=s.section)
        for row in rows_of([SearchHit(chunk, document, 0.0, None, None, None)]):
            name = words_of(row.name)
            if row.cells and row.days and len(name) >= 2 and name <= said:
                out.setdefault((name, row.semester, row.days), Fact("", row.line(), (row,)))
    return list(out.values())


def without_mixed_rows(
    answer: str, plan: Plan | None, sources: Mapping[int, Source]
) -> tuple[str, list[str]]:
    """D87: "Registration: 28 October to 6 November" takes its first date from the row above.
    Every number stands in the source, so the grounding check can't see it; the looked-up row
    can. (the answer without such lines, the lines); `completed` then gives the right row."""
    facts = (plan.looked_up if plan else []) or _rows_named_in(answer, sources)
    if not facts:
        return answer, []
    known = {d for f in facts for r in f.rows for d in r.days}
    known |= {f.day for s in sources.values() for f in find_dates(s.content)}
    about = iter(_statements(answer, sources))
    kept, wrong = [], []
    for line in answer.splitlines():
        text = next(about)[0] if line.strip() else ""
        said = {d for _, _, d in dates_in(line, known)}
        words, semester = words_of(text), semester_of(line) or semester_of(text)
        fits = [
            f
            for f in facts
            if len(name := words_of(f.rows[0].name))
            and len(name & words) >= enough_words(len(name))
            and (not semester or f.rows[0].semester in (semester, None))
        ]
        if said and fits and len({words_of(f.rows[0].name) for f in fits}) == 1:
            days = [f.rows[0].days for f in fits]
            pairs = [(r.start, r.end) for r in ranges_in(line, known)]
            half = any((a in d) != (b in d) for a, b in pairs for d in days if len(d) == 2)
            right = any(set(p) <= set(d) for p in pairs for d in days)
            other = all(said.isdisjoint(d) for d in days) and not _RELATIVE.search(line)
            if other or (half and not right):
                wrong.append(line.strip())
                continue
        kept.append(line)
    return "\n".join(kept) if wrong else answer, wrong


def without_foreign_rows(
    answer: str, question: str, evidence: Evidence, years: set[int] | None
) -> tuple[str, list[str]]:
    """D96: asked for the events of one department in a period, a small AI listed those of five
    departments. Name, date and source of every line were right, so the grounding check let
    them pass; the row itself says whose event it is and when. (the answer without such lines,
    the lines)"""
    choice = evidence.rows
    if not choice or not choice.of_an_office:
        return answer, []
    ids = {r.hit.document.id for r in choice.rows}
    rows = [r for k, hits in evidence.pieces.items() if k in ids for r in rows_of(hits)]
    columns = {
        k for r in choice.rows for k, v in r.cells.items() if plain(choice.named) in plain(v)
    }
    months = months_asked(question, years)  # D98: whole months too, not only written-out days

    def fits(row: Row) -> bool:
        own = any(plain(choice.named) in plain(row.cells.get(k, "")) for k in columns)
        return own and (not months or not row.days or _in_months(row, months))

    def names(row: Row) -> set[str]:
        """D98: also "3-Days workshop" for the printed "3-Daysworkshop", and one-word names."""
        name = plain(row.name)
        joined = name.replace(" ", "")
        return ({name} if " " in name else set()) | ({joined} if len(joined) >= 7 else set())

    known = [r for r in rows if columns & set(r.cells)]
    good = {n for r in known if fits(r) for n in names(r)}
    foreign = {n for r in known for n in names(r)} - good
    kept, out = [], []
    for line in answer.splitlines():
        said = f" {plain(line)} "
        joined = said.replace(" ", "")

        def has(name: str, said: str = said, joined: str = joined) -> bool:
            return f" {name} " in said or (" " not in name and name in joined)

        wrong = any(map(has, foreign)) and not any(map(has, good))
        (out if wrong else kept).append(line)
    return ("\n".join(kept), out) if out else (answer, [])


def names_another_office(
    answer: str, question: str, pieces: Mapping[object, Sequence[SearchHit]]
) -> bool:
    """D96: "Who is the head of the Department of A?" was answered with "Directorate of B", a
    cell of another row. An answer of one line that names only another office of the same table
    says nothing about the one asked for."""
    lines = [x for x in answer.splitlines() if x.strip()]
    if len(lines) != 1:
        return False
    rows = [r for hits in pieces.values() for r in rows_of(hits) if r.cells]
    asked, said = f" {plain(question)} ", f" {plain(_MARKER.sub(' ', answer))} "
    offices = {plain(v) for r in rows for v in r.cells.values() if _OFFICE.match(plain(v))}
    own = {o for o in offices if f" {o} " in asked}
    return (
        bool(own)
        and any(f" {o} " in said for o in offices - own)
        and not any(f" {o} " in said for o in own)
    )


_ASKS_ALL = re.compile(r"\b(?:all|every|each|list|which|what)\b", re.I)
NOT_SURE_ALL = (
    "This list may not be complete: AskDesk could not check that it has every entry. Please look "
    "at the source too."
)


def unsure_list(answer: str, question: str, evidence: Evidence) -> bool:
    """A list from table rows that the AI wrote: nobody counted if every row is there (D96)."""
    choice = evidence.rows
    entries = sum(bool(_BULLET.match(x)) for x in answer.splitlines())
    return bool(
        choice
        and choice.of_an_office
        and not choice.complete
        and entries > 1
        and _ASKS_ALL.search(question)
    )


def completed(
    answer: str, evidence: Evidence, sources: Mapping[int, Source]
) -> tuple[str, list[str]]:
    """The checked answer plus the facts it left out, taken from the sources by code, and what
    was added ("rows", "dates"). An empty answer becomes the facts alone."""
    number = {s.chunk_id: n for n, s in sources.items()}
    parts, added = [answer] if answer else [], []
    choice = evidence.rows
    plan = evidence.plan
    if not answer and plan and (plan.complete or plan.disputed):
        parts.append(evidence.plan.answer(number))
        added.append(evidence.plan.kind)
    elif plan and (left := unsaid_facts(answer, evidence, number)):
        # D87: the AI gave one of four facts, or none, and code had all four
        if answer and all(_told(p, left) for p in missing_parts(answer)):
            parts = [without_missing(answer)]
        lead = ["Also asked for, from the tables of the document:"] if answer else []
        parts.append("\n\n".join([*lead, plan.text_of(left, number)]))
        if plan.conflicts and (others := plan.other_dates_text(number)):
            parts.append(others)
        added.append("facts")
    if choice and choice.complete:
        rows = [r for r in choice.missing_in(answer) if r.hit.chunk.id in number]
        rows.sort(key=lambda r: r.day)
        if rows:
            lead = (
                "Also in the same table:"
                if answer
                else f"{choice.title} lists {len(rows)}{choice.when}:"
            )
            if (
                choice.periods
                and not answer
                and all(r.hit.chunk.id in number for p in choice.periods for r in (p.first, p.last))
            ):
                when = "; ".join(
                    p.text()
                    + "".join(
                        f" [S{n}]"
                        for n in dict.fromkeys(number[r.hit.chunk.id] for r in (p.first, p.last))
                    )
                    for p in choice.periods
                )
                lead = f"{choice.title} lists {len(rows)} in this period: {when}."
            parts.append(
                "\n".join(
                    [lead] + [f"- {r.line(choice.named)} [S{number[r.hit.chunk.id]}]" for r in rows]
                )
            )
            if not answer and (vague := [r for r in choice.no_day if r.hit.chunk.id in number]):
                said = "; ".join(
                    f"{r.line(choice.named)} [S{number[r.hit.chunk.id]}]" for r in vague
                )
                parts.append(f"In the same time, printed without an exact day: {said}.")
            if not answer and (note := outside_note(choice.outside)):
                parts.append(note)
            added.append("rows")
    by_plan = not answer and plan is not None and plan.disputed  # it shows both dates itself
    for d in [] if by_plan else evidence.differences:
        facts = [f for f in d.facts if f.hit.chunk.id in number]
        said = {day for _, _, day in dates_in(answer, [x for f in facts for x in f.days])}
        told = [f for f in facts if set(f.days) <= said]
        silent = [f for f in facts if f not in told]
        if len(facts) < 2 or not silent or (answer and not told):
            continue  # an answer with none of these dates is about something else
        which = f" ({facts[0].semester} semester)" if facts[0].semester else ""
        lead = (
            "Another document gives a different date:"
            if answer
            else f'The documents give different dates for "{d.label}"{which}:'
        )
        lines = [
            f"- {f.hit.document.title} ({_day(f.hit.document)}): {f.shown} "
            f"[S{number[f.hit.chunk.id]}]"
            for f in (silent if answer else facts)
        ]
        parts.append("\n".join([lead, *lines]))
        added.append("dates")
    return "\n\n".join(parts), added


def current_pieces(
    pieces: Mapping[object, Sequence[SearchHit]], years: set[int] | None
) -> dict[object, Sequence[SearchHit]]:
    """Without older editions of the same document and documents of other academic years."""
    old = older_editions([hits[0].document for hits in pieces.values() if hits])
    return {
        k: hits
        for k, hits in pieces.items()
        if hits and k not in old and not is_other_year(hits[0].document.title or "", years)
    }


def _naming_the_year(
    pieces: Mapping[object, Sequence[SearchHit]], years: set[int] | None
) -> dict[object, Sequence[SearchHit]]:
    """D98: no calendar of 2027-28 yet, but the one of the year before prints "Commencement of
    Odd Semester AY 2027-28". Only the lines that name the year asked for are kept: all other
    dates of that document are of another year."""
    out = {}
    for key, hits in pieces.items():
        kept = []
        for hit in hits:
            lines = [
                x
                for x in hit.chunk.content.splitlines()
                if cells_of(x) and academic_years_in(x) & (years or set())
            ]
            if lines:
                c = hit.chunk
                part = SimpleNamespace(
                    id=c.id, content="\n".join(lines), page=c.page, section=c.section,
                    is_ocr=c.is_ocr, token_count=None, chunk_index=c.chunk_index,
                )  # fmt: skip
                kept.append(SearchHit(part, hit.document, 0.0, None, None, None))
        if kept:
            out[key] = kept
    return out


_ONE_FACT = ("fields", "codes", "series", "gap", "dates")


def _part_by_part(
    question: str, pieces: Mapping[object, Sequence[SearchHit]], years: set[int] | None
) -> Plan | None:
    """D98: every part of a question planned as a question of its own. Only when all of them are
    found: a missing part is named by the plan of the whole question."""
    parts = whole_parts(question)
    scopes = named_scopes(question)
    out = Plan("fields")
    for part in parts:
        texts = [part]
        if len(scopes) == 1 and not named_scopes(part):
            texts.insert(0, f"{part} in the {scopes[0]} semester")
        for text in texts:
            plan = read_day_question(text, pieces, years) or make_plan(
                text, pieces, months_asked(text, years)
            )
            if plan is not None and plan.complete and plan.kind in _ONE_FACT:
                break
        else:
            return None
        out.partial |= plan.partial
        out.note = out.note or plan.note
        out.facts += [f for f in plan.facts if f.text not in {x.text for x in out.facts}]
    return out if out.facts else None


_BARE_YEAR = re.compile(r"(?<![\d\-\u2010-\u2015/.])20\d\d(?!\s*[\-\u2010-\u2015/]\s*\d|\d)")


def _other_years(question: str, plan: Plan, pieces: Mapping[object, Sequence[SearchHit]]) -> None:
    """D99: "When is the fair in 2027, and when was it in 2026?": one row was found, for one of
    the two years. The same name is looked up in all documents for the other one."""
    asked = {int(y) for y in _BARE_YEAR.findall(question)}
    if plan.kind not in ("fields", "codes") or len(asked) < 2:
        return
    names = {words_of(f.rows[0].name) for f in plan.facts}
    have = {d.year for f in plan.facts for r in f.rows for d in r.days}
    if len(names) != 1 or not have & asked:
        return
    (name,) = names
    for year in sorted(asked - have):
        fits = [
            r
            for hits in pieces.values()
            for r in rows_of(hits)
            if name and (name == words_of(r.name) if r.cells else name <= words_of(r.text))
            and r.days and all(d.year == year for d in r.days)
            and len(r.text.split()) <= SHORT_LINE
        ]  # fmt: skip
        days = {r.days: r for r in reversed(fits)}
        if 1 <= len(days) <= 3:
            for r in days.values():  # two documents, two dates: both, each with its document
                text = r.line() if r.cells else re.sub(r"^\d+\W+", "", r.text)
                plan.facts.append(Fact(r.hit.document.title or "", text, (r,)))
            if len(days) > 1:
                plan.note = f"The documents give different dates for {year}. Please confirm it."
        else:
            plan.missing.append(f"{plan.facts[0].rows[0].name} in {year}")


SHORT_LINE = 25  # words: a line of a list, no paragraph that also names the thing


def gather(
    question: str,
    pieces: Mapping[object, Sequence[SearchHit]],
    *,
    years: set[int] | None,
    also: Sequence[str] = (),
) -> Evidence:
    current = current_pieces(pieces, years) or _naming_the_year(pieces, years)
    rows = choose_rows(question, pieces, years=years, also=also)
    # the rows of a named office or department are a whole answer of their own
    own_name = rows and rows.named and not rows.of_an_office
    if own_name and asks_length(question):
        rows = own_name = None  # D98: "how many days does the league run?" is no list
    plan = None
    if own_name or not (rows and rows.complete):  # D96: one name can be written in two ways
        plan = read_day_question(question, current, years)
        if plan is not None and own_name and len(plan.facts) < len(rows.rows):
            plan = None
    if plan is None and not (rows and rows.complete):
        plan = make_plan(question, current, months_asked(question, years))
        if plan is None or not (plan.complete or plan.disputed):
            plan = _part_by_part(question, current, years) or plan
    if plan is not None and (plan.complete or plan.disputed):
        _other_years(question, plan, pieces)
    if plan is not None and (plan.complete or plan.disputed or plan.kind == "check"):
        rows = None
        plan.note = plan.note or no_deadline_note(question, plan)  # D98
    known = rows or (plan and plan.facts)
    closest = [] if known else closest_facts(question, current)
    if plan and plan.open and not rows and len(plan.facts) <= 6:
        closest = plan.rows()  # if the AI finds no answer, what is printed for that day
    differ = differences(question, pieces, years)
    if plan is not None and plan.facts and (plan.complete or plan.disputed):
        # D89: "end-term feedback and examination registration" has all the words of "end-term
        # examinations", which nobody asked for: only the facts of the answer can differ
        days = {d for f in plan.facts for r in f.rows for d in r.days}
        differ = [d for d in differ if any(days & set(f.days) for f in d.facts)]
    return Evidence(
        needs=needs_of(question),
        rows=rows,
        differences=differ,
        plan=plan,
        closest=closest,
        pieces=current,
    )
