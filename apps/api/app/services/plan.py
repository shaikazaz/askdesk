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

from app.services.calculations import asked_sums
from app.services.date_audit import asks_for_check, audit
from app.services.datecheck import find_dates
from app.services.rows import SERIAL, Row, plain, rows_of, semester_of

MAX_FACTS = 40
MAX_MOVE_DAYS = 200  # a revised date is at most so far from the first one

# --- words -------------------------------------------------------------------------------------

_SAME_WORD = {
    "start": "starts starting started commence commences commencement commencing begin begins "
    "beginning opening opens",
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
}
_CANON = {word: name for name, words in _SAME_WORD.items() for word in words.split()}
_EMPTY_WORDS = """
    a an the of in on at by for from to and or with during between their its it is are was were
    be been do does did i im me my we you your please can could would will shall may tell give
    show list name find identify what which when all any every each both two one complete full
    exact exactly year ay semester semesters sem odd even calendar according include including
    there per as this that these those date dates day days take takes taking place happen happens
    happening held hold conducted scheduled compare comparison between chronological order arrange
    them also then have has had get got need want know important details detail information info
    respective respectively document documents mentioned given following window windows period
    """
_EMPTY = frozenset(_EMPTY_WORDS.split())
_PEOPLE = frozenset(("student",))  # "winter break for students": said or not, the same row
# what is done ABOUT a thing: "exams" are not "exam registration" or "release of the schedule"
_ABOUT = frozenset(
    ("publish", "submit", "register", "timetable", "apply", "issue", "mark", "grade", "feedbac")
)
_GENERIC = frozenset((*_SAME_WORD, "mark", "course", "academi", "meeting", "event"))
_COMPOUND = (
    (re.compile(r"\bmid[\s\-\u2010-\u2015]*(?:term|sem(?:ester)?)s?\b", re.I), "midterm"),
    (re.compile(r"\bend[\s\-\u2010-\u2015]*(?:term|sem(?:ester)?)s?\b", re.I), "endterm"),
    (re.compile(r"\b(re|pre)[\-\u2010-\u2015](?=[a-z])", re.I), r"\1"),
    (re.compile(r"\bacademic\s+years?\b", re.I), " "),
)
_CODE = re.compile(r"\b([A-Z]{2,6})[\s\-\u2010-\u2015]?(\d{1,3})\b(?![\-\u2010-\u2015/]\d)")
_NO_CODE = frozenset(("AY", "NO", "RS", "INR", "USD", "PM", "AM"))
_TOKEN = re.compile(r"[a-z]+\d*|\d+[a-z]+")


def codes_in(text: str) -> list[str]:
    """["cla1", "cla2"] for "CLA-1 and CLA 2": the names a document gives to its items."""
    found = [f"{m[1].lower()}{int(m[2])}" for m in _CODE.finditer(text) if m[1] not in _NO_CODE]
    return list(dict.fromkeys(found))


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
_ONE_KIND = words_of("arrear backlog supplementary late special provisional tentative")


# --- the plan ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    group: str  # the heading it stands under: "Odd Semester - AY 2026-27"
    text: str  # "Last Day of Teaching: 30.11.2026, Monday"
    rows: tuple[Row, ...]  # what proves it
    calculated: bool = False  # worked out by code from these rows, not printed


@dataclass
class Plan:
    kind: str  # codes | fields | series | gap | days | overview | range | totals | check
    facts: list[Fact] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    lead: str = ""
    conflicts: list[Row] = field(default_factory=list)  # another document dates it differently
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

    def rows(self) -> list[Row]:
        found = [r for f in self.facts for r in f.rows] + self.conflicts
        return list({(r.hit.chunk.id, r.text): r for r in found}.values())

    def answer(self, number: Mapping[object, int]) -> str:
        """number: chunk id -> source number. Every line has its sources."""
        text = self._facts_text(number)
        if not self.disputed:
            return text
        first = self.facts[0].rows[0].hit.document
        lines = [
            f"- {_named(r.hit.document)}: {r.line() if r.cells else _LIST_MARK.sub('', r.text)} "
            f"[S{number[r.hit.chunk.id]}]"
            for r in self.conflicts
        ]
        head = f"From {_named(first)}:"
        other = "Another document has another date. Please check which one applies to you:"
        return "\n\n".join([head, text, other, "\n".join(lines)])

    def _facts_text(self, number: Mapping[object, int]) -> str:
        if len(self.facts) == 1 and not self.lead:
            (fact,) = self.facts
            where = f" ({fact.group})" if fact.group else ""
            cited = dict.fromkeys(number[r.hit.chunk.id] for r in fact.rows)
            return f"{fact.text}{where} " + "".join(f"[S{n}]" for n in cited)
        lines = [self.lead] if self.lead else []
        group = None
        for fact in self.facts:
            if fact.group != group and (fact.group or group):
                lines += ["", f"**{fact.group or 'Other tables'}**", ""]
            group = fact.group
            cited = dict.fromkeys(number[r.hit.chunk.id] for r in fact.rows)
            lines.append(f"- {fact.text} " + "".join(f"[S{n}]" for n in cited))
        return "\n".join(lines).strip()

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
            "conflicts": [f"{r.hit.document.title}: {r.text}" for r in self.conflicts],
        }


# "th 5. Results ...": the number of the paragraph, and a raised "th" that slid before it
_LIST_MARK = re.compile(r"^(?:(?:st|nd|rd|th)\s+)?\d{1,2}\.\s+")


def _named(document) -> str:
    """The title with its date, once: many titles start or end with the date themselves."""
    title, day = document.title or "a document", document.doc_date
    return title if day is None or find_dates(title) else f"{title} ({day:%d.%m.%Y})"


# --- looking a phrase up in the rows -----------------------------------------------------------

_BOTH = re.compile(r"\b(?:both|two|each|all)\s+(?:the\s+)?sem\w*", re.I)
_RANGE_WORD = re.compile(r"\b(?:window|period|from\b.*\bto)\b", re.I)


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
        name = words_of(row.name) - _PEOPLE
        more = name - wanted
        one_kind = more & _ONE_KIND and "regular" not in name
        if wanted <= name and not one_kind:
            fits.append((len(more) + 2 * len(more & _ABOUT), row))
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


def _title(row: Row, scope: str | None) -> str:
    if row.under and len(row.under) <= 70 and not re.search(r"^[a-z]|\.\s|\.$", row.under):
        return row.under  # a title, not half a sentence that stood above the table
    return f"{scope.capitalize()} semester" if scope else ""


def _fact(row: Row, scope: str | None) -> Fact:
    return Fact(_title(row, scope), row.line(), (row,))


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
    rest = words_of(asking) - set(codes)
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
    r"\b(?:how many (?:calendar )?days(?: long)?|how long|(?:total )?number of (?:calendar )?days|"
    r"(?:the )?(?:total )?duration(?: of)?)\b",
    re.I,
)
_OTHER_DAYS = re.compile(r"\b(?:exam|examination|working|teaching|class|test)\s+days?\b", re.I)


def _by_fields(question: str, rows: Sequence[Row]) -> Plan | None:
    length = bool(_ASKS_LENGTH.search(question)) and not _OTHER_DAYS.search(question)
    if length:
        question = _ASKS_LENGTH.sub(" ", question)
        question = re.sub(r"\b(?:last|run|go on|continue|open)\b", " ", question, flags=re.I)
    if not (length or _ASKS_DATE.search(question)) or _ASKS_OTHER.search(question):
        return None
    phrases = [p.strip() for p in _SPLIT.split(question) if p and words_of(p)]
    if not 1 <= len(phrases) <= 8:
        return None
    plan = Plan("fields")
    named = _named_scopes(question)
    # no semester in the question: every one that has the fact, and rows outside semesters
    scopes = named or [s for s in ("odd", "even", "") if any((r.semester or "") == s for r in rows)]
    found_once = set()
    for scope in scopes:
        for phrase in phrases:
            row = find_row(phrase, rows, scope)
            if row is not None:
                found_once.add(phrase)
                plan.facts.append(_with_length(_fact(row, scope)) if length else _fact(row, scope))
            elif named:
                plan.missing.append(f"{phrase} ({scope} semester)")
    if not named:
        plan.missing = [p for p in phrases if p not in found_once]
    if length and any(len(_days(f.rows[0])) != 2 for f in plan.facts):
        return None  # one date has no length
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


def _by_gap(question: str, rows: Sequence[Row]) -> Plan | None:
    """ "How many days are there between the last day of teaching and the exams?" """
    found = _BETWEEN.search(question)
    if not found or not _ASKS_LENGTH.search(question) or _OTHER_DAYS.search(question):
        return None
    before = _ASKS_LENGTH.sub(" ", question[: found.start()])
    if words_of(before) - {"gap"} or words_of(question[found.end() :]):
        return None
    plan = Plan("gap")
    named = _named_scopes(question)
    for scope in named or _scopes(question, rows):
        first, last = find_row(found["a"], rows, scope), find_row(found["b"], rows, scope)
        if first is None or last is None:
            plan.missing.append(f"{found['a']} to {found['b']}")
            continue
        start, end = _edge(found["a"], first, -1), _edge(found["b"], last, 0)
        if first.name == last.name or start >= end:
            return None
        n = (end - start).days
        text = (
            f"{n} days from {start:%d.%m.%Y} ({first.name}) to {end:%d.%m.%Y} ({last.name}); "
            f"{n + 1} when both dates are counted, {n - 1} in between"
        )
        plan.facts.append(Fact(_title(first, scope), text, (first, last), True))
    return plan


# --- everything on a day or in a month ---------------------------------------------------------

_ANYTHING = words_of(
    "events event activities activity programmes programme programs program functions function "
    "celebrations occasions anything something everything planned organised organized "
    "university college campus going"
)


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
        when = ", ".join(
            f"{a:%B %Y}" if (a.year, a.month) == (b.year, b.month) else f"{a:%B %Y} to {b:%B %Y}"
            for a, b in asked
        )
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
        if any(days[0] <= last and first <= max(days) for first, last in asked):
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
    "month quarter overall calculate many how"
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


def _listed(names: Sequence[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _by_totals(question: str, rows: Sequence[Row]) -> Plan | None:
    if not _ASKS_TOTAL.search(question) or asked_sums(question):
        return None
    if re.search(r"\b(?:who|why|where|when|how(?! many))\b", question, re.I):
        return None
    if _MONTH_NAME.search(question):
        return _one_month(question, rows)
    wanted = words_of(question) - _CALC_WORDS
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
    plan = Plan("totals")
    for scope, t in tables:
        group = t.row.under or t.row.hit.chunk.section or _title(t.row, scope)
        plan.facts.append(Fact(group, f"{t.name}: {t.total}", (t.row,)))
        shown = ", ".join(f"{k} {v}" for k, v in t.parts)
        plan.facts.append(Fact(group, f"In parts: {shown}", (t.row,)))
        for asked, word, pick in ((_HIGH, "Most", max), (_LOW, "Fewest", min)):
            if asked.search(question):
                best = pick(v for _, v in t.parts)
                names = [k for k, v in t.parts if v == best]
                each = " each" if len(names) > 1 else ""
                text = f"{word}: {_listed(names)} ({best}{each})"
                plan.facts.append(Fact(group, text, (t.row,), True))
        if t.added != t.total:
            plan.facts.append(
                Fact(
                    group,
                    f"Please check: the parts printed in the document add up to {t.added}, "
                    f"not to the printed total of {t.total}",
                    (t.row,),
                    True,
                )
            )
    if len(tables) == 2:
        (_, a), (_, b) = tables
        both, high, low = (a.row, b.row), max(a.total, b.total), min(a.total, b.total)
        plan.facts += [
            Fact("Worked out by AskDesk", f"Together: {a.total} + {b.total} = {a.total + b.total}",
                 both, True),
            Fact("Worked out by AskDesk", f"Difference: {high} - {low} = {high - low}", both, True),
        ]  # fmt: skip
    return plan


# --- which dates look wrong --------------------------------------------------------------------


def _by_check(question: str, rows: Sequence[Row]) -> Plan | None:
    if not rows or not asks_for_check(question):
        return None
    found, read = audit(rows)
    title = rows[0].hit.document.title
    plan = Plan("check")
    sums = [t for t in map(total_row, rows) if t and t.added != t.total]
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
            theirs = set(_days(other))
            if not theirs or theirs <= days:
                continue
            if min(abs((a - b).days) for a in theirs for b in days) > MAX_MOVE_DAYS:
                continue  # Good Friday of another year is no other date of this one
            if row.semester and other.semester and row.semester != other.semester:
                continue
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
    _by_codes,
    _by_range,
    _by_series,
    _by_fields,
    _by_totals,
)


_YEAR = re.compile(r"\b(20\d{2})(?:\s*[\-\u2010-\u2015/]\s*(?:20)?(\d{2})\b)?")


def _of_the_year(question: str, plan: Plan) -> bool:
    """ "2025 convocation date" is not answered with the one of 2026."""
    asked = set()
    for m in _YEAR.finditer(question):
        asked |= {m[1]} | ({f"20{m[2]}"} if m[2] else set())
    printed = [set(re.findall(r"\b20\d{2}\b", r.text)) for f in plan.facts for r in f.rows]
    return not asked or all(not years or years & asked for years in printed)


_DOCUMENT_NAME = re.compile(
    r"\b(?:according to|as per|based on|per|in|from|of)\s+(?:the\s+|this\s+|my\s+)?"
    r"(?P<name>(?:[\w.\-\u2010-\u2015]+\s+){0,6}?"
    r"(?:calendar|circular|document|notice|schedule|handbook|pdf|file))\b"
    r"|^(?P<first>[^:?]{3,80}):",
    re.I,
)
_TITLE_WORDS = words_of("official college university uploaded latest current calendar")


def _without_title(question: str, title: str) -> str:
    """ "According to the amended academic calendar, when do classes start?": the name of this
    document is not one more thing to look up in its rows. Another name stays in."""
    known = words_of(title) | _TITLE_WORDS
    for m in _DOCUMENT_NAME.finditer(question):
        if words_of(m["name"] or m["first"]) <= known:
            return f"{question[: m.start()]} {question[m.end() :]}".strip(" ,")
    return question


def make_plan(
    question: str,
    pieces: Mapping[object, Sequence],
    months: Sequence[tuple[dt.date, dt.date]] = (),
) -> Plan | None:
    """pieces: the text pieces of the documents that count (current editions of the academic
    year asked for), best document first. The first document that has every fact is the plan's;
    None: not a question of these kinds."""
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
        for read in _READERS:
            plan = read(asked, rows, months) if read is _by_series else read(asked, rows)
            if plan is None or (plan.kind != "check" and not _of_the_year(question, plan)):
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
