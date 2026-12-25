"""For whom a table row holds (DECISIONS D95).

"Last date (For 8th Semester B.Tech. Students): 28 January" and "Last date (Except 8th Semester
B.Tech. Students): 11 February" are one rule with an exception. Compared word by word both rows
fit "an 8th semester student" equally well, and "Except" said nothing. So the limit of a row is
read as a condition, and compared with the group the question is about:

- a row that does not hold for this group is no answer;
- a row made for exactly this group stands above the general row of the same thing;
- when the question names no group, all rows of the rule are shown, each with its own limit.

Degrees and semester numbers are general words; no college, date or course is known here."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.services.rows import Row

_WORD_NUMBER = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10,
}  # fmt: skip
_ROMAN = {
    "i": 1,
    "ii": 2,
    "iii": 3,
    "iv": 4,
    "v": 5,
    "vi": 6,
    "vii": 7,
    "viii": 8,
    "ix": 9,
    "x": 10,
}
_ORDINAL = rf"(?:\d{{1,2}}\s*(?:st|nd|rd|th)|{'|'.join(_WORD_NUMBER)}|VIII|VII|VI|IV|IX|III|II)"
_LEVEL = re.compile(
    rf"\b(?P<n>{_ORDINAL})[\s\-]*(?P<kind>sem(?:ester)?s?|years?)\b"
    r"|\b(?P<kind2>sem(?:ester)?|year)[\s\-]*(?P<n2>\d{1,2})\b(?!\s*[./-]?\d)",
    re.I,
)
_DEGREE = re.compile(
    # "March" is a month, not an M.Arch (D96)
    r"\b(?!march\b)(?:(?:B|M)\.?\s?(?:Tech|Sc|Com|Arch|Pharm|Des|Ed|BA|CA)|(?:BBA|MBA|BCA|MCA|LLB|LLM|BA|MA)"
    r"|Ph\.?\s?D)\b\.?",
    re.I,
)
_WHO = (
    r"(?:students?|candidates?|scholars?|learners?|batch(?:es)?|programmes?|programs?|"
    r"semesters?|years?)"
)
_EXCEPT = re.compile(
    r"\b(?:except(?:ing)?|excluding|other\s+than|apart\s+from|not\s+for)\s+(?:for\s+)?(?P<who>[^()]+)",
    re.I,
)
_ONLY = re.compile(rf"\bfor\s+(?P<who>[^()]*?\b{_WHO}\b[^()]*)", re.I)
# "not in the 8th semester", "other than 8th semester": the group the asker is NOT in
_NOT_IN = re.compile(
    r"\b(?:not|except|excluding|other\s+than|apart\s+from|isn.?t|aren.?t)\b(?:\W+\w+){0,4}?\W*$",
    re.I,
)
_OTHERS = re.compile(rf"\b(?:other|remaining|rest\s+of\s+the)\s+(?:[\w.]+\s+){{0,2}}{_WHO}\b", re.I)


@dataclass(frozen=True)
class Group:
    levels: frozenset[tuple[str, int]] = frozenset()  # {("sem", 8)}
    not_levels: frozenset[tuple[str, int]] = frozenset()
    degrees: frozenset[str] = frozenset()  # {"btech"}
    others: bool = False  # "the other students"

    def __bool__(self) -> bool:
        return bool(self.levels or self.not_levels or self.degrees or self.others)


@dataclass(frozen=True)
class Condition:
    who: Group
    excluded: bool  # "Except 8th semester students"


def _level(m: re.Match) -> tuple[str, int]:
    raw = re.sub(r"\s", "", m["n"] or m["n2"]).lower()
    number = _WORD_NUMBER.get(raw) or _ROMAN.get(raw) or int(re.match(r"\d+", raw)[0])
    return ("sem" if (m["kind"] or m["kind2"]).lower().startswith("sem") else "year", number)


def group_in(text: str) -> Group:
    inside, outside = set(), set()
    for m in _LEVEL.finditer(text):
        (outside if _NOT_IN.search(text[: m.start()]) else inside).add(_level(m))
    degrees = {re.sub(r"[^a-z]", "", m[0].lower()) for m in _DEGREE.finditer(text)}
    return Group(
        frozenset(inside), frozenset(outside), frozenset(degrees), bool(_OTHERS.search(text))
    )


def _limit(name: str) -> tuple[re.Match, Condition] | None:
    for pattern, excluded in ((_EXCEPT, True), (_ONLY, False)):
        for m in pattern.finditer(name):
            if who := group_in(m["who"]):
                return m, Condition(who, excluded)
    return None


def condition_of(name: str) -> Condition | None:
    """What limits a row to some students; None for "Winter Break for Students"."""
    found = _limit(name)
    return found[1] if found else None


def base_name(name: str) -> str:
    """The name without its limit: the same for the rule and for its exception."""
    found = _limit(name)
    if not found:
        return name
    m = found[0]
    rest = f"{name[: m.start()]} {name[m.end() :]}"
    return " ".join(rest.replace("(", " ").replace(")", " ").split())


def _in_group(asker: Group, who: Group) -> bool | None:
    """Is the asker one of them? None: the question does not say enough."""
    if asker.others or asker.not_levels & who.levels:
        return False
    if asker.degrees and who.degrees and not asker.degrees & who.degrees:
        return False
    if not who.levels:
        return True if asker.degrees & who.degrees else None
    if asker.levels & who.levels:
        return True
    unsure = False
    for kind, n in asker.levels:
        for other, m in who.levels:
            year, sem = (n, m) if kind == "year" else (m, n)
            unsure |= kind != other and sem in (2 * year - 1, 2 * year)  # "4th year": 7 or 8
    return None if unsure or not asker.levels else False


def holds(condition: Condition, asker: Group) -> bool | None:
    if not asker:
        return None
    inside = _in_group(asker, condition.who)
    return inside if inside is None or not condition.excluded else not inside


_EVERYONE_ELSE = re.compile(
    r"\b(?:and|or|with|versus|vs\.?|than)\s+(?:for\s+|that\s+of\s+)?(?:all\s+|the\s+)*"
    r"(?:others?|remaining|rest|everyone\s+else|non[\s-]?\d)\b",
    re.I,
)
Words = Callable[[str], frozenset[str]]


def rows_for_asker(question: str, rows: Sequence[Row], words_of: Words) -> list[Row]:
    """Without the rows that are for other students, and without a general row where the
    document has a row for exactly this student."""
    limits = {id(r): c for r in rows if r.cells and (c := condition_of(r.name))}
    if _EVERYONE_ELSE.search(question):
        return list(rows)  # D96: "for the 8th semester and for all others": both rules
    asker = group_in(question)
    if not limits or not asker:
        return list(rows)
    answer = {key: holds(c, asker) for key, c in limits.items()}
    own = [r for r in rows if answer.get(id(r)) and not limits[id(r)].excluded]

    def replaced(row: Row) -> bool:
        return id(row) not in limits and any(
            words_of(row.name) == words_of(base_name(o.name))
            and row.hit.document.id == o.hit.document.id
            # the 8th semester is always an even one: its row also stands above the odd table
            and (
                row.semester == o.semester
                or any(kind == "sem" for kind, _ in limits[id(o)].who.levels)
            )
            for o in own
        )

    # the 6th semester is an even one: the dates of the odd semester are for others
    turn = {("odd", "even")[n % 2 == 0] for kind, n in asker.levels if kind == "sem"}
    named = re.search(r"\b(?:odd|even)\b", question, re.I)
    if named or len(turn) != 1 or not any(r.semester in turn for r in rows):
        turn = set()
    return [
        r
        for r in rows
        if answer.get(id(r)) is not False
        and not (r.cells and replaced(r))
        and not (turn and r.semester and r.semester not in turn)
    ]


def with_exceptions(row: Row, rows: Sequence[Row], words_of: Words) -> list[Row]:
    """The row and the others of the same rule: "For the 8th semester", "Except the 8th"."""
    base = words_of(base_name(row.name))
    same = [
        r
        for r in rows
        if r.cells and r.days and r.table == row.table
        and words_of(base_name(r.name)) == base and (r == row or condition_of(r.name))
    ]  # fmt: skip
    return same if len(same) > 1 and condition_of(same[-1].name) else [row]


def one_of_each_rule(rows: Sequence[Row], words_of: Words) -> list[Row]:
    seen, out = set(), []
    for r in rows:
        key = (r.table, words_of(base_name(r.name))) if r.cells and condition_of(r.name) else None
        if key is None or key not in seen:
            out.append(r)
        seen.add(key)
    return out


_NO_NAMES = re.compile(r"\?P<\w+>")
_GROUP_WORD = (
    rf"(?:{_NO_NAMES.sub('?:', _LEVEL.pattern)}|{_DEGREE.pattern}|(?:{_WHO}|other|remaining|rest|"
    r"all|any|the|a|an|who|that|is|are|am|not|in|of|from|studying|than|course)\b)"
)
_AFTER = re.compile(
    rf"\b(?:for|of|by|except|excluding|other\s+than|apart\s+from)\s+(?:{_GROUP_WORD}[\s,]*)+", re.I
)
_FIRST = re.compile(
    r"^\W*(?:if|for|as|since|suppose|when|i\s+am|i.?m|we\s+are|my|a|the)\b(?:[^,.?]|\.(?=\w))*[,.]\s+",
    re.I,
)


def without_group(question: str) -> str:
    """ "If a student is in the 8th semester B.Tech programme, what is the last date for X?" ->
    "what is the last date for X?": for whom, not one more thing to look up."""
    first = _FIRST.match(question)
    if first and group_in(first[0]) and re.search(r"\w", question[first.end() :]):
        question = question[first.end() :]
    question = _AFTER.sub(lambda m: " " if group_in(m[0]) else m[0], question)
    question = _DEGREE.sub(" ", _LEVEL.sub(" ", question))
    return " ".join(question.split())
