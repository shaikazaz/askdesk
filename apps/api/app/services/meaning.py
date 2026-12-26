"""What does the question mean, and which rows answer it? (DECISIONS D91)

services/plan.py finds the rows of a question by its words. On 24 Dec 2026 six questions that
worked got other words ("first two months of 2027", "does not match the actual calendar") and
found no plan. Everything then went to a small AI that had to find, join, compare and
calculate alone, and it failed with the right rows in front of it.

Here the work is split by who does it well:
1. an AI says what is asked: the kind of question and short names of the things (one call);
2. the embedding model finds the rows that mean these things;
3. code checks the rows, calculates, and prints the values exactly as they stand.

The AI never writes a date or a number of the answer. A thing with no row that is close
enough is reported as missing, never guessed. No document, college or date is known here."""

import datetime as dt
import re
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.core.logging import get_logger
from app.providers.base import Embedder
from app.providers.chain import DataScope, LLMChain
from app.services.ai_rag.calls import AIFailed, Budget, ask_json
from app.services.claims import initials_have, named_in, names_of_one, says_word
from app.services.conditions import rows_for_asker, with_exceptions
from app.services.datecheck import WEEKDAY_FULL, find_dates, printed_weekdays
from app.services.focus import academic_years_in
from app.services.periods import Period, inside, outside_note
from app.services.plan import (
    COMMON_WORDS,
    MAX_FACTS,
    MONTH_NAME,
    Fact,
    Plan,
    about_it,
    asks_length,
    between_two,
    check_plan,
    dated_elsewhere,
    fact_of,
    find_scopes,
    gap_fact,
    in_semester,
    no_time,
    of_the_year,
    only_for,
    other_kind,
    other_semester_note,
    semester_periods,
    title_of,
    total_row,
    totals_plan,
    with_length,
    words_of,
)
from app.services.prompts import load_prompt
from app.services.request import asked_name, parts_of
from app.services.retrieve import embed_many
from app.services.rows import SERIAL, Row, plain, rows_of
from app.services.window import dates_left, window_in

log = get_logger("app.services.meaning")

PROMPT = "understand-v1"
MAX_TOKENS = 400
MAX_SECONDS = 60
MAX_THINGS = 10

# Measured on 24 Dec 2026 with bge-m3 on 28 questions (docs/AUDIT-2026-12-24.md). Right rows:
# 0.60 to 1.00. Wrong ones: up to 0.62 with a shared word, up to 0.73 without one.
CLOSE_WITH_WORDS = 0.60  # and at least half of the thing's words stand in the row's name
CLOSE_COMMON = 0.70  # the only shared word is a common one: "days in class", "start of classes"
CLOSE_ALONE = 0.76  # no shared words: "Diwali" and "Deepavali"
SAME = 0.04  # rows of one series ("CLA-1", "CLA-2") lie so near each other
OFFICE_CLOSE, OFFICE_MARGIN = 0.62, 0.04
TABLE_CLOSE = 0.48
LONG_TABLE = 60  # only rows that share a word are compared
CACHE_SIZE = 4000


def _text(value: object) -> object:
    return "" if value is None else str(value) if isinstance(value, int | float) else value


def _texts(value: object) -> object:
    return [] if value is None else [value] if isinstance(value, str) else value


Text = Annotated[str, BeforeValidator(_text)]
Texts = Annotated[list[Text], BeforeValidator(_texts)]


class Asked(BaseModel):
    """The AI's reading of a question. Only names to look up: never a value of the answer."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    kind: Literal["facts", "timeline", "list", "totals", "wrong_dates", "other"]
    things: Texts = []
    focus: Texts = []
    office: Text = ""
    start: Text = Field("", alias="from")
    end: Text = Field("", alias="to")
    extremes: bool = False

    def months(self) -> list[tuple[dt.date, dt.date]]:
        """[(first day, last day)] of the period; [] without one that makes sense."""
        found = [
            re.fullmatch(r"(\d{4})-(\d{1,2})(?:-\d+)?", x.strip()) for x in (self.start, self.end)
        ]
        if not all(found):
            return []
        (y1, m1), (y2, m2) = ((int(m[1]), int(m[2])) for m in found if m)
        if not (1 <= m1 <= 12 and 1 <= m2 <= 12 and 0 <= (y2 - y1) * 12 + m2 - m1 < 24):
            return []
        after = dt.date(y2 + m2 // 12, m2 % 12 + 1, 1)
        return [(dt.date(y1, m1, 1), after - dt.timedelta(days=1))]


@dataclass
class Meaning:
    """What was understood and found. plan None: no table has it, the usual way answers."""

    asked: Asked
    plan: Plan | None = None
    absent: list[str] = field(default_factory=list)  # names no document of the search has

    def trace(self) -> dict:
        return {
            "asked": self.asked.model_dump(by_alias=True),
            "plan": self.plan.trace() if self.plan else None,
            "absent": self.absent,
        }


async def understand(
    question: str, *, chain: LLMChain, scope: DataScope, allow, seconds: float = MAX_SECONDS
) -> Asked | None:
    """One AI call (a second one if the reply is no valid JSON). None: no AI, or no answer."""
    messages = load_prompt(PROMPT).messages(question=question)
    try:
        return await ask_json(
            "understand",
            messages,
            Asked,
            chain=chain,
            scope=scope,
            budget=Budget(max_calls=2, max_seconds=seconds),
            allow=allow,
            max_tokens=MAX_TOKENS,
            reasoning_effort="low",
        )
    except AIFailed as exc:
        log.info("question_not_understood", reason=exc.reason)
        return None


# --- closeness of meaning ----------------------------------------------------------------------

_vectors: OrderedDict[tuple[str, str], tuple[float, ...]] = OrderedDict()


async def _embedded(embedder: Embedder, texts: Sequence[str]) -> dict[str, Sequence[float]]:
    """Row names repeat in every question about a document, so their vectors are kept in
    memory (never on disk). {}: the embedding model is not there."""
    who = f"{type(embedder).__name__}:{getattr(embedder, 'model', '')}"
    wanted = list(dict.fromkeys(t for t in texts if t.strip()))
    new = [t for t in wanted if (who, t) not in _vectors]
    for at in range(0, len(new), 32):
        part = new[at : at + 32]
        for text, vector in zip(part, await embed_many(embedder, part), strict=True):
            if vector is None:
                return {}
            _vectors[(who, text)] = tuple(vector)
    out = {}
    for t in wanted:
        _vectors.move_to_end((who, t))
        out[t] = _vectors[(who, t)]
    while len(_vectors) > CACHE_SIZE:
        _vectors.popitem(last=False)
    return out


def _near(a: Sequence[float], b: Sequence[float]) -> float:
    size = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return sum(x * y for x, y in zip(a, b, strict=True)) / size if size else 0.0


# --- one thing, one row ------------------------------------------------------------------------


def _series(name: str) -> str:
    """ "Last Date to Enter CLA-2 Marks" -> the same text for CLA-1 and CLA-3."""
    return re.sub(r"\d+(?:st|nd|rd|th)?", "#", plain(name))


def _names_missing(names: frozenset[str], row: Row) -> list[str]:
    """The names of the question ("Database Management Systems") this row does not have."""
    about = f"{row.about} {row.text}"
    words = words_of(about)
    return [n for n in names if not (_code(n, words) or says_word(n, about, words))]


def _code(word: str, words: frozenset[str]) -> bool:
    """ "CLA" is in "CLA-2"."""
    return any(w.startswith(word) and w[len(word) :].isdigit() for w in words)


def _shared(thing: str, name: str) -> float:
    words, have = words_of(thing), words_of(name)
    return sum(w in have or _code(w, have) for w in words) / len(words) if words else 0.0


_KINDS = words_of("fee form number office committee policy list programme")
_NTH = re.compile(r"\b(\d+)(?:st|nd|rd|th)\b", re.I)


def other_number(thing: str, name: str) -> bool:
    """D99: the "7th semester" is not the 1st, the 3rd or the 5th one."""
    asked, printed = set(_NTH.findall(thing)), set(_NTH.findall(name))
    return bool(asked and printed and not asked & printed)


# "which timetable ... on DATE", "did the workshop take place on DATE": not "is it on DATE?"
_WITH_DAY = re.compile(r"^\W*(?:what|which|who|whose|why|how|did)\b", re.I)


def _other_time(question: str, plan: Plan, texts: Sequence[str]) -> bool:
    """D99: "Which timetable is followed on 2 December 2026?" was answered with a row of
    December 2025, "the break in January 2027" with the one of the next winter. All found
    dates lie far from the time the question names. A check of a date wants to see just that."""
    if _CHECKING.search(question):
        return False
    asked = [f.day for f in find_dates(question)]
    asked += [d for m in _MONTH_YEAR.finditer(question) for d in _month(m)]
    days = [d for f in plan.facts for r in f.rows for d in r.days]
    if not asked or not days:
        return False
    if all(abs((a - d).days) > FAR_DAYS for a in asked for d in days):
        return True
    # "Which timetable is followed on 2 December?": the day is what sets the answer apart, and
    # a sentence elsewhere names it with the thing asked for
    named = {f.day for f in find_dates(question)}
    if not named or not _WITH_DAY.search(question) or named & set(days):
        return False
    if any(min(r.days) < d < max(r.days) for d in named for f in plan.facts for r in f.rows):
        return False
    words = words_of(MONTH_NAME.sub(" ", question))
    return any(
        len(words & words_of(piece)) >= 1 and named & {f.day for f in find_dates(piece)}
        for piece in texts
    )


FAR_DAYS = 200
_MONTH_YEAR = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)\b", re.I
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _month(m: re.Match) -> list[dt.date]:
    return [dt.date(int(m[2]), _MONTHS.index(m[1].lower()) + 1, day) for day in (1, 28)]


def _whom_left(question: str, plan: Plan, text: str) -> bool:
    """D99: "MBA students: when are the exams?" and the rows found say nothing of MBA, while
    another piece of the documents does: they are not the rows asked for."""
    rows = " ".join(f"{r.about} {r.text} {f.group}" for f in plan.facts for r in f.rows)
    titles = " ".join({r.hit.document.title or "" for f in plan.facts for r in f.rows})
    known = f"{rows} {titles}"
    groups = {g for g in _GROUP.findall(question) if not re.fullmatch(r"AY|ERP|CGPA|I|AM|PM", g)}
    return any(
        not re.search(rf"\b{g}\b", known)
        and re.search(rf"\b{g}\b", text)
        and not (len(g) <= 6 and initials_have(g.lower(), known))
        for g in groups
    )


_GROUP = re.compile(r"\b[A-Z]{2,6}\b")


def _rows_for(
    thing: str, rows: Sequence[Row], vectors: Mapping[str, Sequence[float]], names: frozenset[str]
) -> list[Row]:
    """The row that means this thing; all rows of a series when the thing names none of them
    ("the CLA marks"). []: nothing is close enough."""
    rated = []
    asked = words_of(thing)
    for row in rows:
        if other_kind(thing, row.name) or only_for(row.name) - words_of(thing):
            continue
        if about_it(thing, row.name) or other_number(thing, row.name):
            continue
        if _names_missing(names, row):
            continue
        near, shared = _near(vectors[thing], vectors[row.name]), _shared(thing, row.name)
        # D99: "re-evaluation fee" and "readmission fee" share only the word "fee"
        plain_only = asked & words_of(row.name) <= COMMON_WORDS | _KINDS
        limit = CLOSE_COMMON if asked <= COMMON_WORDS or plain_only else CLOSE_WITH_WORDS
        if near >= CLOSE_ALONE or (near >= limit and shared >= 0.5):
            rated.append((near + 0.15 * shared, row))
    if not rated:
        return []
    best, first = max(rated, key=lambda x: x[0])
    numbers = set(re.findall(r"\d+", thing))
    if numbers & set(re.findall(r"\d+", first.name)):
        return [first]
    same = [
        r for score, r in rated if _series(r.name) == _series(first.name) and best - score <= SAME
    ]
    return same or [first]


# --- does the question ask for a date at all? (D92) ---------------------------------------------

_REASON = re.compile(
    r"\b(?:why|kyun|kyon|kyu|kaise|how\s+(?:do|does|can|could|should|to|will))\b", re.I
)
_ALLOWED = re.compile(
    r"\b(?:(?:can|could|may|should)\s+(?:i|we|he|she|they|a\s+student|students|someone)|"
    r"allowed|permitted|eligib\w+|sakt[aei]|"
    r"kitn[aei](?!\s+(?:din|dino|tareekh|tarikh|date|baje)\b))\b",
    re.I,
)
_WHEN = re.compile(r"\b(?:when|kab|(?:what|which)\s+(?:day|date)s?)\b", re.I)
_DATE_WORD = re.compile(
    r"\b(?:when|kab|dates?|days?|deadlines?|windows?|periods?|tareekh|tarikh)\b", re.I
)
# "printed weekday differs from the real one", "is it right?": the words of a check of dates
_CHECKING = re.compile(
    r"\b(?:wrong\w*|incorrect\w*|correct\w*|right|real|actual\w*|true|valid|invalid|mistak\w*|"
    r"errors?(?!\s+(?:codes?|messages?|numbers?))|typos?|misprint\w*|(?:mis)?match\w*|differ\w*|disagree\w*|agree\w*|fits?|"
    r"inconsisten\w*|contradict\w*|impossible|suspicious|anomal\w*|check\w*|verif\w*|"
    r"galat|sahi)\b",
    re.I,
)
_NEXT = re.compile(r"\b(?:next|upcoming|coming|agl[aei])\b", re.I)
_ORDINAL = re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I)


def asks_no_date(question: str) -> bool:
    """A reason, a way to do something, a permission or an amount, and no date beside it. The
    small AI calls these "facts" too: "attendance 72% hai, exam de sakta?" got the dates of the
    exam registration."""
    if _REASON.search(question):
        return not _WHEN.search(question)
    return bool(_ALLOWED.search(question)) and not _DATE_WORD.search(question)


def _names_something(thing: str) -> bool:
    """ "25th" and "3 November" are days, not things: "25th" once found the "25th UDL"."""
    return bool(words_of(_ORDINAL.sub(" ", MONTH_NAME.sub(" ", thing))))


def _coming(
    found: Mapping[tuple, Sequence[Row]], today: dt.date
) -> dict[tuple[str | None, str], list[Row]]:
    """ "next semester": for each thing the semester whose date comes first from today on."""
    out = {}
    for thing in dict.fromkeys(t for _, t in found):
        ahead = [
            (min(r.days), key, rows)
            for key, rows in found.items()
            if key[1] == thing
            for r in rows
            if max(r.days) >= today
        ]
        if ahead:
            _, key, rows = min(ahead, key=lambda x: x[0])
            out[key] = [r for r in rows if max(r.days) >= today]
        else:
            out[(None, thing)] = []  # all of them are over: missing, never an old date
    return out


async def _facts(
    asked: Asked,
    question: str,
    rows: Sequence[Row],
    embedder: Embedder,
    today: dt.date | None = None,
) -> Plan | None:
    things = [t for t in dict.fromkeys(x.strip() for x in asked.things) if words_of(t)]
    claimed = find_dates(question)
    if claimed and (
        not things or all(find_dates(t) or not re.search(r"[A-Za-z]{4}", t) for t in things)
    ):
        # "is listed as 29 April 2026, Thursday. Is this date correct?": the thing is what the
        # sentence says about the date
        said = next(s for s in re.split(r"(?<=[.?!])\s+", question) if find_dates(s))
        for f in reversed(find_dates(said)):
            said = f"{said[: f.start]} {said[f.end :]}"
        things = [" ".join(said.split())]
    things = [t for t in things if _names_something(t)][:MAX_THINGS]
    if not things:
        return None
    dated = [r for r in rows if r.cells and r.days and r.name]
    long = {t for t in {r.table for r in dated} if sum(r.table == t for r in dated) > LONG_TABLE}
    words = frozenset().union(*map(words_of, things))
    dated = [r for r in dated if r.table not in long or words & words_of(r.name)]
    vectors = await _embedded(embedder, [*things, *(r.name for r in dated)])
    if not vectors or not dated:
        return None
    names = named_in(question)[0]
    own = {t: names_of_one(names, t, things) for t in things}
    # a name every row stands under (the college, the calendar) sets no row apart
    plan = Plan("fields")
    scopes = find_scopes(question, dated)
    seen: set[tuple] = set()
    found = {
        (scope, thing): _rows_for(
            thing, [r for r in dated if r.semester == scope], vectors, own[thing]
        )
        for scope in scopes
        for thing in things
    }
    if None not in scopes:
        # what belongs to no semester (the convocation, a meeting), only when no semester has it
        for thing in things:
            if not any(found[(scope, thing)] for scope in scopes):
                rest = _rows_for(
                    thing, [r for r in dated if r.semester is None], vectors, own[thing]
                )
                rest = in_semester(question, rest, rows) or []  # D95: "during the odd semester"
                if rest:
                    found[(None, thing)] = rest
                    for scope in scopes:
                        del found[(scope, thing)]
    if today and _NEXT.search(question):
        found = _coming(found, today)
    for (scope, thing), rows_found in found.items():
        if not rows_found:
            plan.missing.append(f"{thing}{f' ({scope} semester)' if scope else ''}")
        shown = [x for row in rows_found for x in with_exceptions(row, rows, words_of)]
        for row in shown:
            if (key := (row.hit.chunk.id, row.text)) not in seen:
                seen.add(key)
                plan.facts.append(fact_of(row, row.semester))
    named = bool(re.search(r"\b(?:odd|even|both|each)\b", question, re.I))
    names_found = [f.rows[0].name for f in plan.facts]
    if plan.facts and not named:  # asked without a semester: one that has it is enough
        plan.missing = [
            m
            for m in plan.missing
            if not any(_shared(_SCOPE.sub("", m), n) >= 0.5 for n in names_found)
        ]
    if not plan.facts:
        return plan
    plan.missing += _no_date_asked(question)
    printed = list(plan.facts)
    if asks_length(question):  # D95: two dates are no answer to "how many days"
        plan.facts += _counted(question, printed)
        if plan.facts == printed:
            plan.missing.append("the number of days")
        else:
            plan.facts = (
                [f for f in plan.facts if f.calculated] if len(printed) == 1 else plan.facts
            )
        return plan
    if claimed and len({f.rows[0].days for f in printed}) == 1:
        plan.facts += _compared(question, printed[0].rows[0])
    if asked.extremes and len(printed) > 1:
        plan.facts += _extremes(printed)
    return plan


_NO_DATE = re.compile(
    r"\b(?:how\s+(?:do|does|can|could|should|to|will)|why|who|whom|where|what\s+(?:happens\s+)?if)\b",
    re.I,
)


def _no_date_asked(question: str) -> list[str]:
    """ "When are the arrear exams, and how do I apply?": a table row answers only the first
    half. The other half goes to the AI with the row, and is never dropped in silence."""
    parts = re.split(r"(?<=[.?!;])\s+|,?\s+(?:and|but)\s+", question)
    return [p.strip(" ?.!") for p in parts if _NO_DATE.search(p)]


_SCOPE = re.compile(r" \((?:odd|even) semester\)$")
WORKED_OUT = "Worked out by AskDesk"


def _compared(question: str, row: Row) -> list[Fact]:
    """The date the question gives beside the one the document prints. Neither is changed."""
    out = []
    said_days = dict(printed_weekdays(question))
    for f in find_dates(question):
        printed = " to ".join(d.text for d in find_dates(row.text))
        same = f.day in row.days
        text = (
            f"The question says {f.text}. The document prints the same date"
            if same
            else f"The question says {f.text}, but the document prints {printed}"
        )
        real = WEEKDAY_FULL[f.day.weekday()]
        if f.day in said_days and said_days[f.day] != f.day.weekday():
            text += f". {f.text} is a {real}, not a {WEEKDAY_FULL[said_days[f.day]]}"
        out.append(Fact(WORKED_OUT, text, (row,), True))
    for day, weekday in dict(printed_weekdays(row.text)).items():
        right = weekday == day.weekday()
        text = f"{day:%d.%m.%Y} is a {WEEKDAY_FULL[day.weekday()]}"
        text += ", as printed" if right else f", but the document prints {WEEKDAY_FULL[weekday]}"
        out.append(Fact(WORKED_OUT, text, (row,), True))
    return out


def _counted(question: str, facts: Sequence[Fact]) -> list[Fact]:
    """The number of days between the two rows found, or from the first to the last day of one
    period."""
    out = []
    if len(facts) == 1:
        if between_two(question):
            return []
        counted = with_length(facts[0])
        return [counted] if counted.calculated else []
    for group in dict.fromkeys(f.group for f in facts):
        two = [f.rows[0] for f in facts if f.group == group]
        if len(facts) == 2:
            two = [f.rows[0] for f in facts]
        if len(two) == 2:
            first, last = sorted(two, key=lambda r: r.days)
            if first.days[-1] < last.days[0]:
                fact = gap_fact(question, first, last, first.days[-1], last.days[0], WORKED_OUT)
                out += [fact] if fact not in out else []
    return out


def _extremes(facts: Sequence[Fact]) -> list[Fact]:
    first = min(facts, key=lambda f: f.rows[0].days[0])
    last = max(facts, key=lambda f: f.rows[0].days[-1])
    out = []
    for label, fact in (("Earliest", first), ("Latest", last)):
        where = f" ({fact.group})" if fact.group else ""
        out.append(Fact(WORKED_OUT, f"{label}: {fact.text}{where}", fact.rows, True))
    return out


def _whole_semester(question: str, dated: Sequence[Row]) -> Plan | None:
    """An overview without a first and a last step: every row of the tables that carry the
    semester's name, for the semesters the question names."""
    named = [
        s for s in find_scopes(question, dated) if s and re.search(rf"\b{s}\b", question, re.I)
    ]
    rows = [r for s in named for r in dated if r.semester == s and s in r.under.lower()]
    plan = Plan("overview")
    plan.facts = [fact_of(r, r.semester) for r in sorted(rows, key=lambda r: (r.semester, r.days))]
    return plan if plan.facts and len(plan.facts) <= 2 * MAX_FACTS else None


async def _timeline(
    asked: Asked, question: str, rows: Sequence[Row], embedder: Embedder
) -> Plan | None:
    """Every dated row from the first step to the last, in order of date; with a focus only
    the rows about it. A model that picks "the important ones" forgets some."""
    dated = [r for r in rows if r.cells and r.days and r.name]
    # a step that shares no word with the question was made up by the AI ("coursework
    # submission" for "everything before the exams")
    ends = [t for t in asked.things if words_of(t) & words_of(question)]
    if not dated:
        return None
    if len(ends) < 2:
        return _whole_semester(question, dated)
    first, last = ends[0], ends[-1]
    vectors = await _embedded(embedder, [first, last, *(r.name for r in dated)])
    if not vectors:
        return None
    focus = frozenset().union(*map(words_of, asked.focus), frozenset())
    plan = Plan("overview")
    names = named_in(question)[0]
    for scope in find_scopes(question, dated):
        own = [r for r in dated if r.semester == scope]
        a, b = _rows_for(first, own, vectors, names), _rows_for(last, own, vectors, names)
        if not a or not b or a[0].table != b[0].table or a[0].days[0] > b[0].days[-1]:
            plan.missing.append(f"{first} to {last}{f' ({scope} semester)' if scope else ''}")
            continue
        between = [
            r for r in own
            if r.table == a[0].table and a[0].days[0] <= r.days[0] <= b[0].days[-1]
        ]  # fmt: skip
        about = [r for r in between if focus & words_of(r.name) or r in (a[0], b[0])]
        chosen = about if focus and len(about) > 2 else between
        plan.facts += [fact_of(r, scope) for r in sorted(chosen, key=lambda r: r.days)]
        if len(chosen) < len(between):
            plan.note = (
                "These are the steps about what you asked. The document has more dates in "
                "between, for example for marks and forms."
            )
    return plan if plan.facts and len(plan.facts) <= 2 * MAX_FACTS else None


# --- lists -------------------------------------------------------------------------------------


def _name_column(rows: Sequence[Row]) -> str:
    """What this table calls its entries: "Name of the Event", "Occasion/ Festival"."""
    row = rows[0]
    return next((k for k, v in row.cells.items() if v == row.name), "")


def _tables(rows: Sequence[Row]) -> list[list[Row]]:
    by: dict[tuple, list[Row]] = {}
    for r in rows:
        if r.cells and r.name:
            by.setdefault(r.table, []).append(r)
    return list(by.values())


def _describes(rows: Sequence[Row]) -> str:
    title = rows[0].under or rows[0].hit.chunk.section or ""
    return f"{title}. {_name_column(rows)}: {'; '.join(r.name for r in rows[:4])}"


_OFFICE_WORDS = words_of(
    "department directorate office school centre center division faculty board cell wing team unit "
    "section committee people college university"
)


def _same_office(asked: str, value: str) -> bool:
    """Biotechnology is near Biological Sciences in meaning, and is another department: at
    least half of the name itself must be there, as words or as initials ("CSE")."""
    own, have = words_of(asked) - _OFFICE_WORDS, words_of(value)
    there = sum(w in have or (len(w) <= 6 and initials_have(w, value)) for w in own)
    return bool(own) and 2 * there >= len(own)


async def _office(asked: str, rows: Sequence[Row], embedder: Embedder) -> str:
    """The office of the table the question means: "student affairs wing" is the "Directorate of
    Student Affairs". "" when none is clearly the nearest."""
    name = {r.name for r in rows}
    values = [
        v
        for v in dict.fromkeys(v for r in rows for v in r.cells.values())
        if v not in name and not SERIAL.match(v) and not find_dates(v) and words_of(v)
    ]
    if exact := [v for v in values if plain(v) == plain(asked)]:
        return exact[0]
    vectors = await _embedded(embedder, [asked, *values])
    if not vectors or not values:
        return ""
    rated = sorted(((_near(vectors[asked], vectors[v]), v) for v in values), reverse=True)
    rated = [x for x in rated if _same_office(asked, x[1])] or [(0.0, "")]
    score, best = rated[0]
    rivals = [s for s, v in rated[1:] if plain(best) not in plain(v)]
    return best if score >= OFFICE_CLOSE and score - max(rivals, default=0) >= OFFICE_MARGIN else ""


def _in_question(months, question: str, rows: Sequence[Row]):
    """The period, when the question really names one. "Which holidays fall in the odd semester?"
    names none, and the AI once made up September 2023. "in January" has no year, so the year
    is the one in which the document has entries."""
    if not months or re.search(rf"\b{months[0][0].year}\b", question):
        return months
    if not MONTH_NAME.search(question):
        return []
    ((first, last),) = months
    for year in sorted({d.year for r in rows if r.cells for d in r.days}):
        moved = first.replace(year=year), last.replace(year=year + last.year - first.year, day=28)
        moved = moved[0], (moved[1] + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        if any(r.cells and r.days and moved[0] <= r.days[0] <= moved[1] for r in rows):
            return [moved]
    return months


async def _list(
    asked: Asked, question: str, rows: Sequence[Row], embedder: Embedder
) -> Plan | None:
    tables = _tables([r for r in rows if not total_row(r)])
    tables = [t for t in tables if any(r.days for r in t) and not any(map(total_row, t))]
    if not tables:
        return None
    # D96: days written in the question are read by code: the AI gives whole months only
    window = window_in(question, academic_years_in(rows[0].hit.document.title or "") or None)
    months = [(window.start, window.end)] if window else asked.months()
    if ((asked.start or asked.end) and not months) or (not window and dates_left(question)):
        return None  # a period that was not understood is never left out in silence
    if not window:
        months = _in_question(months, question, rows)
    lead = named_office = period = outside = ""
    periods: list[Period] | None = None
    if asked.office:
        chosen = []
        for table in tables:
            if office := await _office(asked.office, table, embedder):
                lead, named_office = f" for the {office}", office
                chosen += [
                    r for r in table if any(plain(office) in plain(v) for v in r.cells.values())
                ]
    else:
        things = [t for t in asked.things if words_of(t) or t.strip()]
        texts = {id(t): _describes(t) for t in tables}
        vectors = await _embedded(embedder, [*things, question, *texts.values()])
        if not vectors or not things:
            return None
        rated = [(max(_near(vectors[x], vectors[texts[id(t)]]) for x in things), t) for t in tables]
        score, best = max(rated, key=lambda x: x[0])
        if score < TABLE_CLOSE:
            return None
        chosen = [r for t in tables if _name_column(t) == _name_column(best) for r in t]
        # "sports events": what the table's own title does not say must be in the entries
        titles = words_of(f"{_name_column(best)} {best[0].under} {best[0].hit.chunk.section or ''}")
        own = [words_of(t) - titles - COMMON_WORDS for t in things]
        if any(own):
            chosen = [r for r in chosen if any(o and o <= words_of(r.text) for o in own)]
    named = [s for s in find_scopes(question, chosen) if s]
    if re.search(r"\b(?:odd|even)\b", question, re.I):
        if any(r.semester for r in chosen):
            chosen = [r for r in chosen if r.semester in named]
        elif not months:  # D95: a table without semesters: the dates of the semester decide
            periods = semester_periods(question, rows)
            if not periods:
                return None
            every, chosen = len(chosen), inside(periods, chosen)
            outside = outside_note(every - len(chosen))
    undated = [r for r in chosen if not r.days]
    no_day: list[Row] = []  # D98: "November 2026 (3rd week)" belongs to a question for November
    if months:
        ((first, last),) = months
        when = [(r, r.period) for r in chosen]
        fits = [r for r, p in when if p and p[0] <= last and p[1] >= first]
        chosen, no_day = [r for r in fits if r.days], [r for r in fits if not r.days]
        undated = [r for r, p in when if p is None]
        one = (first.year, first.month) == (last.year, last.month)
        period = f" in {first:%B %Y}" if one else f" from {first:%B %Y} to {last:%B %Y}"
        if window:
            period = f" {window.text}"
    # "workshops of this department": the entries whose name says all of that. The others are
    # counted below, so nothing is left out in silence
    left_out = 0
    if named_office:
        kinds = [words_of(t) - COMMON_WORDS for t in asked.things]
        named_so = all(kinds) and [r for r in chosen if any(k <= words_of(r.name) for k in kinds)]
        if named_so and all(any(k <= words_of(r.name) for r in named_so) for k in kinds):
            left_out = len(chosen) - len(named_so)
            chosen = named_so
    if not chosen or len(chosen) > MAX_FACTS:
        return None
    order = {t: i for i, t in enumerate(dict.fromkeys(title_of(r, r.semester) for r in chosen))}
    if months or not undated:
        chosen.sort(key=lambda r: (0 if months else order[title_of(r, r.semester)], r.days))
    title = chosen[0].hit.document.title or "The document"
    entries = "entry" if len(chosen) == 1 else "entries"
    plan = Plan("list", lead=f"{title} lists {len(chosen)} {entries}{lead}{period}:")
    plan.facts = [
        Fact("" if months else title_of(r, r.semester), r.line(named_office), (r,)) for r in chosen
    ]
    plan.facts += [
        Fact("Dates that were counted", p.text(), (p.first, p.last), True) for p in periods or ()
    ]
    plan.facts += [Fact("Printed without an exact day", r.line(named_office), (r,)) for r in no_day]
    notes = [outside] if outside else []
    if left_out:
        notes.append(
            f"The {named_office} has {left_out} more entries{period}; their names do not say "
            f'"{asked.things[0]}".'
        )
    if months and undated:
        notes.append(
            f"{len(undated)} more entries have no exact date in the document, so they are not in "
            "this list."
        )
    plan.note = " ".join(notes)
    return plan


# --- totals ------------------------------------------------------------------------------------


async def _totals(
    asked: Asked, question: str, rows: Sequence[Row], embedder: Embedder
) -> Plan | None:
    tables = _tables(rows)
    numbers = [(t, found) for t in tables for r in t if (found := total_row(r))]
    if not numbers:
        return None
    things = [t for t in asked.things if t.strip()]
    others = [t for t in tables if not any(map(total_row, t))]

    def text(t) -> str:
        return f"{t.row.under or t.row.hit.chunk.section or ''}. {t.name} per month"

    vectors = await _embedded(
        embedder, [question, *things, *(text(n) for _, n in numbers), *map(_describes, others)]
    )
    if not vectors:
        return None
    asks = [question, *things]

    def near(description: str) -> float:
        return max(_near(vectors[a], vectors[description]) for a in asks)

    rated = [(near(text(n)), n) for _, n in numbers]
    best = max(s for s, _ in rated)
    if best < TABLE_CLOSE or best < max((near(_describes(t)) for t in others), default=0) - 0.02:
        return None
    chosen: dict[str | None, tuple[float, object]] = {}
    for score, n in rated:
        if best - score <= 0.08 and score > chosen.get(n.row.semester, (0, None))[0]:
            chosen[n.row.semester] = (score, n)
    scopes = [s for s in find_scopes(question, [n.row for _, n in rated]) if s in chosen]
    if not scopes:
        return None
    return totals_plan([(s, chosen[s][1]) for s in scopes], question, sums=True)


# --- all of it ---------------------------------------------------------------------------------


def missing_names(names: Iterable[str], text: str) -> list[str]:
    """The names that stand nowhere in this text: not as a word, not in a code ("CLA" in
    "CLA-2"), not written out ("CSE", "Computer Science and Engineering"). Stricter than for
    one row: in a long text nearly every word is near some other one."""
    words = words_of(text)
    return sorted(
        n
        for n in names
        if not (n in words or _code(n, words) or (len(n) <= 6 and initials_have(n, text)))
    )


def _absent(asked: Asked, question: str, pieces: Mapping[object, Sequence]) -> list[str]:
    """Names of the thing asked for ("Database Management Systems") that stand nowhere in the
    documents found: nothing there can answer it."""
    about = words_of(" ".join(asked.things))
    names = [n for n in named_in(question)[0] if n in about]
    return missing_names(names, " ".join(h.chunk.content for x in pieces.values() for h in x))


# "which semester has the latest deadline", "is it right?" are about the rows already found
_ASKS_ANEW = re.compile(r"\W*(?:also\s+)?(?:what|when|who|where|how\s+much)\b", re.I)
_COMPARES = words_of(
    "earliest latest longest shortest longer shorter earlier later first difference more most "
    "total right correct match same"
)


def _parts_left(asked: Asked, question: str, plan: Plan) -> list[str]:
    """D96: "When does teaching end, and what is the library fine?": the AI named only the
    first thing, its row was found, and the answer called itself complete. A part that no
    looked-up thing and no found row shares a word with has no answer yet."""
    parts = parts_of(question)
    if len(parts) < 2:
        return []
    said = words_of(" ".join(asked.things)).union(
        *(words_of(r.about) for f in plan.facts for r in f.rows)
    )
    own = [(p, words_of(p) - COMMON_WORDS - _COMPARES) for p in parts if _ASKS_ANEW.match(p)]
    return [asked_name(p) for p, words in own if words and not words & said]


async def find(
    asked: Asked,
    question: str,
    pieces: Mapping[object, Sequence],
    embedder: Embedder,
    *,
    relative: bool = False,
    today: dt.date | None = None,
) -> Meaning:
    """pieces: every text piece of the best documents that count, best document first.
    relative: the question says "next week"; the AI does not know today, so its period would
    be a guess, and the rows are left to the date rules (SPEC D10)."""
    out = Meaning(asked)
    if asked.kind == "other" or (relative and asked.kind in ("list", "timeline")):
        return out
    kind = asked.kind
    if kind == "wrong_dates" and find_dates(question):
        kind = "facts"  # it asks about this one date
    if kind == "facts" and asks_no_date(question):
        return out  # D92: no row with a date answers it
    if kind == "wrong_dates" and not _CHECKING.search(question):
        return out  # D92: "why was 3 November a holiday?" got a report about all dates
    best: Plan | None = None
    texts = [h.chunk.content for hits in pieces.values() for h in hits]
    everything = " ".join(texts)
    for hits in pieces.values():
        rows = rows_of(hits)
        if not any(r.cells for r in rows):
            continue
        rows = rows_for_asker(question, rows, words_of)  # D95: for whom each row holds
        if kind == "wrong_dates":
            plan = check_plan(rows)
        elif kind == "timeline":
            # several named steps are asked for one by one; only two are the ends of a period
            own = all(words_of(t) & words_of(question) for t in asked.things)
            several = own and len(asked.things) > 2
            steps = several and await _facts(asked, question, rows, embedder)
            plan = steps if steps and steps.complete else None
            plan = plan or await _timeline(asked, question, rows, embedder)
        elif kind == "totals":
            plan = await _totals(asked, question, rows, embedder) or await _list(
                asked, question, rows, embedder
            )
        elif kind == "list":
            plan = await _list(asked, question, rows, embedder)
        else:
            plan = await _facts(asked, question, rows, embedder, today)
        if plan is None or not (plan.facts or plan.lead):
            continue
        own_year = find_dates(question) or of_the_year(question, plan, titles=True)
        if plan.kind == "fields" and not own_year:
            continue  # D95: "Convocation 2028" is not the one of 2027
        if plan.kind == "fields" and (
            _other_time(question, plan, texts) or _whom_left(question, plan, everything)
        ):
            continue
        if best is None or len(plan.missing) < len(best.missing):
            best = plan
        if plan.complete:
            break
    if best is not None and best.kind == "fields":
        best.conflicts = dated_elsewhere(best, pieces)
        no_time(best, question)
        best.missing += _parts_left(asked, question, best)
        if not (today and _NEXT.search(question)):
            best.note = other_semester_note(question, best, pieces)
    out.plan = best
    if best is None and asked.kind == "facts":
        out.absent = _absent(asked, question, pieces)
    return out


def outside_period(text: str, asked: Asked, question: str) -> tuple[str, list[str]]:
    """The list without entries whose dates all lie outside the period asked for: "9 March" for
    January and February. (the text, the lines)."""
    months = asked.months() if asked.kind == "list" else []
    if not months or not re.search(rf"\b{months[0][0].year}\b", question):
        return text, []
    ((first, last),) = months
    kept, out = [], []
    for line in text.splitlines():
        days = [f.day for f in find_dates(line)]
        wrong = days and all(d < first or d > last for d in days)
        wrong = wrong and not (len(days) == 2 and days[0] < first and days[1] > last)
        (out if wrong else kept).append(line)
    return ("\n".join(kept), out) if out else (text, [])


__all__ = ["Asked", "Meaning", "find", "outside_period", "understand"]
