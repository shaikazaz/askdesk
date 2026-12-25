"""Does the cited record support what a sentence says about a date? (DECISIONS D89)

"It was first set for 12 November 2026 [S1]" was accepted as the date of one subject's exam:
S1 was a grid of working days, with a 12 in its November column. The number check only asks
"does this date stand in the cited source?". This check asks what the date stands there FOR:

1. The record: the table row, or the text line, of the cited source that prints the date. In a
   grid ("November-26: 5, 12, 19") the day must stand in the column of its month.
2. The named subject: "Database Management System" in the question, or what stands beside its
   "exam" ("physics exam", "exam of operating systems"). A sentence that says this name needs a
   record that has at least half of its words: in the row, its table title, the section or the
   document title. "It was first set for ..." is about the sentence before it, or, when that one
   is gone, about the question.
3. A grid dates only what its title is about, and every sentence must share a word with the
   record: "the canteen opens on ..." has none in common with a row about exams.
4. A clock time must stand in the same record or in the text around the table.

Only words the documents and the question have are compared; no subject, college or date is
named here. It only ever removes a claim: it never adds or changes one."""

import re
from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher

from app.services.context import Source
from app.services.datecheck import find_dates
from app.services.plan import words_of
from app.services.rows import WEEKDAY, cells_of

DayMonth = tuple[int, int]

_MARKER = re.compile(r"\[S\d+\]")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = re.compile(
    r"(?<![a-z])(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?![a-z])",
    re.I,
)
_NUMBER = re.compile(r"(?<![\d.:])\d{1,2}(?![\d:])")
_TIME = re.compile(
    r"(?<![\d.])(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)|\b(\d{1,2}):(\d{2})\b", re.I
)
# "It was first set for", "This is on": the subject stands in another sentence
_POINTS_BACK = re.compile(r"^\W*(?:it|this|that|they|these|those|he|she|both)\b", re.I)
# for whom, which kind or which paper, not what: a record for everyone answers one branch
_NOT_A_NAME = words_of(
    """
    exam class start end submit publish register timetable holiday fill midterm endterm mid
    end  term theory practical lab internal external regular arrear arrears arrer
    supplementary final  mark marks grade result results course courses paper event meeting
    academic calendar circular  notice notification document policy schedule first second
    third fourth student students staff  faculty university college branch section batch
    programme program btech mtech tech bba mba bca  mca phd bsc msc com cse ece eee mech civil
    me ug pg time date today tomorrow yesterday next  last latest revised amended current new
    old original other same total long many start my our  upcoming coming entire whole only
    official when will are the monday tuesday wednesday thursday  friday saturday sunday
    attend fail miss write exact right about ay
    """
) | {"term"}  # of "end-term"
# "Database Management System", also "Governing Body of the College"
_TITLE_CASE = re.compile(r"\b[A-Z][\w'\u2019-]*(?:\s+(?:(?:of|and|the|&)\s+)*[A-Z][\w'\u2019-]*)+")
_ACRONYM = re.compile(r"\b[A-Z]{3,6}\b")
_EXAM = r"(?:exam(?:ination)?s?|tests?|papers?|viva)"
_EXAM_OF = re.compile(
    rf"\b{_EXAM}\s+(?:date\w*\s+|time\w*\s+|schedule\s+)?(?:for|of|in|on)\s+(?:the\s+)?"
    r"((?:[A-Za-z][\w-]*\s*){1,4})",
    re.I,
)
_BEFORE_EXAM = re.compile(rf"((?:\b[A-Za-z][\w-]*\s+){{1,4}}){_EXAM}\b", re.I)
_STOPS = re.compile(
    r"\b(?:for|of|in|on|at|by|to|from|with|is|are|was|were|do|does|did|the|a|an|my|our|and|or|"
    r"when|what|which|give|me|tell|show|list|please|will|can|i|have|have|has|between|during|after|"
    r"before|start|end|both|all|each|exact|run|held|conducted|scheduled|dont|don.t|not|no|confuse|"
    r"mix|about|any|there|know|want|need|see|compare|get|find|say|write|attend|pass|fail|miss|"
    r"take|taking|sit|appear|clear|prepare|how|many|long|if|this|that|these|those|it|its)\b",
    re.I,
)
_LAYOUT = re.compile(rf"\b{WEEKDAY}\b|\b\d[\d.,:/\-]*(?:st|nd|rd|th)?\b", re.I)
_LIST_MARK = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")


def _words(text: str) -> frozenset[str]:
    return words_of(_MONTH.sub(" ", _LAYOUT.sub(" ", _MARKER.sub(" ", text))))


def _long_words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[^\W\d_]{5,}", text)}


def _initials_have(short: str, text: str) -> bool:
    """ "dbms" in "Database Management Systems": its letters, in order, start with the initials
    of words that stand together."""
    names = re.findall(r"[A-Za-z]+", text)
    for at, name in enumerate(names):
        if name[0].lower() != short[0]:
            continue
        for size in range(2, len(short) + 1):
            group = [n.lower() for n in names[at : at + size]]
            if len(group) == size and _spelled(short, group):
                return True
    return False


def _spelled(short: str, group: Sequence[str]) -> bool:
    """Every word of the group gives its first letter, and maybe a later one."""
    if not group:
        return not short
    if not short or group[0][0] != short[0]:
        return False
    if _spelled(short[1:], group[1:]):
        return True
    return len(short) > 1 and short[1] in group[0][1:] and _spelled(short[2:], group[1:])


def _says(word: str, about: str, words: Iterable[str]) -> bool:
    """Is the word of the question in this record: as it is, as its beginning, as a short name,
    or in another spelling ("Diwali", "Deepavali")?"""
    if word in words or any(min(len(word), len(w)) >= 4 and _same_start(word, w) for w in words):
        return True
    if 2 <= len(word) <= 6 and _initials_have(word, about):
        return True
    return len(word) >= 5 and any(
        w[0] == word[0] and SequenceMatcher(None, word, w[: len(word) + 3]).ratio() >= 0.6
        for w in _long_words(about)
    )


says_word, initials_have = _says, _initials_have


def _same_start(a: str, b: str) -> bool:
    return a.startswith(b) or b.startswith(a)


def _month_of(text: str) -> set[int]:
    return {_MONTHS.index(m[0][:3].lower()) + 1 for m in _MONTH.finditer(text)}


def _full_dates(text: str) -> set[DayMonth]:
    from app.services.grounding import day_months  # the same reading as the number check

    return {(f.day.day, f.day.month) for f in find_dates(text)} | day_months(text)


def _apart(line: str, day: int, month: int, above: str) -> bool:
    """The month and the day printed apart: "November-26: 5, 12" (a column of the month), or
    "Month: November, Date: 12", or a day in a row under the title "November 2026"."""
    cells = cells_of(line)
    if not cells:
        return month in _month_of(line) and day in map(int, _NUMBER.findall(line))
    columns = [k for k in cells if _month_of(k)]
    if columns:
        return any(
            month in _month_of(k) and day in map(int, _NUMBER.findall(cells[k])) for k in columns
        )
    values = " ".join(cells.values())
    named = _month_of(values) or _month_of(above)
    return month in named and day in map(int, _NUMBER.findall(values))


def records_of(source: Source, day_month: DayMonth) -> list[tuple[str, str]]:
    """[(the row or line that prints this date, the titles it stands under)]."""
    day, month = day_month
    whole = bool(_full_dates(source.content))
    out, title = [], ""
    for line in source.content.splitlines():
        if not line.strip():
            continue
        above = f"{source.title} {source.section or ''} {title}"
        if day_month in _full_dates(line) or (
            not whole and _apart(line, day, month, f"{source.section or ''} {title}")
        ):
            out.append((line, above))
        elif not cells_of(line) and len(line) <= 100:
            title = line
    return out


def _is_grid(line: str) -> bool:
    """A row of numbers under months or weekdays: it dates nothing but its own title."""
    cells = cells_of(line)
    return bool(cells) and any(_month_of(k) for k in cells)


def _about(line: str, above: str, source: Source) -> str:
    """What the record is about. A text line belongs to its whole piece ("Subject: DBMS" on one
    line, the date on the next); a table row only to itself and its titles."""
    return f"{above} {line}" if cells_of(line) else f"{above} {source.content}"


def named_in(question: str) -> tuple[frozenset[str], frozenset[str]]:
    """(the words of a name written as one, the words that stand beside "exam") in the
    question, without for whom and which kind of exam. The second ones may be no name at all
    ("the actual exam dates"): they count when the answer says them too."""
    text = _MONTH.sub(" ", question)
    names = [m[0] for m in _TITLE_CASE.finditer(text)] + _ACRONYM.findall(text)
    # "exam of operating systems for both semesters": up to the next small word
    beside = [_STOPS.split(m[1])[0] for m in _EXAM_OF.finditer(text)]
    beside += [_STOPS.split(m[1])[-1] for m in _BEFORE_EXAM.finditer(text)]
    return _words(" ".join(names)) - _NOT_A_NAME, _words(" ".join(beside)) - _NOT_A_NAME


def names_of_one(names: frozenset[str], thing: str, things: Iterable[str]) -> frozenset[str]:
    """D96: "When is the Bottle Workshop, and when is the Glass Fair?": the row of the one need
    not carry the name of the other."""
    return names - (_words(" ".join(t for t in things if t != thing)) - _words(thing))


def _fits(claim: str, question: str, name: frozenset[str], line: str, about: str) -> bool:
    words, own = _words(about), _words(claim)
    said = name & own
    if name and any(2 <= len(w) <= 6 and _initials_have(w, question) for w in own - _NOT_A_NAME):
        said = name  # "the DBMS exam" for "the exam of Database Management System"
    if said and 2 * sum(_says(w, about, words) for w in said) < len(said):
        return False
    if _is_grid(line):
        return bool(own & words)
    return not own or any(_says(w, about, words) for w in own)


def _times(text: str) -> set[tuple[int, int]]:
    out = set()
    for m in _TIME.finditer(text):
        hour, minute = int(m[1] or m[4]), int(m[2] or m[5] or 0)
        if (m[3] or "").lower().startswith("p") and hour < 12:
            hour += 12
        out.add((hour % 12, minute))  # "02:00 pm" and "14:00" are one time
    return out


def unproved_dates(
    unit: str,
    cited: Sequence[Source],
    said: Iterable[DayMonth],
    question: str,
    stated: str = "",
    grids_only: bool = False,
) -> set[DayMonth]:
    """The dates of the unit that stand in a cited source, but in no record that is about what
    the unit says. Dates that stand in no source are left to the number check. grids_only
    (D90): after the AI verifier has judged the meaning, only the dates read out of a grid are
    compared: "teacher rating" and "end-term feedback" share no word and are the same thing."""
    asked_days, (written, beside) = _full_dates(question), named_in(question)
    out: set[DayMonth] = set()
    lines = [x for x in unit.splitlines() if x.strip()]
    intro = "" if not lines or _LIST_MARK.match(lines[0]) else lines[0]
    before = [x for x in stated.splitlines() if x.strip()]
    for at, line in enumerate(lines):
        dates = _full_dates(_MARKER.sub("", line)) & set(said)
        if not dates or not question:
            continue
        bare = _LIST_MARK.sub("", line)
        if _POINTS_BACK.match(bare) or not _words(line):
            # about the sentence before it, or, when that one is gone, about the question
            claims = [f"{intro} {before[-1]}"] if before else [question]
            if _words(line) - _NOT_A_NAME:  # "These are the holidays Holi, Ugadi, ..."
                claims.append(line)
        elif at or _LIST_MARK.match(line):  # "- Start: 5 June" says less than what is above it
            claims = [f"{x} {line}" for x in (intro, *lines[max(0, at - 1) : at], question)]
        else:
            claims = [line]
        name = written | (beside if question in claims else beside & _words(f"{intro} {line}"))
        times = _times(line)
        for day_month in dates:
            found = [
                (record, _about(record, above, s), s)
                for s in cited
                if s.kind != "catalog"
                for record, above in records_of(s, day_month)
            ]
            if not found or (grids_only and not all(_is_grid(r) for r, _, _ in found)):
                continue
            good = [
                (record, s)
                for record, about, s in found
                if any(_fits(c, question, name, record, about) for c in claims)
            ]
            if not good and day_month in asked_days and not name & _words(claims[0]):
                continue  # "Is 12 November a working day?": the student named the date
            if not good or (times and not any(_timed(times, r, s) for r, s in good)):
                out.add(day_month)
    return out


def _timed(times: set[tuple[int, int]], record: str, source: Source) -> bool:
    """The clock times stand in the record itself, or in the text around the table ("All exams:
    10.00 am to 1.00 pm"), never only in the row of something else."""
    texts = [record, *(x for x in source.content.splitlines() if not cells_of(x))]
    there = set().union(*map(_times, texts))
    elsewhere = _times(source.content) - there
    return not times & elsewhere
