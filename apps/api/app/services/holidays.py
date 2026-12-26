"""Questions about one day or the next holiday, answered by code (DECISIONS D94).

"when is the next holiday?", "is 25th a holiday?", "kal college hai?", "are there exams on 15
January 2027?", "any holidays this month?": a small AI looked at one list, took its first row
and forgot today's date, or said "Yes, there are exams" for a holiday inside the exam weeks.

Every published statement about a day is collected (rows of holiday lists, "is declared a
holiday"). The newest document that speaks about a day decides. When it is not plain ("25 August
is a working day instead"), code says nothing and the usual way answers."""

import datetime as dt
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document
from app.services import profiles
from app.services.datecheck import find_dates
from app.services.permissions import Viewer, document_filter
from app.services.plan import Fact, Plan
from app.services.rows import SERIAL, WEEKDAY, Row, rows_of
from app.services.search import SearchHit

MAX_PIECES = 600
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_MONTH = "|".join(f"{m}|{m[:3]}" for m in _MONTHS)
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

_HOLIDAY = re.compile(r"\b(?:holidays?|chh?utt?iy?a?n?|closed|closure)\b", re.I)
_OPEN = re.compile(
    r"\b(?:open|working\s+day|(?:college|university|campus|class(?:es)?)\s+hai)\b", re.I
)
_EXAMS = re.compile(r"\b(?:exams?|examinations?)\b", re.I)
_YES_NO = re.compile(r"^\W*(?:is|are|will|do|does|any|kya)\b|\bhai\b", re.I)
_NEXT = re.compile(
    r"\b(?:next|upcoming|nearest|agl[ia])\s+(?:\w+\s+)?(?:holiday|chh?utt?i)\b", re.I
)
_PAST = re.compile(r"\b(?:tha|thi|yesterday|was|were|last|previous|why|kyun?|compensat\w*)\b", re.I)
_REASON = re.compile(
    r"\b(?:which|what|list|all|how\s+many)\b.*\bholidays?\b.*\b(?:because\s+of|due\s+to|caused\s+by)\s+"
    r"(?:the\s+|a\s+)?([a-z]{4,})",
    re.I,
)
_THIS_MONTH = re.compile(r"\b(this|next|is|agle)\s+(?:month|mahine)\b", re.I)
_BARE_DAY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b(?!\s*(?:sem|year|convoc|week))", re.I)
_DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})\b|\b({_MONTH})\s+(\d{{1,2}})\b", re.I
)

_COLUMN = re.compile(r"\b(?:holidays?|occasion|festival)\b", re.I)
_LISTED = re.compile(
    rf"^\W*(?:\d{{1,2}}\W+)?(?P<name>[^\d]{{3,60}}?)\s*[\d./-]{{8,10}}\W+{WEEKDAY}\W*$", re.I
)
_DECLARED = re.compile(r"\b(?:holidays?|closed|closure)\b", re.I)
_UNCLEAR = re.compile(
    r"\b(?:working\s+day|instead|earlier|compensat\w*|chang\w*|modif\w*|cancel\w*|postpon\w*|"
    r"not\s+a\s+holiday|early\s+closure|from|until|till|except)\b",
    re.I,
)
_REFERENCE = re.compile(r"\b(?:ref\b|dated\b|copy\s+to)|/\s*\d+\s*/\s*20\d\d", re.I)
_NO_EXAMS = re.compile(r"\bno\s+exam(?:ination)?s?\b[^.]*", re.I)
_DAY_LIST = re.compile(
    rf"((?:\d{{1,2}}(?:st|nd|rd|th)?\s*(?:,|and|&)\s*)*\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\s+(\d{{4}})",
    re.I,
)


_WORKING = re.compile(r"\b(?:working|teaching|instruction\w*)\s+day\b", re.I)
_MADE_WORKING = re.compile(
    r"^\W*(?:\([^)]*\)\s*)?,?\s*(?:is|are|was|shall\s+be|will\s+be)\s+(?:also\s+)?(?:hereby\s+)?"
    r"(?:(?:declared|observed|treated|considered)\s+)?(?:as\s+)?(?:an?\s+)?(?:compensat\w+\s+)?"
    r"(?:working|teaching)\s+day\b",
    re.I,
)


def _made_working(day: dt.date, hits: Iterable[SearchHit]) -> Row | None:
    """The line of the newest notice that makes this day a working day: "25 August 2026
    (Tuesday) is declared as working day"."""
    for hit in sorted(hits, key=lambda h: h.document.doc_date or dt.date.min, reverse=True):
        lines = hit.chunk.content.splitlines()
        text = " ".join(lines)
        for f in find_dates(text):
            if f.day == day and _MADE_WORKING.match(text[f.end :]):
                line = next((x for x in lines if f.text in x and "working" in x.lower()), None)
                line = line or next((x for x in lines if f.text in x), None)
                if line:
                    return Row(hit, line, {}, "")
    return None


@dataclass(frozen=True)
class Asked:
    kind: str  # next | month | day | works
    first: dt.date
    last: dt.date
    exams: bool = False
    reason: str = ""  # "because of cyclones": only holidays of documents that say so
    yes_no: bool = False  # "is it a holiday?": the answer starts with Yes


@dataclass(frozen=True)
class Said:
    day: dt.date
    holiday: bool  # False: the text speaks about the day, but not plainly as a holiday
    name: str
    row: Row
    aside: bool = False  # a teaching day, a deadline: no word about a holiday


def _date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _month_end(day: dt.date) -> dt.date:
    return (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


def _coming(today: dt.date, day: int, month: int | None = None) -> dt.date | None:
    """The next 25th, or the next 3 November, from today on."""
    for i in range(13):
        year, m = divmod(today.month - 1 + i, 12)
        found = _date(today.year + year, m + 1, day)
        if found and found >= today and month in (None, found.month):
            return found
    return None


def _one_day(question: str, today: dt.date) -> dt.date | None:
    """The one day the question names; None: no day, or more than one."""
    if full := find_dates(question):
        return full[0].day if len(full) == 1 else None
    low = question.lower()
    days: list[dt.date | None] = []
    named = list(_DAY_MONTH.finditer(low))
    for m in named:
        name = (m[2] or m[3])[:3]
        month = next(i for i, x in enumerate(_MONTHS, 1) if x.startswith(name))
        days.append(_coming(today, int(m[1] or m[4]), month))
    if not named:
        days += [_coming(today, int(m[1])) for m in _BARE_DAY.finditer(low)]
    if re.search(r"\b(?:tomorrow|kal)\b", low):
        days.append(today + dt.timedelta(days=1))
    if re.search(r"\b(?:today|aaj)\b", low):
        days.append(today)
    for i, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b{name}\b", low):
            days.append(today + dt.timedelta(days=(i - today.weekday() - 1) % 7 + 1))
    return days[0] if len(days) == 1 else None


def asked_about(question: str, today: dt.date) -> Asked | None:
    if m := _REASON.search(question):
        return Asked("reason", dt.date.min, dt.date.max, reason=m[1].lower().removesuffix("s")[:6])
    if _PAST.search(question):
        return None
    if _NEXT.search(question):
        return Asked("next", today + dt.timedelta(days=1), dt.date.max)
    if _HOLIDAY.search(question) and (m := _THIS_MONTH.search(question)):
        first = today.replace(day=1)
        if m[1].lower() in ("next", "agle"):
            first = _month_end(today) + dt.timedelta(days=1)
        return Asked("month", first, _month_end(first))
    if _WORKING.search(question):  # D99
        day = _one_day(question, today) if _YES_NO.search(question) else None
        return Asked("works", day, day, yes_no=True) if day else None
    about_exams = bool(_EXAMS.search(question))
    if not _YES_NO.search(question) or not (
        about_exams or _HOLIDAY.search(question) or _OPEN.search(question)
    ):
        return None
    day = _one_day(question, today)
    if day is None:
        return None
    asks_holiday = bool(_HOLIDAY.search(question)) and not about_exams
    return Asked("day", day, day, about_exams, yes_no=asks_holiday)


def _nice(name: str) -> str:
    name = " ".join(name.split()).strip(" |.,:-")
    return (
        name.title().replace("'S", "'s").replace("\u2019S", "\u2019s") if name.isupper() else name
    )


def _from_line(row: Row, in_list: bool) -> list[Said]:
    """A row of a holiday table, or a line "1 BHOGI 14-01-2027 THURSDAY" of a holiday list."""
    printed = {f.day for f in find_dates(row.text)}
    if row.cells:
        column = next((v for k, v in row.cells.items() if _COLUMN.search(k)), "")
        if not column or SERIAL.match(column) or len(row.days) != 1:
            return []
        old = [Said(d, False, "", row) for d in printed - set(row.days)]
        return [Said(row.days[0], True, _nice(column), row), *old]
    listed = _LISTED.match(row.text) if in_list and len(printed) == 1 else None
    return [Said(printed.pop(), True, _nice(listed["name"]), row)] if listed else []


def _from_text(hit: SearchHit, used: set[str]) -> list[Said]:
    """ "03rd November 2026 (Tuesday) is declared a closed holiday", also over two lines."""
    lines = [x for x in hit.chunk.content.splitlines() if x not in used]
    text = " ".join(lines)
    out = []
    for part in re.split(r"(?<=[.?!])\s+(?=[A-Z])|\b(?=(?:Sub|Ref)\s*:)", text):
        if _REFERENCE.search(part) or not (_DECLARED.search(part) or _UNCLEAR.search(part)):
            continue
        days = {f.day for f in find_dates(part)}
        plain = len(days) == 1 and _DECLARED.search(part) and not _UNCLEAR.search(part)
        for f in find_dates(part):
            line = next((x for x in lines if f.text in x), None)
            if line is not None:
                aside = not _DECLARED.search(part)
                out.append(Said(f.day, bool(plain), "", Row(hit, line, {}, ""), aside))
    return out


def statements(hits: Iterable[SearchHit]) -> list[Said]:
    out: list[Said] = []
    for hit in hits:
        in_list = bool(_DECLARED.search(f"{hit.document.title} {hit.chunk.section or ''}"))
        found = [(r, _from_line(r, in_list)) for r in rows_of([hit])]
        out += [x for _, said in found for x in said]
        table = {r.text for r, said in found if said or r.cells}
        out += _from_text(hit, table)
    return out


def _issued(said: Said) -> dt.date:
    return said.row.hit.document.doc_date or dt.date.min


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())[:6]


def holidays(found: Sequence[Said]) -> dict[dt.date, list[Said] | None]:
    """For each day the statements that make it a holiday; None: not plain."""
    out: dict[dt.date, list[Said] | None] = {}
    for day in sorted({x.day for x in found}):
        about = [x for x in found if x.day == day]
        if all(x.aside for x in about):
            continue
        newest = max(map(_issued, about))
        plain = all(x.holiday for x in about if _issued(x) == newest)
        # a newer list gives the same holiday another day of that season
        names = {_key(x.name) for x in about if x.name and x.holiday}
        moved = any(
            _key(x.name) in names and x.day != day and _issued(x) > newest
            and abs((x.day - day).days) <= 45
            for x in found if x.holiday and x.name
        )  # fmt: skip
        good = sorted((x for x in about if x.holiday), key=_issued, reverse=True)
        out[day] = good if plain and good and not moved else None
    return out


def _shown(day: dt.date) -> str:
    return f"{day.day} {day:%B %Y} ({day:%A})"


def _rows(said: Sequence[Said]) -> tuple[Row, ...]:
    """At most two documents as proof."""
    return tuple({x.row.hit.document.id: x.row for x in reversed(said)}.values())[::-1][:2]


def _name(said: Sequence[Said]) -> str:
    return next((x.name for x in said if x.name), "")


def no_exams(day: dt.date, hits: Iterable[SearchHit]) -> Row | None:
    """The line that says "No examinations will be held on 14, 15 and 16 January 2027"."""
    for hit in hits:
        text = " ".join(hit.chunk.content.split("\n"))
        for m in _NO_EXAMS.finditer(text):
            for days in _DAY_LIST.finditer(m[0]):
                month = next(
                    i for i, x in enumerate(_MONTHS, 1) if x.startswith(days[2].lower()[:3])
                )
                listed = {_date(int(days[3]), month, int(n)) for n in re.findall(r"\d+", days[1])}
                line = next((x for x in hit.chunk.content.splitlines() if m[0][:20] in x), None)
                if day in listed and line:
                    return Row(hit, line, {}, "")
    return None


def day_plan(asked: Asked, hits: Sequence[SearchHit]) -> Plan | None:
    if asked.reason:
        hits = [h for h in hits if asked.reason in f"{h.document.title} {h.chunk.content}".lower()]
    if asked.kind == "works":
        row = _made_working(asked.first, hits)
        if row is not None:
            text = f"Yes, {_shown(asked.first)} was declared a working day"
            return Plan("day", [Fact("", text, (row,), True)])
        said = holidays(statements(hits)).get(asked.first)
        if not said:
            return None
        text = f"No, {_shown(asked.first)} is a holiday"
        return Plan("day", [Fact("", text + (f": {_name(said)}" if _name(said) else ""),
                                 _rows(said), True)])  # fmt: skip
    days = holidays(statements(hits))
    inside = {d: s for d, s in days.items() if asked.first <= d <= asked.last}
    if asked.kind == "day":
        said = inside.get(asked.first)
        none = no_exams(asked.first, hits) if asked.exams else None
        if not said and none is None:
            return None  # "not in the list" does not prove that the college is open
        facts = []
        if none is not None:
            text = f"No, no examinations will be held on {_shown(asked.first)}"
            facts.append(Fact("", text, (none,), True))
        if said:
            name = _name(said)
            text = f"{'Yes, ' if asked.yes_no else ''}{_shown(asked.first)} is a holiday"
            facts.append(Fact("", text + (f": {name}" if name else ""), _rows(said), True))
        return Plan("day", facts)
    if not inside or (asked.kind != "next" and None in inside.values()):
        return None
    if asked.kind == "next":
        day = min(inside)
        if not (said := inside[day]):
            return None
        name = _name(said)
        text = f"The next holiday is {name + ', ' if name else ''}{_shown(day)}"
        return Plan("day", [Fact("", text, _rows(said), True)])
    if asked.kind == "reason":
        facts = [
            Fact("", f"{_shown(d)}: {s[0].row.hit.document.title}", _rows(s), True)
            for d, s in inside.items()
            if s and not s[0].name  # declared by a notice, not a yearly festival
        ]
        return Plan("day", facts, lead=f"Declared holidays ({len(facts)}):") if facts else None
    facts = [
        Fact("", f"{_name(s) or 'Declared holiday'}: {_shown(d)}", _rows(s), True)
        for d, s in inside.items()
        if s
    ]
    return Plan("day", facts, lead=f"Holidays in {asked.first:%B %Y}:")


async def read_days(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    today: dt.date,
    asker: profiles.Profile,
    *,
    preview_drafts: bool = False,
) -> Plan | None:
    """None: no question about a day, or the documents are not plain about it."""
    asked = asked_about(question, today)
    if asked is None:
        return None
    rows = await session.execute(
        select(Chunk, Document)
        .join(Document, Document.id == Chunk.document_id)
        .where(
            Chunk.workspace_id == viewer.workspace_id,
            document_filter(viewer, preview_drafts=preview_drafts),
            Chunk.content.op("~*")(r"holiday|festival|clos(ed|ure)|working day|no exam")
            | Document.title.ilike("%holiday%"),
        )
        .order_by(Document.doc_date.desc().nulls_last(), Document.id, Chunk.chunk_index)
        .limit(MAX_PIECES)
    )
    hits = [
        SearchHit(chunk, document, 0.0, None, None, None)
        for chunk, document in rows
        if profiles.fit(profiles.applies_of(document.applies_to), asker) != "other"
    ]
    return day_plan(asked, hits)
