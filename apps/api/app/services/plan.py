"""What a question asks for, as a list of facts, and where each one stands (DECISIONS D86).

The AI is good at wording and poor at bookkeeping: asked for six deadlines, a small model gave
one and did not notice. So code reads the question first, writes down every fact a complete
answer needs, and looks each one up in the table rows of the published documents:

- codes:  "every CLA-1, CLA-2 and CLA-3 deadline for both semesters"  -> 3 x 2 facts;
- fields: "when classes start, when teaching ends and when results are declared", also one
  field alone, and "how many days is the winter break?" (counted by code);
- list:   "all Governing Body meetings": rows that differ only in their number;
- overview: "summarise the even semester": its tables, row by row;
- gap:    "how many days are between the last day of teaching and the exams?";
- days:   "what is happening on 8 December 2026?", "events in September 2026";
- range:  "after teaching ends, what happens until the results are declared";
- totals: "compare the working days: total, busiest month, difference" (sums by code);
- check:  "which dates in this document look wrong?" (services/date_audit.py).

A plan is `complete` only when every fact was found exactly once and nothing in the question
is left over. Then the rows are the answer and no AI is needed. When another document prints
another date for the same thing, the plan is `disputed`: code shows both. Otherwise the AI
answers, gets the rows that were found, and the missing facts are named. No document, college
or date is named here: words are compared with words.
"""

import datetime as dt
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from app.services.calculations import asked_sums
from app.services.conditions import (
    base_name,
    condition_of,
    one_of_each_rule,
    rows_for_asker,
    with_exceptions,
    without_group,
)
from app.services.date_audit import asks_for_check, audit, mentions_check
from app.services.datecheck import find_dates
from app.services.periods import Period, inside, periods_in
from app.services.request import (
    EDGES,
    asked_name,
    asks_clock,
    form_words,
    has_clock,
    read_request,
    wants_order,
    without_clock,
)
from app.services.rows import SERIAL, WEEKDAY, Row, last_day, plain, rows_of, semester_of

MAX_FACTS = 40
MAX_MOVE_DAYS = 200  # a revised date is at most so far from the first one

# --- words -------------------------------------------------------------------------------------

_SAME_WORD = {
    "start": "starts starting started commence commences commencement commencing begin begins "
    "beginning open opening opens",
    "end": "ends ending ended finish finishes finished last close closes closing conclude "
    "concludes deadline deadlines due",
    "publish": "publishes published publishing publication declare declares declared declaration "
    "announce announced announcement release released releases",
    "submit": "submits submitted submission submissions submitting enter entered entering entry "
    "upload uploaded uploading",
    "exam": "exams examination examinations test tests",
    "class": "classes teaching taught lectures instruction",
    "timetable": "timetables schedule schedules",
    "register": "registration registrations registering registered reregister reregistration",
    "holiday": "holidays vacation vacations break breaks",
    "fill": "fills filling filled",
}
# "feedback submission" asks for the row "Window for filling the feedback"
_MEETS = {"submit": "fill"}
_CANON = {word: name for name, words in _SAME_WORD.items() for word in words.split()}
_EMPTY_WORDS = """
    a an the of in on at by for from to and or with during between their its it is are was were
    be been do does did i im me my we you your please can could would will shall may should must
    tell give
    show list name find identify what which when all any every each both two one complete full
    exact exactly year ay semester semesters sem odd even calendar according include including
    there per as this that these those date dates day days take takes taking place happen happens
    happening held hold conducted conducts conducting hosts hosted hosting organises organizes
    scheduled compare comparison between chronological order arrange
    them also then have has had get got need want know important details detail information info
    respective respectively document documents mentioned given following window windows period
    periods
    """
_EMPTY = frozenset(_EMPTY_WORDS.split())
_PEOPLE = frozenset(("student",))  # "winter break for students": said or not, the same row
# what is done ABOUT a thing: "exams" are not "exam registration" or "release of the schedule"
_ABOUT = frozenset(
    ("publish", "submit", "register", "timetable", "apply", "issue", "mark", "grade", "feedbac")
)
_GENERIC = frozenset((*_SAME_WORD, "mark", "course", "academi", "meeting", "event"))
COMMON_WORDS = _GENERIC
_COMPOUND = (
    (re.compile(r"\bmid[\s\-\u2010-\u2015]*(?:term|sem(?:ester)?)s?\b", re.I), "midterm"),
    (re.compile(r"\bend[\s\-\u2010-\u2015]*(?:term|sem(?:ester)?)s?\b", re.I), "endterm"),
    (re.compile(r"\b(re|pre)[\-\u2010-\u2015](?=[a-z])", re.I), r"\1"),
    (re.compile(r"\bacademic\s+years?\b", re.I), " "),
    # D98: "hand in the course files" is their submission
    (re.compile(r"\b(?:hand|turn)(?:s|ed|ing)?\s+in\b", re.I), "submit"),
)
_CODE = re.compile(r"\b([A-Z]{2,6})[\s\-\u2010-\u2015]?(\d{1,3})\b(?![\-\u2010-\u2015/]\d)")
_NO_CODE = frozenset(("AY", "NO", "RS", "INR", "USD", "PM", "AM"))
_TOKEN = re.compile(r"[a-z]+\d*|\d+[a-z]+")


def codes_in(text: str) -> list[str]:
    """["cla1", "cla2"] for "CLA-1 and CLA 2": the names a document gives to its items."""
    found = [f"{m[1].lower()}{int(m[2])}" for m in _CODE.finditer(text) if m[1] not in _NO_CODE]
    return list(dict.fromkeys(found))


@lru_cache(maxsize=8192)
def words_of(text: str) -> frozenset[str]:
    """The words that carry the meaning, each in one form: "teaching ends" and "Last Day of
    Teaching" are both {class, end}."""
    codes = codes_in(text)
    text = _CODE.sub(lambda m: m[0] if m[1] in _NO_CODE else " ", text)
    for pattern, word in _COMPOUND:
        text = pattern.sub(word, text)
    out = set(codes)
    for word in _TOKEN.findall(text.lower().replace("'", "").replace("\u2019", "")):
        if word in _EMPTY or len(word) < 3:
            continue
        name = _CANON.get(word, word)
        out.add(name if name in _SAME_WORD else name.removesuffix("s")[:7])
    return frozenset(out)


# a row for one kind only ("re-registration of arrear courses") must be asked for by that word
_ONE_KIND = words_of("arrear backlog supplementary late special provisional")
# D95: "(Tentative)" is how sure a date is, not another kind of thing. It is always shown with
# the row; asked without it, a row without it comes first
_STATUS = words_of("tentative")


# --- the plan ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    group: str  # the heading it stands under: "Odd Semester - AY 2026-27"
    text: str  # "Last Day of Teaching: 30.11.2026, Monday"
    rows: tuple[Row, ...]  # what proves it
    calculated: bool = False  # worked out by code from these rows, not printed
    warning: str = ""  # why the printed date looks wrong (services/date_audit.py)


@dataclass
class Plan:
    kind: str  # codes | fields | series | gap | days | overview | range | totals | check
    facts: list[Fact] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    lead: str = ""
    conflicts: list[Row] = field(default_factory=list)  # another document dates it differently
    form: list[str] = field(default_factory=list)  # how to show the facts, nothing to find
    note: str = ""  # said after the facts
    partial: bool = False  # a part of the question has no answer, and the lead says so (D95)
    open: bool = False  # the question has a limit code can't judge: the AI picks from the rows

    @property
    def complete(self) -> bool:
        found = bool(self.facts or self.lead)
        return found and not self.missing and not self.conflicts and not self.open

    @property
    def disputed(self) -> bool:
        """Every fact was found, and a few other documents print another date: both are shown."""
        found = bool(self.facts) and not self.missing and not self.open
        return found and 1 <= len(self.conflicts) <= 3

    @property
    def looked_up(self) -> list[Fact]:
        """D87: one row for one asked fact. It stays true when another part of the question was
        not found, so it reaches the AI and the student in every case."""
        return self.facts if self.kind in ("fields", "codes") and not self.open else []

    def rows(self) -> list[Row]:
        found = [r for f in self.facts for r in f.rows] + self.conflicts
        return list({(r.hit.chunk.id, r.text): r for r in found}.values())

    def answer(self, number: Mapping[object, int]) -> str:
        """number: chunk id -> source number. Every line has its sources."""
        text = self.text_of(self.facts, number)
        if not self.disputed:
            return text
        first = self.facts[0].rows[0].hit.document
        if newer := self._changed_by(first):
            # D99: a later circular that changes the date comes first, not the old calendar
            told = "\n".join(self._lines_of(newer, number))
            older = [r for r in self.conflicts if r not in newer]
            return "\n\n".join(
                [
                    "The newest document about this changes the date:",
                    told,
                    f"Before that, {_named(first)} had:",
                    text,
                    *(["Also printed:", "\n".join(self._lines_of(older, number))] if older else []),
                ]
            )
        return "\n\n".join([f"From {_named(first)}:", text, self.other_dates_text(number)])

    def _changed_by(self, first) -> list[Row]:
        """The rows of the newest other document, when it is newer than the first one and says
        that it changes something. Else []: nobody knows which date holds."""
        dated = [r for r in self.conflicts if r.hit.document.doc_date]
        if not dated or not first.doc_date or len(self.facts) != 1:
            return []
        newest = max(r.hit.document.doc_date for r in dated)
        found = [r for r in dated if r.hit.document.doc_date == newest]
        says = all(
            _CHANGES.search(f"{r.hit.document.title} {_whole(r, self.facts[0])}") for r in found
        )
        return found if newest > first.doc_date and says else []

    def _lines_of(self, rows: Sequence[Row], number: Mapping[object, int]) -> list[str]:
        rows = sorted(rows, key=lambda r: r.hit.document.doc_date or dt.date.min, reverse=True)
        return [
            f"- {_named(r.hit.document)}: {_whole(r, self.facts[0])} [S{number[r.hit.chunk.id]}]"
            for r in rows
            if r.hit.chunk.id in number
        ]

    def other_dates_text(self, number: Mapping[object, int]) -> str:
        lines = [
            f"- {_named(r.hit.document)}: {_whole(r, self.facts[0])} [S{number[r.hit.chunk.id]}]"
            for r in self.conflicts
            if r.hit.chunk.id in number
        ]
        other = "Another document has another date. Please check which one applies to you:"
        return "\n\n".join([other, "\n".join(lines)]) if lines else ""

    def text_of(self, facts: Sequence[Fact], number: Mapping[object, int]) -> str:
        if len(facts) == 1 and not self.lead:
            (fact,) = facts
            where = f" ({fact.group})" if fact.group else ""
            cited = dict.fromkeys(number[r.hit.chunk.id] for r in fact.rows)
            marks = "".join(f"[S{n}]" for n in cited)
            return f"{fact.text}{where}{_warned(fact)} {marks}{self._after()}"
        lines = [self.lead] if self.lead else []
        group = None
        for fact in facts:
            if fact.group != group and (fact.group or group):
                lines += ["", f"**{fact.group or 'Other tables'}**", ""]
            group = fact.group
            cited = dict.fromkeys(number[r.hit.chunk.id] for r in fact.rows)
            marks = "".join(f"[S{n}]" for n in cited)
            lines.append(f"- {fact.text}{_warned(fact)} {marks}")
        return "\n".join(lines).strip() + self._after()

    def _after(self) -> str:
        return f"\n\n{self.note}" if self.note else ""

    def records(self) -> list[dict]:
        """Every fact with where it comes from: for the trace and for `proved`."""
        return [
            {
                "group": f.group,
                "name": r.name,
                "text": f.text,
                "dates": [d.isoformat() for d in _days(r)],
                "calculated": f.calculated,
                "warning": f.warning or None,
                "document_id": str(r.hit.document.id),
                "chunk_id": str(r.hit.chunk.id),
                "page": r.hit.chunk.page,
                "row": r.text,
            }
            for f in self.facts
            for r in f.rows
        ]

    def trace(self) -> dict:
        return {
            "kind": self.kind,
            "complete": self.complete,
            "facts": [
                {
                    "group": f.group,
                    "text": f.text,
                    "calculated": f.calculated,
                    "from": [f"p. {r.hit.chunk.page}: {r.text}" for r in f.rows][:6],
                }
                for f in self.facts
            ],
            "missing": self.missing,
            "form": self.form,
            "records": self.records()[:MAX_FACTS],
            "conflicts": [f"{r.hit.document.title}: {r.text}" for r in self.conflicts],
        }


_CHANGES = re.compile(
    r"\b(?:revis\w+|instead\s+of|postpon\w+|reschedul\w+|amend\w*|corrigend\w+|read\s+as|"
    r"changed?|will\s+now|now\s+be|preponed|earlier\s+date)\b",
    re.I,
)


def _whole(row: Row, fact: Fact) -> str:
    """A row as a line; of running text the whole sentence with the date, not half of it."""
    from app.services.quoted_rule import sentences_of  # it reads the words of this module

    if row.cells:
        return row.line()
    name = words_of(fact.rows[0].name)
    fits = [
        (len(name & words_of(x)), x)
        for x in sentences_of(row.hit.chunk.content)
        if set(row.days) & {f.day for f in find_dates(x)}
    ]
    best = max(fits, key=lambda x: x[0], default=(0, ""))
    return best[1] if best[0] else _LIST_MARK.sub("", row.text)


def _warned(fact: Fact) -> str:
    return f". Please check: {fact.warning}" if fact.warning else ""


# "th 5. Results ...": the number of the paragraph, and a raised "th" that slid before it
_LIST_MARK = re.compile(r"^(?:(?:st|nd|rd|th)\s+)?\d{1,2}\.\s+")


def _named(document) -> str:
    """The title with its date, once: many titles start or end with the date themselves."""
    title, day = document.title or "a document", document.doc_date
    return title if day is None or find_dates(title) else f"{title} ({day:%d.%m.%Y})"


# --- looking a phrase up in the rows -----------------------------------------------------------

_BOTH = re.compile(r"\b(?:both|two|each|all)\s+(?:the\s+)?sem\w*", re.I)
_RANGE_WORD = re.compile(r"\b(?:windows?|periods?|from\b.*\bto)\b", re.I)


def _named_scopes(question: str) -> list[str]:
    if _BOTH.search(question):
        return ["odd", "even"]
    return [s for s in ("odd", "even") if re.search(rf"\b{s}\b", question, re.I)]


def _scopes(question: str, rows: Sequence[Row]) -> list[str | None]:
    if named := _named_scopes(question):
        return list(named)
    have = [s for s in ("odd", "even") if any(r.semester == s for r in rows)]
    return list(have) or [None]


def _days(row: Row) -> tuple[dt.date, ...]:
    return row.days


_LETTERHEAD = re.compile(r"\bref\b|\breference\b|\bcircular\b|\bletter\b|\bdated\b", re.I)


def _real_tables(rows: Sequence[Row]) -> list[Row]:
    """A letterhead ("Ref: ADC/21, dated: 01.12.2026") looks like a row: columns that no other
    row has, named like one. It counts as a sentence."""
    shared = Counter(tuple(r.cells) for r in rows)
    return [
        replace(r, cells={})
        if shared[tuple(r.cells)] == 1
        and any(_LETTERHEAD.search(k) for k in r.cells)
        and not any(SERIAL.match(v) for v in r.cells.values())
        else r
        for r in rows
    ]


def find_row(phrase: str, rows: Sequence[Row], scope: str | None, *, extra=frozenset()):
    """The one row the phrase is about: its name has every word of the phrase and the fewest
    others. None: no row has them all, two rows fit equally well, or the best one is about
    more than was asked. scope "": rows that belong to no semester."""
    wanted = (words_of(phrase) | extra) - _PEOPLE
    if wanted == {"start"} and scope and re.search(r"\bsem", phrase, re.I):
        wanted |= {"class"}  # "when does the odd semester start?"; its end is no single row
    if not wanted:
        return None
    is_range = bool(_RANGE_WORD.search(phrase))
    edges = wanted & {"start", "end"}
    row = _closest_name(wanted, rows, scope, is_range, by_name=bool(extra))
    if row is None and edges and wanted - edges:
        # "when does winter break end": the row is the whole period, and prints both ends
        row = _closest_name(wanted - edges, rows, scope, True, by_name=bool(extra))
        if row is None:  # D98: "when does the convocation start?": it has one day
            one = _closest_name(wanted - edges, rows, scope, False, by_name=bool(extra))
            itself = one and not words_of(one.name) & (edges | _ABOUT | EDGES)
            row = one if itself and len(_days(one)) == 1 else None
    return row


def _closest_name(
    wanted: frozenset[str], rows: Sequence[Row], scope: str | None, is_range: bool, by_name: bool
) -> Row | None:
    fits = []
    for row in rows:
        days = _days(row)
        other_scope = scope is not None and (row.semester or "") != scope
        if not days or other_scope or (is_range and len(days) < 2):
            continue
        name = words_of(base_name(row.name)) - _PEOPLE  # D95: "(Except ...)" is no topic
        more = name - wanted
        one_kind = more & _ONE_KIND and "regular" not in name
        if all(w in name or _MEETS.get(w) in name for w in wanted) and not one_kind:
            choices = more & _choices(row.name)  # "Project/ Seminar/ Internship" is one thing
            extra = len(more) - max(0, len(choices) - 1)
            fits.append((extra + 2 * len(more & _ABOUT), row))
    if not fits:
        return None
    least = min(n for n, _ in fits)
    best = {(_days(r), words_of(r.name)): r for n, r in fits if n == least}
    if len(best) != 1:
        return None
    if len(wanted) == 1 and least:  # "the results", "the feedback": only if nothing else fits
        if wanted <= _GENERIC or len({_days(r) for _, r in fits}) > 1:
            return None
    elif not by_name and least > max(2, len(wanted)):  # extra: "CLA-2" names the row by itself
        return None
    return next(iter(best.values()))


def find_rows(phrase: str, rows: Sequence[Row], scope: str | None) -> list[Row]:
    """The row of the phrase; when it is a rule with an exception ("For the 8th semester",
    "Except the 8th semester"), all rows of that rule (D95)."""
    row = find_row(phrase, rows, scope)
    if row is None:
        row = find_row(phrase, one_of_each_rule(rows, words_of), scope)
    return with_exceptions(row, rows, words_of) if row else []


def semester_periods(question: str, rows: Sequence[Row]) -> list[Period] | None:
    """The dates of the semesters the question names (services/periods.py)."""
    return periods_in(question, rows, _named_scopes(question), find_row)


def in_semester(question: str, found: Sequence[Row], rows: Sequence[Row]) -> list[Row] | None:
    """Of rows that belong to no semester (events, meetings) those within the semester the
    question names. None: when that is, the rows do not say."""
    loose = [r for r in found if r.semester is None]
    if not loose or not (scopes := _named_scopes(question)):
        return list(found)
    periods = semester_periods(question, rows)
    if periods is None:
        return None
    return [r for r in found if r.semester in scopes or r in inside(periods, loose)]


_SLASH_LIST = re.compile(r"[\w\-]+(?:\s*/\s*[\w\-]+)+")


def _choices(name: str) -> frozenset[str]:
    """D89: {project, seminar, internship, practical} of "Marks of Project/ Seminar/ Internship/
    Practical Courses": what the row is valid for. Counted one by one they made the row look
    like it was about something else than "the assessment marks deadline"."""
    return words_of(" ".join(m[0].replace("/", " ") for m in _SLASH_LIST.finditer(name)))


def _covers(row: Row, phrase: str) -> bool:
    """Is the phrase only one of the things this found row is valid for ("practical courses")?"""
    choices, words = _choices(row.name), words_of(phrase)
    return bool(words & choices) and words <= words_of(row.name) and not words & _ABOUT


def only_for(name: str) -> frozenset[str]:
    """What a row is only for: {"arrear"} of "Window for Arrear Examinations"; nothing for
    "Regular & Arrear"."""
    words = words_of(name)
    return frozenset() if "regular" in words else words & _ONE_KIND


_NEVER_BOTH = (frozenset(("midterm", "endterm")),)


def other_kind(thing: str, name: str) -> bool:
    """A mid-term row for an end-term question: near in meaning, and never the same thing."""
    asked, have = words_of(thing), words_of(name)
    return any(asked & two and have & two and not asked & have & two for two in _NEVER_BOTH)


# what takes place itself, with the words that only say which one or which end of it
_HELD = words_of("exam class midterm endterm start end next upcoming final regular")
_HELD |= _ONE_KIND | _STATUS


def about_it(thing: str, name: str) -> bool:
    """D92: "Release of the End Term Exam Schedule" is done about the exams; it is no answer to
    "when do the exams start?". Asked for "exam results", "publication" is no such word."""
    asked = words_of(thing)
    return bool(asked) and asked <= _HELD and bool((words_of(name) & _ABOUT) - asked)


def dated_elsewhere(plan: Plan, pieces: Mapping[object, Sequence]) -> list[Row]:
    """Other dates for the plan's facts in the other documents that were read."""
    own = {r.hit.document.id for f in plan.facts for r in f.rows}
    rows = [_real_tables(rows_of(hits)) for k, hits in pieces.items() if hits and k not in own]
    return other_dates(plan, [r for found in rows for r in found])


def other_semester_note(question: str, plan: Plan, pieces: Mapping[object, Sequence]) -> str:
    """D92: "When do the exams start?" found in a circular for the even semester only: say so,
    and name the documents that date the same thing for the other semester."""
    have = {f.rows[0].semester for f in plan.facts}
    if _named_scopes(question) or len(have) != 1 or None in have:
        return ""
    (semester,) = have
    things = [words_of(f.rows[0].name) - {"start", "end"} for f in plan.facts]
    own = {r.hit.document.id for f in plan.facts for r in f.rows}
    titles = dict.fromkeys(
        r.hit.document.title
        for k, hits in pieces.items()
        if hits and k not in own
        for r in rows_of(hits)
        if r.days and r.semester and r.semester != semester
        and any(t and t <= words_of(r.about) for t in things)
    )  # fmt: skip
    if not titles:
        return ""
    other = "odd" if semester == "even" else "even"
    return (
        f"This is for the {semester} semester. For the {other} semester see: "
        f"{'; '.join(list(titles)[:3])}, or ask again with the semester."
    )


def _title(row: Row, scope: str | None) -> str:
    half = r"^[a-z]|\.\s|\.$|\b(?:is|are|hereby|as\s+follows)\b"
    if row.under and len(row.under) <= 70 and not re.search(half, row.under):
        return row.under  # a title, not half a sentence that stood above the table
    return f"{scope.capitalize()} semester" if scope else ""


def _fact(row: Row, scope: str | None, *, weekdays: bool = False) -> Fact:
    text, days = row.line(), _days(row)
    if weekdays and days and not re.search(rf"\b{WEEKDAY}\b", row.text, re.I):
        names = " to ".join(f"{d:%A}" for d in days)  # asked for, not printed: the calendar knows
        return Fact(_title(row, scope), f"{text} ({names}, by the calendar)", (row,), True)
    return Fact(_title(row, scope), text, (row,))


# for services/meaning.py, which finds the rows by meaning and shows them the same way
find_scopes, title_of, fact_of = _scopes, _title, _fact
named_scopes, with_length = _named_scopes, lambda fact: _with_length(fact)
real_tables = _real_tables

_SENTENCE = re.compile(r"(?<=[.?!])\s+|\n+")
_ASKS_DATE = re.compile(
    r"\b(?:when|dates?|deadlines?|windows?|timelines?|schedules?|starts?|ends?|due)\b", re.I
)
_ASKS_OTHER = re.compile(
    r"\b(?:who|whom|why|how|where|explain|duration|long|gap|earlier|later|longer|shorter|"
    r"difference|reason|rules?|polic(?:y|ies)|fees?|eligib\w+|procedure|if)\b",
    re.I,
)


_SERIES = re.compile(r"\b[A-Z]{2,6}\b(?!\s?[\-\u2010-\u2015]?\s?\d)")


def _with_series(question: str, rows: Sequence[Row]) -> str:
    """ "all CLA deadlines" -> "all CLA-1 CLA-2 CLA-3 deadlines": the numbers the tables have."""
    names = sorted({c for r in rows for c in codes_in(r.name)})

    def written_out(m: re.Match) -> str:
        found = [n for n in names if re.fullmatch(rf"{m[0].lower()}\d+", n)]
        return " ".join(f"{m[0]}-{n[len(m[0]) :]}" for n in found) or m[0]

    return _SERIES.sub(written_out, question)


def _by_codes(question: str, rows: Sequence[Row]) -> Plan | None:
    if re.search(r"\b(?:all|every|each|both|list)\b", question, re.I):
        question = _with_series(question, rows)
    codes = codes_in(question)
    if not codes or not _ASKS_DATE.search(question) or _ASKS_OTHER.search(question):
        return None
    asking = " ".join(s for s in _SENTENCE.split(question) if codes_in(s))
    if not _ASKS_DATE.search(asking):
        return None
    layout, _ = form_words(words_of, [r.name for r in rows if r.cells])
    rest = words_of(asking) - set(codes) - layout
    plan = Plan("codes")
    scopes = _scopes(question, rows)
    for scope in scopes:
        found = []
        for code in codes:
            row = find_row("", rows, scope, extra=rest | {code})
            label = re.sub(r"(?<=[a-z])(?=\d)", "-", code).upper()
            if row is None:
                plan.missing.append(f"{label}{f', {scope} semester' if scope else ''}")
            else:
                found.append(_fact(row, scope))
        plan.facts += sorted(found, key=lambda f: _days(f.rows[0]))
    return plan


_SPLIT = re.compile(r"[,;:?.]\s+|\s+(?:and|&)\s+|\b(?:when|what)\b", re.I)


_ASKS_LENGTH = re.compile(
    r"\b(?:how many (?:(?:elapsed|full|whole|calendar|total|more) ){0,3}(?:days|weeks)(?: long)?|"
    r"how long|(?:total )?number of (?:(?:elapsed|full|whole|calendar) ){0,3}(?:days|weeks)|"
    r"(?:the )?(?:total )?duration(?: of)?)\b",
    re.I,
)
_OTHER_DAYS = re.compile(
    r"\b(?:exam|examination|working|business|week|teaching|class|test)[\s-]*days?\b", re.I
)


def _both_ends(phrase: str, rows: Sequence[Row], scope: str | None) -> list[Row]:
    """The row that prints both ends, or the row of the start and the row of the end."""
    if row := find_row(f"{phrase} period", rows, scope):
        return [row]
    ends = [find_row(f"{phrase} {edge}", rows, scope) for edge in ("start", "end")]
    return [r for r in ends if r is not None]


def _with_column(phrase: str, rows: Sequence[Row], scope: str | None) -> Row | None:
    """ "venue of the museum visit": the row of the museum visit, when it has a venue."""
    words = words_of(phrase)
    columns = {w for r in rows for name in r.cells for w in words_of(name)}
    asked = words & columns
    if not asked or not words - columns:
        return None
    kept = " ".join(m for m in _TOKEN_ANY.findall(phrase) if not words_of(m) & asked)
    row = find_row(kept, rows, scope)
    return row if row and asked <= words_of(" ".join(row.cells)) else None


_TOKEN_ANY = re.compile(r"[\w\-\u2010-\u2015]+")


# "..., who organises it, ...": the line of the thing itself shows its office (D98)
_ITS_OFFICE = re.compile(
    r",?\s*(?:\band\s+)?\b(?:who|(?:which|what)\s+(?:department|office|directorate|school|club))\s+"
    r"(?:(?:is|are|will)\s+)?(?:organi[sz]\w*|conduct\w*|host\w*|runs?)\s+(?:it|them|this|that)\b"
    r"|,?\s*\band\s+(?:its|their|the)\s+(?:organi[sz]ing\s+)?(?:departments?|offices?|organi[sz]ers?)"
    r"(?=\W*$)",
    re.I,
)
_OFFICE_COLUMN = re.compile(r"\b(?:organi[sz]\w+|departments?|offices?|directorates?)\b", re.I)


def has_office(row: Row) -> bool:
    return any(_OFFICE_COLUMN.search(k) for k in row.cells)


def _without_day(phrase: str, rows: Sequence[Row]) -> list[Row]:
    """The rows with exactly this name that print a month and no day: "Hostel Day: April"."""
    wanted = words_of(phrase)
    return [
        r
        for r in rows
        if r.cells and not r.days and r.period and wanted and words_of(r.name) == wanted
    ]


def _by_fields(question: str, rows: Sequence[Row]) -> Plan | None:
    """Every fact of the question looked up by its name."""
    asks_office = _ITS_OFFICE.search(question)
    plan = _by_phrases(_ITS_OFFICE.sub(" ", question) if asks_office else question, rows)
    if plan and asks_office and not any(has_office(f.rows[0]) for f in plan.facts):
        plan.missing.append("who organises it")
    return plan


def _by_phrases(question: str, rows: Sequence[Row]) -> Plan | None:
    length = bool(_ASKS_LENGTH.search(question)) and not _OTHER_DAYS.search(question)
    if length:
        question = _ASKS_LENGTH.sub(" ", question)
        question = re.sub(r"\b(?:last|run|go on|continue|open)\b", " ", question, flags=re.I)
    if clock := asks_clock(question):  # D95: the rows first; _no_time says what they lack
        question, length = without_clock(question), False
    named = _named_scopes(question)
    asked = read_request(
        question,
        split=_SPLIT,
        sentence=_SENTENCE,
        judged=_ASKS_OTHER,
        words_of=words_of,
        names=[r.name for r in rows if r.cells],
    )
    to_find = " ".join([*asked.facts, *asked.form])
    dated = clock or asked.in_order or _ASKS_DATE.search(question) or _RANGE_WORD.search(question)
    if not (length or dated) or not to_find:
        return None
    phrases = asked.facts
    if not phrases and not asked.both_ends:
        phrases = asked.form  # "when does the odd semester start?": all there is
    if not 1 <= len(phrases) <= 8:
        return None
    both_ends = asked.both_ends and not length
    plan = Plan("fields", form=asked.form)
    # no semester in the question: every one that has the fact, and rows outside semesters
    scopes = named or [s for s in ("odd", "even", "") if any((r.semester or "") == s for r in rows)]
    lost: list[tuple[str, str]] = []  # (phrase, scope)
    found_once = set()
    for scope in scopes:
        here = len(plan.facts)
        for phrase in phrases:
            if any(_covers(f.rows[0], phrase) for f in plan.facts[here:]):
                found_once.add(phrase)
                continue
            if both_ends:
                found = _both_ends(phrase, rows, scope)
            else:
                found = find_rows(phrase, rows, scope)
                if not found and (one := _with_column(phrase, rows, scope)):
                    found = [one]
            for row in found:
                fact = _fact(row, scope, weekdays=asked.weekdays)
                plan.facts.append(_with_length(fact) if length else fact)
            whole = len(found) == 2 or any(len(set(_days(r))) > 1 for r in found)
            if found and (whole or not both_ends):
                found_once.add(phrase)
            else:
                lost.append((phrase, scope))
    for phrase in [] if length else phrases:  # D98
        if phrase not in found_once and (monthly := _without_day(phrase, rows)):
            plan.facts += [_fact(r, None) for r in monthly]
            found_once.add(phrase)
            lost = [(p, s) for p, s in lost if p != phrase]
    # "and the venue": a column of the found rows, which the answer line shows
    columns = [words_of(" ".join(f.rows[0].cells)) for f in plan.facts]
    shown = {p for p, _ in lost if columns and all(words_of(p) <= c for c in columns)}
    plan.form += [p for p in phrases if p in shown]
    if named:
        plan.missing = [f"{asked_name(p)} ({s} semester)" for p, s in lost if p not in shown]
    else:
        plan.missing = [asked_name(p) for p in phrases if p not in found_once and p not in shown]
    plan.missing += asked.judged
    if length and any(len(_days(f.rows[0])) != 2 for f in plan.facts):
        if len(plan.facts) != 1 or plan.missing or between_two(question):
            return None
        # D98: "how long is the summer break?", and only its first day is printed
        plan.lead = "The document prints only one date for this, so the days can't be counted:"
        plan.partial = True
    return plan


def _with_length(fact: Fact) -> Fact:
    days = _days(fact.rows[0])
    if len(days) != 2 or days[1] < days[0]:
        return fact
    count = (days[1] - days[0]).days + 1
    text = f"{fact.text}. That is {count} calendar days, counting both dates"
    return Fact(fact.group, text, fact.rows, True)


# --- rows that differ only in their number -----------------------------------------------------

_ALL_OF = re.compile(r"\b(?:all|every|each|list|dates|meetings|which|what are)\b", re.I)
_NUMBER = re.compile(r"\b\d+(?:st|nd|rd|th)?\b|\([^)]*\)", re.I)


def _by_series(
    question: str, rows: Sequence[Row], months: Sequence[tuple[dt.date, dt.date]] = ()
) -> Plan | None:
    """ "all Governing Body meetings", "the IQAC meeting in January"."""
    if _ASKS_OTHER.search(question) or not (_ALL_OF.search(question) or months):
        return None
    wanted = words_of(_without_months(question) if months else question)
    named = [
        r
        for r in rows
        if r.cells and _days(r) and len(wanted & words_of(r.name)) >= 2
        and wanted <= words_of(f"{r.name} {r.under} {r.hit.chunk.section or ''}")
    ]  # fmt: skip
    if len(named) < 2 or len({plain(_NUMBER.sub(" ", r.name)) for r in named}) != 1:
        return None
    if len({r.table[0] for r in named}) != 1 or len({r.name for r in named}) != len(named):
        return None  # one name twice (odd and even semester) is no series: _by_fields
    if scopes := _named_scopes(question):
        named = [r for r in named if r.semester in scopes]
    if months:
        named = [r for r in named if any(a <= _days(r)[0] <= b for a, b in months)]
    plan = Plan("series")
    plan.facts = [_fact(r, None) for r in sorted(named, key=lambda r: _days(r)[0])]
    return plan if plan.facts else None


_MONTH_NAME = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b(?:[\s,'-]*(?:20)?\d{2}\b)?",
    re.I,
)
MONTH_NAME = _MONTH_NAME


def _without_months(text: str) -> str:
    return _MONTH_NAME.sub(" ", text)


_ASKS_LIST = re.compile(
    r"\b(?:timeline|schedule|activit(?:y|ies)|milestones?|events?|everything|happens?|"
    r"important dates|key dates|all (?:the )?dates|steps)\b",
    re.I,
)
_AFTER = re.compile(
    r"\bafter\s+(?P<a>.+?),?\s+(?:what|which|list|show|give|tell)\b.*?"
    r"\b(?:until|till|before|up\s?to)\s+(?P<b>[^,.?;]+)",
    re.I | re.S,
)
_FROM_TO = re.compile(
    r"\b(?:from|between)\s+(?P<a>.+?)\s+(?:to|until|till|and|up\s?to)\s+(?P<b>[^,.?;]+)",
    re.I | re.S,
)


without_months = _without_months


def _by_range(question: str, rows: Sequence[Row]) -> Plan | None:
    found = _AFTER.search(question) or _FROM_TO.search(question)
    if not found or not _ASKS_LIST.search(question) or _ASKS_OTHER.search(question):
        return None
    if not words_of(found["a"]) or not words_of(found["b"]):
        return None  # "between January and March": services/evidence.py, months_asked
    plan = Plan("range")
    for scope in _scopes(question, rows):
        first, last = find_row(found["a"], rows, scope), find_row(found["b"], rows, scope)
        for phrase, row in ((found["a"], first), (found["b"], last)):
            if row is None:
                plan.missing.append(f"{phrase}{f' ({scope} semester)' if scope else ''}")
        if first is None or last is None:
            continue
        start, end = _days(first)[0], _days(last)[-1]
        if start > end or first.table != last.table:
            plan.missing.append(f"{found['a']} to {found['b']}")
            continue
        between = [
            r
            for r in rows
            if r.table == first.table and (d := _days(r)) and d[0] <= end and start <= d[-1]
        ]
        between.sort(key=lambda r: (_days(r)[0], r is not first))
        plan.facts += [_fact(r, scope) for r in between]
    return plan if len(plan.facts) <= MAX_FACTS else None


# --- the days between two dates ----------------------------------------------------------------

_BETWEEN = re.compile(
    r"\b(?:between|from)\s+(?P<a>.+?)\s+(?:and|to|until|till|up\s?to)\s+(?P<b>[^,.?;]+)",
    re.I | re.S,
)


def _edge(phrase: str, row: Row, usual: int) -> dt.date:
    """The date meant of a period: "the start of the exams" is its first, else the usual one."""
    asked = (words_of(phrase) & {"start", "end"}) - words_of(row.name)
    at = {frozenset({"start"}): 0, frozenset({"end"}): -1}.get(asked, usual)
    return _days(row)[at]


edge_of = _edge


# "how many days after A does B begin", "how many days before B is A" (D95)
_VERB = r"(?:do|does|did|is|are|was|were|will|would|shall|should|can)"
_AFTER_DAYS = re.compile(
    rf"\b(?:days|long)\s+after\s+(?P<a>.+?),?\s+{_VERB}\s+(?P<b>[^,.?;]+)", re.I | re.S
)
_BEFORE_DAYS = re.compile(
    rf"\b(?:days|long)\s+before\s+(?P<b>.+?),?\s+{_VERB}\s+(?P<a>[^,.?;]+)", re.I | re.S
)
_SEPARATE = re.compile(
    r"\bdays\s+(?:separate|divide|lie\s+between|pass\s+between)\s+(?P<a>.+?)\s+(?:and|from)\s+"
    r"(?P<b>[^,.?;]+)",
    re.I | re.S,
)
_BOTH_COUNTED = re.compile(
    r",?\s*\(?\b(?:if\s+|when\s+)?(?:you\s+)?(?:count(?:ing|ed)?|includ(?:ing|e|ed)|inclusive\s+of)\s+"
    r"(?:both(?:\s+(?:of\s+)?(?:the\s+)?(?:days?|dates?|ends?))?|the\s+first\s+and\s+(?:the\s+)?last"
    r"(?:\s+(?:days?|dates?))?)(?:\s+(?:are|is)\s+counted)?\)?|,?\s*\(?\binclusive(?:ly)?\b\)?",
    re.I,
)
_NONE_COUNTED = re.compile(
    r",?\s*\(?\b(?:exclud(?:ing|e|ed)|without\s+counting|not\s+counting)\s+(?:both|the\s+(?:two|first\s+"
    r"and\s+(?:the\s+)?last))(?:\s+(?:of\s+)?(?:the\s+)?(?:days?|dates?|ends?))?\)?"
    r"|,?\s*\(?\bexclusive(?:ly)?\b\)?",
    re.I,
)
_ASKS_WEEKS = re.compile(r"\bweeks\b", re.I)
_ASKS_GAP = re.compile(r"\b(?:gap|how far apart|kitne din)\b", re.I)


def asks_length(question: str) -> bool:
    """Is a number of calendar days asked for? "Working days" are counted in their own table."""
    asked = _ASKS_LENGTH.search(question) or _ASKS_GAP.search(question)
    return bool(asked) and not _OTHER_DAYS.search(question) and not asks_clock(question)


_TWO_ENDS = re.compile(
    r"\b(?:after|before|between|since|separate|apart|gap|until|till|from\b.*\bto)\b", re.I | re.S
)


def between_two(question: str) -> bool:
    """ "How many days after X is Y": the length of one period is no answer."""
    return bool(_TWO_ENDS.search(question))


def gap_fact(
    question: str,
    first: Row,
    last: Row,
    start: dt.date,
    end: dt.date,
    group: str,
    *,
    names: bool = True,
) -> Fact:
    """The days between two printed dates, counted by code. Both counts are named: "4 days
    after" is not "5 days with both dates"."""
    n = (end - start).days
    dates = f"from {start:%d.%m.%Y} to {end:%d.%m.%Y}"
    if names:
        dates = f"from {start:%d.%m.%Y} ({first.name}) to {end:%d.%m.%Y} ({last.name})"
    if _ASKS_WEEKS.search(question):
        weeks, days = divmod(n, 7)
        rest = f" and {days} day{'s' if days > 1 else ''}" if days else ""
        text = f"{weeks} weeks{rest} {dates} ({n} days)"
    elif _NONE_COUNTED.search(question):
        text = f"{max(n - 1, 0)} days in between, {dates}, neither date counted; {n} days apart"
    elif _BOTH_COUNTED.search(question):
        text = f"{n + 1} calendar days {dates}, both dates counted; {n} days apart"
    else:
        text = f"{n} days {dates}; {n + 1} when both dates are counted, {max(n - 1, 0)} in between"
    return Fact(group, text, (first, last), True)


_FIRST_DAY = re.compile(r"\bfirst\s+(?:day|date)\s+of\b", re.I)
_ONLY_NUMBER = re.compile(r"\s*(?:the\s+)?\d+(?:st|nd|rd|th)\s*", re.I)
_NUMBERED = re.compile(r"\s*(?:the\s+)?\d+(?:st|nd|rd|th)\s+(?P<name>.+)", re.I | re.S)


def _by_gap(question: str, rows: Sequence[Row]) -> Plan | None:
    """ "How many days are there between the last day of teaching and the exams?" """
    if not asks_length(question):
        return None
    plain_question = " ".join(
        _BOTH_COUNTED.sub(" ", _NONE_COUNTED.sub(" ", question)).split()
    ).strip(" ,")
    plain_question = _FIRST_DAY.sub("start of", plain_question)  # D98
    found = next(
        (m for p in (_AFTER_DAYS, _BEFORE_DAYS, _SEPARATE) if (m := p.search(plain_question))), None
    )
    ordered = found is not None and found.re is not _SEPARATE
    found = found or _BETWEEN.search(plain_question)
    if not found:
        return None
    before = _ASKS_GAP.sub(" ", _ASKS_LENGTH.sub(" ", plain_question[: found.start()]))
    before = re.sub(
        r"\bhow many(?:\s+(?:elapsed|calendar|full|whole))*\s*$", " ", before, flags=re.I
    )
    if words_of(before) or words_of(plain_question[found.end() :]):
        return None
    plan = Plan("gap")
    said_a, said_b = found["a"], found["b"]
    if _ONLY_NUMBER.fullmatch(said_a) and (whole := _NUMBERED.fullmatch(said_b)):
        said_a = f"{said_a} {whole['name']}"  # "between the 29th and the 30th board meeting"
    own_a, own_b = _named_scopes(said_a), _named_scopes(said_b)
    if len(own_a) == len(own_b) == 1:
        pairs = [(own_a[0], own_b[0])]  # "the end of the odd ... the start of the even semester"
    else:
        pairs = [(s, s) for s in _named_scopes(question) or _scopes(question, rows)]
        # D98: events and meetings belong to no semester
        if not _named_scopes(question) and not any(
            find_rows(x, rows, s) for x in (said_a, said_b) for s, _ in pairs if s
        ):
            pairs = [("", "")]
        elif not _named_scopes(question) and not any(
            find_rows(said_a, rows, s) and find_rows(said_b, rows, s) for s, _ in pairs
        ):
            pairs = [(None, None)]  # one of each: each must be the only one of its name
    for scope_a, scope_b in pairs:
        firsts, lasts = find_rows(said_a, rows, scope_a), find_rows(said_b, rows, scope_b)
        # D98: "between the farewell day and the even semester exams": an event has no semester
        if not firsts and lasts and not own_a:
            firsts = find_rows(said_a, rows, "")
        if not lasts and firsts and not own_b:
            lasts = find_rows(said_b, rows, "")
        if len(firsts) != 1 or len(lasts) != 1:  # none, or a rule with an exception
            plan.missing.append(f"{found['a']} to {found['b']}")
            continue
        first, last = firsts[0], lasts[0]
        start, end = _edge(said_a, first, -1), _edge(said_b, last, 0)
        if first.name == last.name and scope_a == scope_b:
            return None
        if start > end:
            if ordered:  # "how many days after X is Y", and Y comes first
                n = (start - end).days
                text = (
                    f"{end:%d.%m.%Y} ({last.name}) is {n} days before {start:%d.%m.%Y} "
                    f"({first.name}), not after it"
                )
                plan.facts.append(Fact(_title(first, scope_a), text, (last, first), True))
                continue
            if len(lasts[0].days) > 1 or len(firsts[0].days) > 1:
                return None
            first, last, start, end = last, first, end, start
        group = _title(first, scope_a) if scope_a == scope_b else ""
        plan.facts.append(gap_fact(question, first, last, start, end, group))
    return plan


# --- things asked for by their whole printed name ----------------------------------------------

_BRACKET = re.compile(r"\(([^()]*)\)")
_SHORT_NAME = re.compile(r"[A-Z][A-Z\-]{2,}(?:\s*'?\d{2,4})?")
_COUNTER = re.compile(r"\b\d+(?:st|nd|rd|th)?\b")
COUNTER = _COUNTER
MIN_NAME_WORDS = 3


def short_names(name: str) -> list[str]:
    """ "Conference on Smart Materials (ICSM 2031)" -> ["ICSM"]."""
    inside_brackets = [m[1].strip() for m in _BRACKET.finditer(name)]
    return [re.sub(r"\s*'?\d{2,4}$", "", x) for x in inside_brackets if _SHORT_NAME.fullmatch(x)]


def _printed_names(row: Row) -> list[str]:
    """ "International Conference on Smart Materials (ICSM 2031) (Tentative)" -> its name
    without the brackets, and "icsm"."""
    names = [plain(_BRACKET.sub(" ", row.name))]
    if len(names[0].split()) < MIN_NAME_WORDS:
        names = []
    for m in _BRACKET.finditer(row.name):
        if _SHORT_NAME.fullmatch(m[1].strip()):
            names.append(plain(re.sub(r"\s*'?\d{2,4}$", "", m[1].strip())))
    return names


def _by_name(question: str, rows: Sequence[Row]) -> Plan | None:
    """D95: "When is the Conference on Quantum, AI, and Connected Systems?": split at its commas
    and at its "and", the name was looked up as three things. A name the document prints is one
    thing, and every row with this name is shown."""
    dated = asks_clock(question) or _ASKS_DATE.search(question)
    if not dated or _ASKS_OTHER.search(question) or asks_length(question):
        return None
    left = f" {plain(without_clock(question))} "
    names: dict[str, list[Row]] = {}
    for row in rows:
        # events and meetings; what every semester has ("Midterm Exams") is asked per semester
        if row.cells and row.days and row.semester is None:
            for name in _printed_names(row):
                names.setdefault(name, []).append(row)
    plan, seen = Plan("fields"), set()
    for name in sorted(names, key=len, reverse=True):
        if f" {name} " not in left:
            continue
        left = left.replace(f" {name} ", "  ")
        same = names[name]
        if len(name.split()) >= MIN_NAME_WORDS and not _COUNTER.search(name):
            # "the Safety Board meeting": the 4th, the 5th and the 6th one
            same = [
                r
                for other, found in names.items()
                if _COUNTER.sub(" ", other).split() == name.split()
                for r in found
            ]
        for row in same:
            if (row.under, row.name, row.days) not in seen:
                seen.add((row.under, row.name, row.days))
                plan.facts.append(_fact(row, None))
    rest = re.sub(r"\b(?:19|20)\d{2}\b", " ", left)
    own = frozenset().union(*(words_of(f.rows[0].name) for f in plan.facts))
    if not plan.facts or words_of(rest) - EDGES - own or _COUNTER.search(rest):
        return None
    if _named_scopes(rest):
        fits = in_semester(rest, [f.rows[0] for f in plan.facts], rows)
        plan.facts = [f for f in plan.facts if f.rows[0] in (fits or ())]
    return plan


# --- a time of day -----------------------------------------------------------------------------


TIME_OF_DAY = "the time of day"


# what a question can ask about a thing besides its date: its name, how it is asked for and how
# a text that has it looks (D96)
_BESIDES: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "the venue",
        re.compile(
            r"\b(?:venues?|locations?|where|(?:what|which)\s+(?:place|room|hall|building|block))\b",
            re.I,
        ),
        re.compile(r"\b(?:venues?|location|auditorium|halls?|rooms?|building|blocks?)\b", re.I),
    ),
    (
        "the fee",
        re.compile(
            r"\bhow\s+much\b|\bwhat(?:\s+(?:is|are|will\s+be)|.?s)\s+(?:the\s+)?(?:\w+\s+){0,3}?"
            r"(?:fees?|cost|price|charges?)\b(?!\s+(?:payment|deadline|date|last))",
            re.I,
        ),
        re.compile(r"\b(?:fees?|costs?|price|charges?|INR|Rs)\b|\u20b9", re.I),
    ),
    (
        "the speaker or guest",
        re.compile(r"\b(?:speakers?|chief\s+guests?|keynote)\b", re.I),
        re.compile(r"\b(?:speakers?|guests?|keynote)\b", re.I),
    ),
)


def besides_the_date(question: str) -> list[tuple[str, re.Pattern[str]]]:
    """[(what else is asked, what a text with it looks like)]"""
    return [(name, looks) for name, asks, looks in _BESIDES if asks.search(question)]


def no_time(plan: Plan, question: str) -> None:
    """D95: "What is the exact timing of the exams?" and the rows print only dates. Dates are no
    answer to that: the time is still missing."""
    dated = plan.facts and plan.kind in ("fields", "codes", "series")
    printed = any(has_clock(r.text) for f in plan.facts for r in f.rows)
    if dated and not printed and asks_clock(question):
        plan.missing.append(TIME_OF_DAY)
    if dated:  # D96: "What is the venue of the workshop?" was answered with its date
        for name, looks in besides_the_date(question):
            if not any(looks.search(r.text) for f in plan.facts for r in f.rows):
                plan.missing.append(name)


def told_without_time(plan: Plan | None, pieces: Mapping[object, Sequence]) -> Plan | None:
    """Only the time is missing, and no text of the documents read has any clock time: then
    code can say so, with the dates. Where some text has one, it may be the one asked for, and
    the AI reads it."""
    looks = {TIME_OF_DAY: has_clock} | {name: look.search for name, _, look in _BESIDES}
    if plan is None or plan.conflicts or not plan.missing or set(plan.missing) - set(looks):
        return None
    texts = [h.chunk.content for hits in pieces.values() for h in hits]
    if any(looks[name](text) for name in plan.missing for text in texts):
        return None
    title = plan.facts[0].rows[0].hit.document.title or "The document"
    lead = f"{title} gives the date, but not {' or '.join(plan.missing)}. The dates it prints:"
    return replace(plan, missing=[], lead=lead, partial=True)


# --- everything on a day or in a month ---------------------------------------------------------

_ANYTHING = words_of(
    "events event activities activity programmes programme programs program functions function "
    "celebrations occasions anything something everything planned organised organized "
    "university college campus going"
)


def _span_name(a: dt.date, b: dt.date) -> str:
    """ "September 2026", "September 2026 to April 2027", "03.08.2026 to 30.11.2026"."""
    if a.day != 1 or (b < dt.date.max and (b + dt.timedelta(days=1)).day != 1):
        return f"{a:%d.%m.%Y} to {b:%d.%m.%Y}"
    return f"{a:%B %Y}" if (a.year, a.month) == (b.year, b.month) else f"{a:%B %Y} to {b:%B %Y}"


def _by_days(
    question: str, rows: Sequence[Row], months: Sequence[tuple[dt.date, dt.date]]
) -> Plan | None:
    """All rows of all tables whose dates touch the day or the months of the question. Any
    other word ("first week", "for the library", "is there a class") is a limit code can't
    judge: then the plan is `open` and the AI answers from these rows."""
    dates = find_dates(question)
    if dates:
        rest = question
        for f in reversed(sorted(dates, key=lambda f: f.start)):
            rest = f"{rest[: f.start]} {rest[f.end :]}"
        if len(dates) > 1 or re.search(r"\d|\b(?:before|after|until|till|since|by)\b", rest, re.I):
            return None
        asked, when = [(dates[0].day, dates[0].day)], f"{dates[0].day:%d.%m.%Y}"
    elif months:
        rest, asked = _without_months(question), list(months)
        when = ", ".join(_span_name(a, b) for a, b in asked)
        if re.search(r"\b(?:before|after|until|till|since|by|start\w*|end\w*)\b", rest, re.I):
            return None
    else:
        return None
    words = words_of(rest)
    more = words - _ANYTHING or not (words or dates or re.search(r"\bhappen", rest, re.I))
    found, scopes = {}, _named_scopes(question)
    for row in rows:
        days = _days(row)
        if not row.cells or not days or (scopes and row.semester and row.semester not in scopes):
            continue
        if any(days[0] <= last and first <= last_day(days) for first, last in asked):
            found.setdefault((row.hit.document.id, row.text), row)
    if not found or len(found) > MAX_FACTS:
        return None
    place = {r.table: i for i, r in reversed(list(enumerate(found.values())))}
    listed = sorted(found.values(), key=lambda r: (place[r.table], _days(r)))
    titles = dict.fromkeys(_named(r.hit.document) for r in listed)
    count = f"{len(listed)} entry" if len(listed) == 1 else f"{len(listed)} entries"
    lead = f"For {when} the tables of {'; '.join(titles)} have {count}:"
    more = bool(more or _ASKS_OTHER.search(rest))
    return Plan("days", [_fact(r, None) for r in listed], lead=lead, open=more)


# --- one semester at a glance -------------------------------------------------------------------

_OVERVIEW = re.compile(
    r"\b(?:summar\w+|overview|timeline|(?:important|key|main|major|all(?: the)?)\s+dates)\b", re.I
)
_OVERVIEW_WORDS = words_of(
    "summarise summarize summary overview timeline important key main major quick short brief whole"
)


def _by_overview(question: str, rows: Sequence[Row]) -> Plan | None:
    """ "Summarise the even semester": the rows of the tables that carry the semester's name.
    A small AI picks five of twenty-four rows and leaves out the exams."""
    scopes = _named_scopes(question)
    if not scopes or not _OVERVIEW.search(question) or _ASKS_OTHER.search(question):
        return None
    if words_of(question) - _OVERVIEW_WORDS:
        return None
    plan = Plan("overview")
    for scope in scopes:
        titled = [
            r
            for r in rows
            if r.cells and _days(r) and r.semester == scope and scope in r.under.lower()
            and not words_of(r.under)
        ]  # fmt: skip
        if not titled:
            plan.missing.append(f"{scope} semester")
        order = {r.table: i for i, r in reversed(list(enumerate(titled)))}
        titled.sort(key=lambda r: (order[r.table], _days(r)))
        plan.facts += [_fact(r, scope) for r in titled]
    return plan if len(plan.facts) <= 2 * MAX_FACTS else None


# --- totals of a table -------------------------------------------------------------------------

_ASKS_TOTAL = re.compile(
    r"\b(?:totals?|sum|busiest|highest|most|maximum|max|largest|lowest|fewest|least|minimum|"
    r"smallest|differences?|combined|altogether|compare|comparison|how many|number of)\b",
    re.I,
)
_HIGH = re.compile(r"\b(?:busiest|highest|most|maximum|max|largest)\b", re.I)
_LOW = re.compile(r"\b(?:lowest|fewest|least|minimum|smallest|lightest)\b", re.I)
_CALC_WORDS = words_of(
    "total totals sum busiest highest most maximum max largest lowest fewest least minimum "
    "smallest lightest difference differences combined altogether compare number count months "
    "month monthly quarter overall calculate many how print printed add adds adding check verify "
    "discrepancy discrepancies mismatch mismatches match matches agree value values report"
)
# "calculate both monthly sums and identify any discrepancies": the sum itself is asked for
_ASKS_SUM = re.compile(
    r"\bsums?\b|\badd(?:s|ed|ing)?\s+up\b|\bcalculat\w+|\bverif\w+|\bdiscrepan\w+|\bmismatch\w*"
    r"|\bprinted\s+totals?\b",
    re.I,
)
_TOTAL = re.compile(r"\b(?:grand\s+|sub)?-?totals?\b", re.I)


def _amount(text: str) -> Decimal | None:
    digits = text.strip().replace(",", "")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", digits):
        return None
    try:
        return Decimal(digits)
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class TotalRow:
    row: Row
    name: str  # "Total Working days"
    total: Decimal
    parts: tuple[tuple[str, Decimal], ...]  # (("July-26", 0), ("August-26", 19), ...)

    @property
    def added(self) -> Decimal:
        return sum((v for _, v in self.parts), Decimal(0))


def total_row(row: Row) -> TotalRow | None:
    """The last row of a table of numbers: "Total Days | 0 | 19 | ... | Total Working days: 96"."""
    cells = [(k, v) for k, v in row.cells.items() if not SERIAL.match(v) or _amount(v) is not None]
    if len(cells) < 4 or _amount(cells[0][1]) is not None:
        return None
    label, values = cells[0][1], [(k, _amount(v)) for k, v in cells[1:]]
    name, total = values[-1]
    if any(v is None for _, v in values) or not _TOTAL.search(name):
        return None
    if not _TOTAL.search(label) and not words_of(label) <= words_of(name):
        return None
    return TotalRow(row, name, total, tuple(values[:-1]))


def _one_month(question: str, rows: Sequence[Row]) -> Plan | None:
    """ "How many working days are there in October 2026?": one column of the table."""
    months = {m[0].lower()[:3] for m in _MONTH_NAME.finditer(question)}
    years = set(re.findall(r"\b20(\d{2})\b", question))
    wanted = words_of(_without_months(question)) - _CALC_WORDS
    if len(months) != 1 or len(years) > 1 or not wanted:
        return None
    fits = []
    for t in filter(None, map(total_row, rows)):
        about = f"{t.name} {t.row.under} {t.row.hit.chunk.section or ''}"
        if wanted <= words_of(about):
            fits += [(t, k, v) for k, v in t.parts if k.lower()[:3] in months]
    if years:
        fits = [f for f in fits if re.search(rf"{next(iter(years))}\s*$", f[1])]
    if len(fits) != 1:
        return None
    t, label, value = fits[0]
    name = re.sub(r"\b(?:grand\s+)?total\s+", "", t.name, flags=re.I)
    group = t.row.under or t.row.hit.chunk.section or ""
    return Plan("totals", [Fact(group, f"{label}: {value} {name.lower()}", (t.row,))])


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _asked_columns(
    question: str, months: Sequence[str], tables: Sequence[TotalRow]
) -> list[str] | None:
    """The columns for "from January to June 2027" or "in March and April"; None when a month
    has no column, or the year is another one."""
    if len(tables) != 1:
        return None
    columns = {k.lower()[:3]: k for k, _ in tables[0].parts}
    names = list(dict.fromkeys(m[:3] for m in months))
    if len(names) == 2 and re.search(
        r"\b(?:to|until|till|through|between)\b|[\u2013\u2014]", question
    ):
        at, last = _MONTHS.index(names[0]), _MONTHS.index(names[1])
        names = [_MONTHS[(at + i) % 12] for i in range((last - at) % 12 + 1)]
    if any(n not in columns for n in names):
        return None
    years = set(re.findall(r"\b20(\d{2})\b", question))
    printed = {y for n in names for y in re.findall(r"(\d{2})\s*$", columns[n])}
    if years and printed and not printed <= years:
        return None
    return [columns[n] for n in names]


def _some_months(plan: Plan, t: TotalRow, asked: Sequence[str]) -> None:
    group = t.row.under or t.row.hit.chunk.section or ""
    parts = [(k, v) for k, v in t.parts if k in asked]
    unit = re.sub(r"\b(?:grand\s+)?total\s+", "", t.name, flags=re.I).lower()
    plan.facts += [Fact(group, f"{k}: {v} {unit}", (t.row,)) for k, v in parts]
    added = " + ".join(str(v) for _, v in parts)
    total = sum((v for _, v in parts), Decimal(0))
    plan.facts.append(Fact(group, f"Together: {added} = {total}", (t.row,), True))


def _listed(names: Sequence[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _by_totals(question: str, rows: Sequence[Row]) -> Plan | None:
    if not _ASKS_TOTAL.search(question) or asked_sums(question):
        return None
    if re.search(r"\b(?:who|why|where|when|how(?! many))\b", question, re.I):
        return None
    months = [m[0].lower() for m in _MONTH_NAME.finditer(question)]
    if len({m[:3] for m in months}) == 1:
        return _one_month(question, rows)
    layout, _ = form_words(words_of, [r.name for r in rows if r.cells])
    wanted = words_of(_without_months(question)) - _CALC_WORDS - layout
    if not wanted:
        return None
    scopes = _scopes(question, rows)
    tables = []
    for scope in scopes:
        fits = []
        for row in rows:
            found = total_row(row) if not scope or row.semester == scope else None
            about = f"{found.name} {row.under} {row.hit.chunk.section or ''}" if found else ""
            if found and wanted <= words_of(about):
                fits.append(found)
        if len(fits) != 1:
            return None
        tables.append((scope, fits[0]))
    return totals_plan(tables, question, sums=bool(_ASKS_SUM.search(question)))


def totals_plan(
    tables: Sequence[tuple[str | None, TotalRow]], question: str, *, sums: bool
) -> Plan | None:
    """The numbers of these tables, their sums and what does not add up. sums: also show each
    sum worked out. None: the question names a month these tables do not have."""
    plan = Plan("totals")
    scopes = [scope for scope, _ in tables]
    months = [m[0].lower() for m in _MONTH_NAME.finditer(question)]
    if months and len(tables) > 1:  # D96: "March and April": only one semester has them
        having = [x for x in tables if _asked_columns(question, months, [x[1]]) is not None]
        tables = having if len(having) == 1 else tables
        scopes = [scope for scope, _ in tables]
    picked = _asked_columns(question, months, [t for _, t in tables]) if months else None
    if months and picked is None:
        return None
    for scope, t in tables:
        if picked is not None and len(picked) < len(t.parts):
            _some_months(plan, t, picked)
            continue
        group = t.row.under or t.row.hit.chunk.section or _title(t.row, scope)
        printed = "" if t.added == t.total else " (as printed)"
        plan.facts.append(Fact(group, f"{t.name}: {t.total}{printed}", (t.row,)))
        shown = ", ".join(f"{k} {v}" for k, v in t.parts)
        plan.facts.append(Fact(group, f"In parts: {shown}", (t.row,)))
        for asked, word, pick in ((_HIGH, "Most", max), (_LOW, "Fewest", min)):
            if asked.search(question):
                best = pick(v for _, v in t.parts)
                names = [k for k, v in t.parts if v == best]
                each = " each" if len(names) > 1 else ""
                text = f"{word}: {_listed(names)} ({best}{each})"
                plan.facts.append(Fact(group, text, (t.row,), True))
        if sums:
            added = " + ".join(str(v) for _, v in t.parts)
            plan.facts.append(Fact(group, f"Sum of the parts: {added} = {t.added}", (t.row,), True))
            if t.added == t.total:
                same = f"The sum and the printed total are the same ({t.total}): no discrepancy"
                plan.facts.append(Fact(group, same, (t.row,), True))
        if t.added != t.total:
            plan.facts.append(
                Fact(
                    group,
                    f"Please check: the parts printed in the document add up to {t.added}, "
                    f"not to the printed total of {t.total} (difference {abs(t.added - t.total)})",
                    (t.row,),
                    True,
                )
            )
    if len(tables) == 2 and picked is None:
        (_, a), (_, b) = tables
        both, high, low = (a.row, b.row), max(a.total, b.total), min(a.total, b.total)
        printed, added = a.total + b.total, a.added + b.added
        # D89: asked for, the sums of both tables stand beside the printed totals
        name = "Printed totals together" if sums else "Together"
        between = (
            "Difference between the semesters" if sums and None not in scopes else "Difference"
        )
        if sums:
            text = f"Sums of the parts together: {a.added} + {b.added} = {added}"
            plan.facts.append(Fact("Worked out by AskDesk", text, both, True))
        plan.facts += [
            Fact("Worked out by AskDesk", f"{name}: {a.total} + {b.total} = {printed}", both, True),
            Fact("Worked out by AskDesk", f"{between}: {high} - {low} = {high - low}", both, True),
        ]  # fmt: skip
        if sums and added != printed:
            gap = max(added, printed), min(added, printed)
            text = (
                f"Difference between the printed totals and the sums: {gap[0]} - {gap[1]} = "
                f"{gap[0] - gap[1]}"
            )
            plan.facts.append(Fact("Worked out by AskDesk", text, both, True))
    return plan


# --- which dates look wrong --------------------------------------------------------------------


def _by_check(question: str, rows: Sequence[Row]) -> Plan | None:
    return check_plan(rows) if rows and asks_for_check(question) else None


def check_plan(rows: Sequence[Row]) -> Plan:
    """Every printed date, weekday and total of a document that can't be right."""
    found, read = audit(rows)
    title = rows[0].hit.document.title
    plan = Plan("check")
    sums = [t for t in map(total_row, rows) if t and t.added != t.total]
    if not read and not sums:
        return plan  # D99: "which error code ...?" in a manual without one date
    if not found and not sums:
        plan.lead = f"AskDesk checked {read} dates in {title} and found none that look wrong."
        plan.facts = [Fact("", "Checked from the first date on", (rows[0],), True)]
        return plan
    plan.lead = (
        f"AskDesk checked {read} dates in {title}. These look wrong. They are shown exactly as "
        "printed; please confirm them with the office."
    )
    plan.facts = [Fact("", f"{r.name or r.text}: {why}", (r,), True) for r, why in found]
    plan.facts += [
        Fact("", f"{t.name} {t.total} ({t.row.under or t.row.hit.chunk.section}): the parts "
             f"add up to {t.added}", (t.row,), True)
        for t in sums
    ]  # fmt: skip
    return plan


# --- another document says something else ------------------------------------------------------


def enough_words(count: int) -> int:
    """How many words of a name another text must share to be about the same thing."""
    return min(count, max(2, round(0.7 * count)))


# "ADC/Reg. Off/Circular/24/2026-27 | Date: 10.12.2026": when it was issued, no date of a thing
_FILE_NUMBER = re.compile(r"/\s*\d+\s*/\s*20\d\d|^\W*(?:ref|dated?)\s*[.:]", re.I)


def own_branch_first(plan: Plan, pieces: Mapping[object, Sequence], mine) -> None:
    """D94: an ECE student asks for the lab exams. The calendar has the week for everyone, the
    circular for ECE has the days: its rows come first. mine(document): written for the asker."""
    have = {r.hit.document.id for f in plan.facts for r in f.rows}
    things = [words_of(f.rows[0].name) - {"start", "end"} for f in plan.facts if f.rows]
    for key, hits in pieces.items():
        if not hits or key in have or not mine(hits[0].document):
            continue
        title = hits[0].document.title or ""
        if not any(t and t <= words_of(title) for t in things):
            continue
        rows = [r for r in _real_tables(rows_of(hits)) if r.cells and r.days]
        if rows and len(rows) <= MAX_OWN_ROWS:
            plan.facts[:0] = [_fact_of(title, r) for r in rows]
            plan.conflicts = [r for r in plan.conflicts if r.hit.document.id != key]


MAX_OWN_ROWS = 15


def _fact_of(title: str, row: Row) -> Fact:
    return Fact(title, row.line(), (row,))


def _said_days(row: Row, name: frozenset[str]) -> set[dt.date]:
    """The dates a text gives for this thing. "Break until 24 January. Republic Day, 26 January,
    remains a holiday." says nothing else about Republic Day than 26 January (D92)."""
    if not row.cells:
        if _FILE_NUMBER.search(row.text):
            return set()
        parts = [p for p in re.split(r"(?<=[.?!])\s+(?=[A-Z])", row.text) if name <= words_of(p)]
        if said := {f.day for p in parts for f in find_dates(p)}:
            return said
    return set(_days(row))


def other_dates(plan: Plan, others: Sequence[Row]) -> list[Row]:
    """Rows and sentences of other documents that date one of the plan's facts differently."""
    out = []
    for fact in plan.facts:
        row = fact.rows[0]
        name, days = words_of(row.name), set(_days(row))
        # what makes it this thing and no other: "winter" break, "release" of a schedule
        own = name - (_GENERIC - _ABOUT) - _PEOPLE - _ONE_KIND - {"regular"}
        if not days or (len(name) < 2 and not own):
            continue
        for other in others:
            theirs = _said_days(other, own or name)
            if not theirs or theirs <= days:
                continue
            if len(days) == 2 and min(days) <= min(theirs) and max(theirs) <= max(days):
                continue  # D94: one day inside the printed period
            if min(abs((a - b).days) for a in theirs for b in days) > MAX_MOVE_DAYS:
                continue  # Good Friday of another year is no other date of this one
            if row.semester and other.semester and row.semester != other.semester:
                continue
            if ((words_of(other.name) & _ABOUT) | only_for(other.name)) - name:
                continue  # D92: grade submission and arrear exams are no other date of the exams
            about = words_of(other.about)
            if own <= about and len(name & about) >= enough_words(len(name)):
                out.append(other)
    return list({(r.hit.document.id, r.text): r for r in reversed(out)}.values())[::-1][:6]


def words_to_search(plan: Plan) -> list[list[list[str]]]:
    """For each fact the words its name is made of, each with the words that mean the same: to
    look in ALL documents for another date of the same thing (services/reading.py)."""
    out = {}
    for fact in plan.facts:
        printed = fact.rows[0].name
        name = words_of(printed)
        if (len(name) >= 2 or name - _GENERIC) and _days(fact.rows[0]):
            out[name] = [_forms(word, printed) for word in sorted(name)]
    return list(out.values())


def _forms(word: str, printed: str) -> list[str]:
    if word in ("midterm", "endterm"):
        return [word, word[:3]]
    if code := re.fullmatch(r"([a-z]+)\d+", word):
        return [code[1]]
    if word in _SAME_WORD:
        return [word, *_SAME_WORD[word].split()]
    # the whole word as printed: words_of keeps only its first letters
    return [w for w in _TOKEN.findall(printed.lower()) if word in words_of(w)] or [word]


_READERS = (
    _by_check,
    _by_overview,
    _by_gap,
    _by_name,
    _by_codes,
    _by_range,
    _by_series,
    _by_fields,
    _by_totals,
)


_YEAR = re.compile(r"\b(20\d{2})(?:\s*[\-\u2010-\u2015/]\s*(?:20)?(\d{2})\b)?")


def of_the_year(question: str, plan: Plan, *, titles: bool = False) -> bool:
    """ "2025 convocation date" is not answered with the one of 2026. titles: the years of the
    titles above a row count too ("Even Semester - AY 2026-27" for a date in 2027)."""
    asked = set()
    for m in _YEAR.finditer(question):
        asked |= {m[1]} | ({f"20{m[2]}"} if m[2] else set())
    printed = [
        set(re.findall(r"\b20\d{2}\b", r.about if titles else r.text))
        for f in plan.facts
        for r in f.rows
    ]
    return not asked or all(not years or years & asked for years in printed)


_DOCUMENT_NAME = re.compile(
    r"\b(?:according to|as per|based on|per|in|from|of)\s+(?:the\s+|this\s+|my\s+)?"
    r"(?P<name>(?:[\w.\-\u2010-\u2015]+\s+){0,6}?"
    r"(?:calendar(?!\s+(?:days?|weeks?|months?)\b)|circular|document|notice|schedule|handbook|pdf|file))\b"
    r"|^(?P<first>[^:?]{3,80}):",
    re.I,
)
_TITLE_WORDS = words_of("official college university uploaded latest current academic calendar")


def _without_title(question: str, title: str) -> str:
    """ "According to the amended academic calendar, when do classes start?": the name of this
    document is not one more thing to look up in its rows. Another name stays in."""
    known = words_of(title) | _TITLE_WORDS
    for m in _DOCUMENT_NAME.finditer(question):
        if words_of(m["name"] or m["first"]) <= known:
            return f"{question[: m.start()]} {question[m.end() :]}".strip(" ,")
    return question


# "... and flag any dates that look wrong": one clause of a question about something else
_CLAUSE = re.compile(
    r"(?<=[.?!;])\s+"
    r"|\s+and\s+(?=(?:also\s+)?"
    r"(?:flag|check|point|tell|show|mark|say|identify|highlight|warn|report)\b)"
    r"|,\s+(?=(?:flag|check|mark|warn)\w*\b)",
    re.I,
)
_CHECK_WORDS = words_of(
    "identify find check spot detect point flag mark inconsistent inconsistency invalid incorrect "
    "wrong mistake mistakes error errors misprint typo impossible mismatch printing printed "
    "suspicious anomaly anomalies contradict document pdf file appear look seem"
)

CHECK_WORDS = _CHECK_WORDS


def _checked_facts(question: str, pieces: Mapping[object, Sequence], months) -> Plan | None:
    """D88: "Give me the six deadlines and flag any wrong date": the six deadlines, each with
    its own warning, not a report about all other dates of the document."""
    clauses = [c for c in _CLAUSE.split(question) if c.strip()]
    rest = " ".join(c for c in clauses if not mentions_check(c))
    named = " ".join(
        w for w in question.split() if not (own := words_of(w)) or not own <= _CHECK_WORDS
    )
    for text in dict.fromkeys((rest, named, f"all {named}")):
        if not words_of(text) - _CHECK_WORDS or asks_for_check(text):
            continue
        plan = make_plan(text, pieces, months)
        if plan is None or plan.kind in ("check", "totals", "gap"):
            continue
        if not plan.facts or not (plan.complete or plan.disputed):
            continue
        if not any(f.warning for f in plan.facts):
            some = "this date" if len(plan.facts) == 1 else f"these {len(plan.facts)} entries"
            plan.note = (
                f"AskDesk checked {some} against the calendar and the rows around them: "
                "nothing looks wrong."
            )
        return plan
    return None


def _about_records(question: str, rows: Sequence[Row]) -> bool:
    """Does the question name records of this document ("the CLA deadlines"), or only ask what
    is wrong in it?"""
    names = [r.name for r in rows if r.cells]
    layout, _ = form_words(words_of, names)
    title = rows[0].hit.document.title or ""
    left = words_of(_without_title(question, title))
    # D89: "scan the academic calendar for wrong dates" names the document, not a record
    left = left - words_of(title) - _TITLE_WORDS - _CHECK_WORDS - layout - EDGES - _ANYTHING
    return bool(left & frozenset().union(*map(words_of, names)))


def _table_rows(plan: Plan, pieces: Mapping[object, Sequence]) -> list[Row]:
    ids = {r.hit.document.id for r in plan.rows()}
    return [r for hits in pieces.values() for r in rows_of(hits) if r.hit.document.id in ids]


def _warn(plan: Plan, rows: Sequence[Row]) -> None:
    """A warning beside each fact whose printed date can't be right, and beside no other."""
    wrong = {(r.hit.document.id, r.text): why for r, why in audit(rows)[0]}
    plan.facts = [
        replace(f, warning=f.warning or wrong.get((r.hit.document.id, r.text), ""))
        for f in plan.facts
        for r in f.rows[:1]
    ]


warn = _warn


def _sort_by_date(plan: Plan, rows: Sequence[Row]) -> None:
    """In order of date. A row with a date that looks wrong keeps its place in the table: the
    printed year would move it to another semester."""
    before: dict[tuple, dt.date] = {}
    last: dict[tuple, dt.date] = {}
    suspicious = {f.rows[0].text for f in plan.facts if f.warning}
    for row in rows:
        if row.cells and (days := _days(row)):
            if row.text in suspicious and row.table in last:
                before[(row.table, row.text)] = last[row.table]
            else:
                last[row.table] = days[0]
    plan.facts.sort(key=lambda f: before.get((f.rows[0].table, f.rows[0].text), f.rows[0].day))


def proved(plan: Plan, contents: Mapping[object, str]) -> bool:
    """The check of an answer made by code (contents: chunk id -> the text of its source):
    every row stands in its own source, and a line that is not calculated has no number that
    its own row does not print."""
    for fact in plan.facts:
        if any(r.text not in contents.get(r.hit.chunk.id, "") for r in fact.rows):
            return False
        # as numbers: a table prints "04" where the answer says 4
        printed = {int(n) for r in fact.rows for n in re.findall(r"\d+", r.about)}
        if not fact.calculated and not set(map(int, re.findall(r"\d+", fact.text))) <= printed:
            return False
    return True


def make_plan(
    question: str,
    pieces: Mapping[object, Sequence],
    months: Sequence[tuple[dt.date, dt.date]] = (),
) -> Plan | None:
    """pieces: the text pieces of the documents that count (current editions of the academic
    year asked for), best document first. The first document that has every fact is the plan's;
    None: not a question of these kinds."""
    plan = _make_plan(question, pieces, months)
    if plan is not None and plan.kind not in ("check", "totals"):
        finish_plan(plan, question, pieces)
        no_time(plan, question)
        if plan.kind == "fields" and not plan.note:
            plan.note = other_semester_note(question, plan, pieces)
    return plan


def finish_plan(plan: Plan, question: str, pieces: Mapping[object, Sequence]) -> None:
    """Marks printed dates that can't be right, and puts the facts in order when asked to."""
    rows = _table_rows(plan, pieces)
    _warn(plan, rows)
    if wants_order(question) and plan.kind not in ("range", "list", "overview"):
        worked_out = [f for f in plan.facts if f.calculated]
        plan.facts = [f for f in plan.facts if not f.calculated] or plan.facts
        _sort_by_date(plan, rows)
        plan.facts += [f for f in worked_out if f not in plan.facts]


def _make_plan(
    question: str, pieces: Mapping[object, Sequence], months: Sequence[tuple[dt.date, dt.date]]
) -> Plan | None:
    check = asks_for_check(question)
    if check and (specific := _checked_facts(question, pieces, months)):
        return specific
    documents = [_real_tables(rows_of(hits)) for hits in pieces.values() if hits]
    best: Plan | None = None
    titles = " ".join(rows[0].hit.document.title or "" for rows in documents if rows)
    everything = [r for rows in documents for r in rows]
    by_days = _by_days(_without_title(question, titles), everything, months)
    if by_days and by_days.complete:
        return by_days
    for at, rows in enumerate(documents):
        if not rows:
            continue
        asked = _without_title(question, rows[0].hit.document.title or "")
        fitting = rows_for_asker(asked, rows, words_of)  # D95: for whom each row holds
        if any(r.cells and condition_of(r.name) for r in rows):
            asked, rows = without_group(asked), fitting
        for read in _READERS:
            if read is _by_check and check and _about_records(question, rows):
                continue  # D88: never a report about the whole document instead of an answer
            plan = read(asked, rows, months) if read is _by_series else read(asked, rows)
            if plan is None or (plan.kind != "check" and not of_the_year(question, plan)):
                continue
            if plan.kind != "check":
                rest = [r for i, d in enumerate(documents) if i != at for r in d]
                plan.conflicts = other_dates(plan, rest)
            if plan.complete:
                return plan
            if plan.facts and (best is None or len(plan.missing) < len(best.missing)):
                best = plan
    return best or by_days


def closest_facts(question: str, pieces: Mapping[object, Sequence], limit: int = 6) -> list[Row]:
    """What the documents do say near a question they do not answer: the dated rows that share
    the most words with it. "No subject-wise timetable, but: Release of the exam schedule ..."."""
    asked = words_of(question)
    dated = [
        r
        for hits in pieces.values()
        for r in rows_of(hits)
        if r.cells and _days(r) and semester_fits(question, r)
    ]
    if not dated:
        return []
    best = max(dated, key=lambda r: len(asked & words_of(r.name)))
    shared = asked & words_of(best.name)
    if len(shared) < 2:  # one common word ("fee", "student") says nothing
        return []
    near = words_of(best.name)
    rated = []
    for at, row in enumerate(dated):
        name = words_of(row.name)
        if name & shared:
            rated.append((-len(name & asked), -len(name & near), at, row))
    return [found[-1] for found in sorted(rated, key=lambda x: x[:3])[:limit]]


def semester_fits(question: str, row: Row) -> bool:
    asked = semester_of(question)
    return not asked or not row.semester or row.semester == asked
