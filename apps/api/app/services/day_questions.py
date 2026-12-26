"""Questions that need more than one date read and compared (DECISIONS D96).

Finding both dates is only half of an answer. A small AI adds days wrongly and says "yes"
without looking, so code reads these questions, looks the dates up in the table rows and works
the rest out itself, with the rows as sources:

- "which date is 10 days after the last day of teaching?";
- "how many days from 3 August 2026 to 30 November 2026?" (both dates in the question);
- "does this workshop overlap the odd semester teaching period?", "is it held during ...?";
- "compare the teaching periods of both semesters", "how long is the odd semester?";
- "which comes first, A or B?";
- "all the dates of the robotics workshop": every row with this name;
- "which events are tentative?": a word of status that the rows print themselves;
- "which events fall in the winter break?": a period that a row of the document prints.

Every reader gives None when a word of the question is left that it does not understand. No
document, college, department or date is named here."""

import datetime as dt
import re
from collections.abc import Mapping, Sequence

from app.services.calculations import _WORDS as NUMBER_WORDS
from app.services.limits import by_range
from app.services.periods import Period
from app.services.plan import (
    Fact,
    Plan,
    asks_length,
    edge_of,
    fact_of,
    find_row,
    find_rows,
    find_scopes,
    gap_fact,
    named_scopes,
    of_the_year,
    real_tables,
    semester_periods,
    short_names,
    title_of,
    warn,
    without_months,
    words_of,
)
from app.services.request import asks_clock
from app.services.row_questions import EVENT_WORDS as _EVENT_WORDS
from app.services.row_questions import READERS as ROW_READERS
from app.services.row_questions import core, rows_called
from app.services.rows import Row, rows_of
from app.services.window import Window, dates_left, days_named, window_in, without_window

MAX_ENTRIES = 200  # a complete list is never cut: a longer one is left to the usual way
WORKED_OUT = "Worked out by AskDesk"
_ASKS_OTHER = re.compile(r"\b(?:why|who|whom|where|how(?!\s+(?:many|long))|venue|fees?)\b", re.I)


def _known(day: dt.date, rows: Sequence[Row]) -> Row | None:
    """A row that prints this date as its first or its last one."""
    return next((r for r in rows if r.cells and r.days and day in (r.days[0], r.days[-1])), None)


def _rows_named(phrase: str, rows: Sequence[Row]) -> list[Row]:
    """The rows whose name has every word of the phrase and the fewest others: all rows of one
    name, because a thing can take place more than once."""
    wanted = words_of(without_months(phrase)) - _EVENT_WORDS
    if not wanted:
        return []
    fits = [(len(words_of(r.name) - wanted), r) for r in rows if r.cells and r.days]
    fits = [(n, r) for n, r in fits if wanted <= words_of(r.name) and n <= len(wanted)]
    least = min((n for n, _ in fits), default=0)
    best = [r for n, r in fits if n == least]
    return best if len({words_of(r.name) for r in best}) == 1 else []


# --- a date so many days after another one ------------------------------------------------------

_COUNT = rf"\d{{1,3}}|{'|'.join(sorted(NUMBER_WORDS, key=len, reverse=True))}"
_DAYS_FROM = re.compile(
    rf"\b(?P<n>{_COUNT}|one|a)\s+(?:calendar\s+)?(?P<unit>days?|weeks?)\s+"
    r"(?P<way>after|before|from|prior\s+to)\s+(?P<what>[^?;]+)",
    re.I,
)
_ASKS_WHICH_DATE = re.compile(
    r"\b(?:when|(?:what|which)\s+(?:is\s+the\s+|will\s+be\s+the\s+)?(?:calendar\s+)?(?:date|day))\b",
    re.I,
)


def _by_days_from(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _DAYS_FROM.search(question)
    if not m or not _ASKS_WHICH_DATE.search(question) or asks_length(question):
        return None
    if words_of(question[: m.start()]) - words_of("falls fall comes exactly"):
        return None
    number = m["n"].lower()
    n = int(number) if number.isdigit() else NUMBER_WORDS.get(number, 1)
    n *= 7 if m["unit"].lower().startswith("week") else 1
    later = m["way"].lower() in ("after", "from")
    plan = Plan("dates")
    said = days_named(m["what"], years)
    if len(said) == 1 and not words_of(without_window(m["what"], said)):
        day = said[0].start
        if (row := _known(day, rows)) is None:
            return None
        found = [(day, row, "", f"{day:%d.%m.%Y}")]
    else:
        found = []
        for scope in named_scopes(m["what"]) or find_scopes(m["what"], rows):
            fits = find_rows(m["what"], rows, scope)
            if len(fits) != 1:
                plan.missing.append(f"{m['what'].strip()}{f' ({scope} semester)' if scope else ''}")
                continue
            row = fits[0]
            day = edge_of(m["what"], row, -1 if later else 0)
            found.append((day, row, title_of(row, scope), f"{day:%d.%m.%Y} ({row.name})"))
    for day, row, group, name in found:
        out = day + dt.timedelta(days=n if later else -n)
        text = f"{n} days {'after' if later else 'before'} {name}: {out:%d.%m.%Y}, {out:%A}"
        plan.facts.append(Fact(group, text, (row,), True))
    return plan if plan.facts else None


# --- the days between two dates of the question -------------------------------------------------


def _by_two_dates(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    if not asks_length(question):
        return None
    said = days_named(question, years)
    if len(said) != 2 or said[0].start >= said[1].start:
        return None
    rest = words_of(without_window(question, said))
    if rest - words_of("elapsed how many count counting counted first last inclusive long number"):
        return None
    first, last = (_known(w.start, rows) for w in said)
    if first is None or last is None:
        return None
    fact = gap_fact(question, first, last, said[0].start, said[1].start, "", names=False)
    return Plan("gap", [fact])


# --- yes or no: is one inside the other? --------------------------------------------------------

_INSIDE = re.compile(
    r"^\W*(?:is|are|was|were|do|does|did|will|would|can)\s+(?P<a>.+?)\s+"
    r"(?:(?:be\s+)?(?:held|organi[sz]ed|conducted|scheduled|planned|happen(?:ing)?|tak(?:e|ing)\s+"
    r"place)\s+)?"
    r"(?:overlaps?(?:\s+with)?|clash(?:es)?\s+with|coincides?\s+with|"
    r"(?:falls?|falling|lies?|comes?)(?:\s+(?:within|inside|in|during|under|on)|(?=\s+between\b))|"
    r"within|during|inside)"
    r"\s+(?P<b>[^?]+)",
    re.I,
)
_SEMESTER_PERIOD = re.compile(
    r"\b(?:teaching|class(?:es)?|semester|sem)\b(?:\s+(?:period|time|days?))?", re.I
)


def _period_of(
    phrase: str, rows: Sequence[Row], years: set[int] | None
) -> tuple[Window, str, tuple[Row, ...]] | None:
    """(its days, how to name it, the rows that print them): dates that are written out, a
    semester, or something with a first and a last day in the document."""
    if window := window_in(phrase, years):
        return window, window.text.removeprefix("from "), ()
    scopes = named_scopes(phrase)
    rest = words_of(_SEMESTER_PERIOD.sub(" ", phrase))
    if len(scopes) == 1 and not rest:
        periods: list[Period] | None = semester_periods(phrase, rows)
        if not periods:
            return None
        (p,) = periods
        name = f"the {p.semester} semester ({p.first.name} {p.start:%d.%m.%Y} to {p.last.name} "
        return Window(p.start, p.end, phrase), f"{name}{p.end:%d.%m.%Y})", (p.first, p.last)
    fits = [r for s in scopes or find_scopes(phrase, rows) if (r := find_row(phrase, rows, s))]
    if len({(r.name, r.days) for r in fits}) != 1 or fits[0].days[-1] < fits[0].days[0]:
        return None
    row = fits[0]
    days = row.days
    shown = f"{days[0]:%d.%m.%Y} to {days[-1]:%d.%m.%Y}" if len(days) > 1 else f"{days[0]:%d.%m.%Y}"
    return Window(days[0], days[-1], phrase), f"{row.name} ({shown})", (row,)


def _by_overlap(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _INSIDE.search(question)
    if not m or _ASKS_OTHER.search(question) or asks_clock(question):
        return None
    things = _rows_named(m["a"], rows)
    period = _period_of(m["b"], rows, years)
    if not things or period is None:
        return None
    if year := re.search(r"\b20\d\d\b", m["a"]):
        things = [r for r in things if any(str(d.year) == year[0] for d in r.days)]
    if month := _month_of(m["a"]):
        things = [r for r in things if any(d.month == month for d in r.days)]
    window, name, proof = period
    if not things or any(r in proof for r in things):
        return None
    plan = Plan("overlap")
    for row in things:
        if window.cuts(row.days):
            say = f"Partly. Some of its days are inside {name}, some are outside"
        elif window.has(row.days):
            say = f"Yes. It is inside {name}"
        else:
            side = "before" if row.days[0] < window.start else "after"
            say = f"No. It is {side} {name}"
        plan.facts.append(Fact("", f"{say}. {row.line()}", (row, *proof), True))
    return plan


def _month_of(text: str) -> int | None:
    found = {
        i
        for i, name in enumerate(
            ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
        )
        if re.search(rf"\b{name}[a-z]*\b", text, re.I) and without_months(text) != text
    }
    return found.pop() if len(found) == 1 else None


# --- how long the semesters are -----------------------------------------------------------------

_TEACHING = re.compile(
    r"\b(?:teaching|class)\s+(?:periods?|durations?|time)\b"
    r"|\b(?:length|duration)s?\s+of\s+(?:the\s+|both\s+)*(?:(?:odd|even|and)[\s-]+(?:the\s+)?)*sem\w*"
    r"|\bhow\s+long\s+(?:is|are)\s+(?:the\s+|both\s+)*(?:(?:odd|even|and)[\s-]+(?:the\s+)?)*sem\w*"
    r"|\b(?:longer|shorter)\s+sem\w*",
    re.I,
)
_TEACHING_REST = words_of(
    "teaching longer shorter long short length duration compare difference semester calendar many "
    "time elapsed start end start last"
)


def _by_teaching(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    if not _TEACHING.search(question) or re.search(r"\bworking\b", question, re.I):
        return None
    if words_of(_TEACHING.sub(" ", question)) - _TEACHING_REST - words_of("class"):
        return None
    if window_in(question, years) or without_months(question) != question:
        return None
    periods = semester_periods(question if named_scopes(question) else "both semesters", rows)
    if not periods:
        return None
    plan = Plan("period")
    for p in periods:
        days = (p.end - p.start).days
        text = (
            f"{p.semester.capitalize()} semester teaching: {p.start:%d.%m.%Y} ({p.first.name}) to "
            f"{p.end:%d.%m.%Y} ({p.last.name}), {days} days apart, {days + 1} with both dates "
            "counted"
        )
        plan.facts.append(Fact("", text, (p.first, p.last), True))
    if len(periods) == 2:
        a, b = sorted(periods, key=lambda p: p.end - p.start, reverse=True)
        more = ((a.end - a.start) - (b.end - b.start)).days
        text = (
            f"The {a.semester} semester has the longer teaching period, by {more} days"
            if more
            else "Both teaching periods have the same length"
        )
        plan.facts.append(Fact("", text, (a.first, a.last, b.first, b.last), True))
    return plan


# --- which one is first -------------------------------------------------------------------------

_FIRST = re.compile(
    r"\bwhich\b(?P<lead>[^,:?]*?)\b(?:first|earlier|sooner|later|last)\b(?P<scope>[^,:?]*)[,:]\s*"
    r"(?P<a>[^?]+?),?\s+or\s+(?P<b>[^?]+)",
    re.I,
)


def _by_first(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    m = _FIRST.search(question)
    if not m or words_of(f"{m['lead']} {m['scope']}") - words_of("comes come is happens date"):
        return None
    plan = Plan("compared")
    for scope in named_scopes(question) or find_scopes(question, rows):
        two = [find_rows(x, rows, scope) for x in (m["a"], m["b"])]
        if any(len(x) != 1 for x in two):
            plan.missing.append(f"{m['a']} or {m['b']}")
            continue
        first, second = sorted((x[0] for x in two), key=lambda r: r.days)
        group = title_of(first, scope)
        plan.facts += [fact_of(first, scope), fact_of(second, scope)]
        if first.days[0] == second.days[0]:
            text = "Both are on the same day"
        else:
            gap = (second.days[0] - first.days[0]).days
            text = f"First: {first.name}, {gap} days before {second.name}"
        plan.facts.append(Fact(group, text, (first, second), True))
    return plan if plan.facts else None


# --- every date of one thing --------------------------------------------------------------------

_ALL_DATES = re.compile(
    r"\b(?:all|every|each)\s+(?:of\s+)?(?:the\s+)?(?:dates?|times?|days|schedules?)\b"
    r"|\bwhat\s+are\s+the\s+(?:dates?|days)\b"
    r"|\bhow\s+(?:many\s+times|often)\b|\bwhen\b|\b(?:what|which)\s+(?:dates?|days?)\b"
    r"|\bdates\b",
    re.I,
)


def _by_every_date(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """The rows of one name: "Hands on Robotics Workshop" is held five times."""
    if not _ALL_DATES.search(question) or _ASKS_OTHER.search(
        re.sub(r"\bhow\s+often\b", " ", question, flags=re.I)
    ):
        return None
    if asks_clock(question) or asks_length(question) or named_scopes(question):
        return None
    if without_months(question) != question:
        return None
    count = re.compile(r"\bhow\s+(?:many\s+times|often)\b", re.I)
    asked = _ALL_DATES.sub(" ", count.sub(" ", question))
    wanted = words_of(asked) - words_of("held")
    loose = [r for r in rows if r.cells and r.days and r.semester is None]
    same = [r for r in loose if words_of(r.name) == wanted]
    if len(same) < 2:  # D98: "lamp lectures": the 24th, the 25th ...; or its short name
        wanted -= _EVENT_WORDS
        same = [r for r in loose if wanted in (core(r.name), *map(words_of, short_names(r.name)))]
    if not same and count.search(question):  # D98: a part of the name: "the 05-Day training"
        same = [r for r in rows_called(asked, loose) if r.days]
    # one word is a name only when it is written like one
    named = len(wanted) >= 2 or (wanted and re.search(r"\b[A-Z][A-Z\-]{2,}\b", asked))
    if not named or len(same) < (1 if count.search(question) else 2):
        return None
    plan = Plan("series", [fact_of(r, None) for r in sorted(same, key=lambda r: r.days)])
    times = "time" if len(same) == 1 else "times"
    plan.lead = f"{same[0].hit.document.title or 'The document'} lists it {len(same)} {times}:"
    return plan


# --- a word of status ---------------------------------------------------------------------------

_STATUS = re.compile(
    r"\b(?P<word>tentative(?:ly)?|provisional(?:ly)?|cancell?ed|postponed)\b", re.I
)


def _by_status(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "Which events are tentative?": the rows that print the word, with a date or without."""
    found = _STATUS.search(question)
    if not found or not re.search(r"\b(?:which|what|list|all|show|find|identify|are there)\b",
                                  question, re.I):  # fmt: skip
        return None
    rest = _STATUS.sub(" ", question)
    if words_of(rest) - _EVENT_WORDS - words_of("status marked entries academic item still only"):
        return None
    if without_months(rest) != rest or named_scopes(rest):
        return None
    word = re.sub(r"ly$", "", found["word"].lower())
    fits = [r for r in rows if r.cells and word in r.text.lower()]
    if not fits or len(fits) > MAX_ENTRIES:
        return None
    entries = "entry" if len(fits) == 1 else "entries"
    title = fits[0].hit.document.title or "The document"
    lead = f"{title} marks {len(fits)} {entries} as {word}:"
    plan = Plan("status", [fact_of(r, None) for r in fits], lead=lead)
    tables: dict[str, list[Row]] = {}  # D98: a title that says it for all rows of its table
    for r in rows:
        if r.cells and r.status == word:
            tables.setdefault(r.title, []).append(r)
    for title, own in tables.items():
        text = f'All {len(own)} entries of the table "{title}"'
        plan.facts.append(Fact("Marked in the title of the table", text, (own[0],), True))
    return plan


# --- everything within a period that a row prints -----------------------------------------------

_DURING = re.compile(r"\b(?:during|within|in|over)\s+(?P<what>(?:the\s+)?[^?.;]+)", re.I)


def _by_period(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "Which events fall in the winter break?", "all events in the odd semester"."""
    m = _DURING.search(question)
    if not m or not re.search(r"\b(?:events?|activit\w+|programm?e?s?)\b", question, re.I):
        return None
    if words_of(question[: m.start()]) - _EVENT_WORDS or words_of(question[m.end() :]):
        return None
    if without_months(question) != question or not (period := _period_of(m["what"], rows, years)):
        return None
    window, name, proof = period
    fits = sorted((r for r in _events(rows) if window.has(r.days)), key=lambda r: r.days)
    if not fits or not proof or len(fits) > MAX_ENTRIES:
        return None
    plan = Plan("list", lead=f"{len(fits)} entries have at least one day in {name}:")
    plan.facts = [fact_of(r, None) for r in fits]
    plan.facts.append(Fact("Dates that were counted", name, proof, True))
    return plan


def _events(rows: Sequence[Row]) -> list[Row]:
    """The rows of tables that call their entries events, without semester and exam dates."""
    return [
        r
        for r in rows
        if r.cells and r.days and r.semester is None
        and any("event" in words_of(k) for k in (*r.cells, r.under))
    ]  # fmt: skip


def _by_window(question: str, rows: Sequence[Row], years: set[int] | None) -> Plan | None:
    """ "What happens from 15 to 20 August 2026?": every row with a day in these days."""
    window = window_in(question, years)
    if window is None or asks_length(question) or asks_clock(question):
        return None
    rest = without_window(question, [window])
    if words_of(rest) - _EVENT_WORDS or _ASKS_OTHER.search(rest) or named_scopes(rest):
        return None
    if not re.search(
        r"\b(?:events?|activit\w+|programm?e?s?|happen\w*|anything|held)\b", rest, re.I
    ):
        return None
    fits = [r for r in rows if r.cells and r.days and window.has(r.days)]
    others = 0
    if re.search(r"\bevents?\b", rest, re.I) and (events := _events(fits)):
        others, fits = len(fits) - len(events), events
    if not fits or len(fits) > MAX_ENTRIES:
        return None
    title = fits[0].hit.document.title or "The document"
    entries = "entry" if len(fits) == 1 else "entries"
    order = {r.table: i for i, r in reversed(list(enumerate(fits)))}
    fits.sort(key=lambda r: (order[r.table], r.days))
    lead = f"{title} has {len(fits)} {entries} {window.text}:"
    plan = Plan("days", [fact_of(r, None) for r in fits], lead=lead)
    if others:
        plan.note = (
            f"The other tables have {others} more dates in these days, for example deadlines and "
            "holidays. Ask for all dates to see them."
        )
    return plan


_READERS = (
    *ROW_READERS,
    by_range,
    _by_days_from,
    _by_two_dates,
    _by_first,
    _by_teaching,
    _by_overlap,
    _by_status,
    _by_every_date,
    _by_window,
    _by_period,
)


def read_day_question(
    question: str, pieces: Mapping[object, Sequence], years: set[int] | None
) -> Plan | None:
    """The plan of the first document that has every date (best document first)."""
    for hits in pieces.values():
        rows = real_tables(rows_of(hits)) if hits else []
        if not any(r.cells for r in rows):
            continue
        for read in _READERS:
            plan = read(question, rows, years)
            if plan is None or not plan.complete:
                continue
            if dates_left(question) or of_the_year(question, plan, titles=True):
                warn(plan, rows)  # D98: also here a date that can't be right is marked
                return plan
    return None
