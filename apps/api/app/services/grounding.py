"""Cheap grounding check on a finished answer (SPEC E2, E3; owner's rule D, 2026-12-16).

1. Markers written after the full stop ("75%. [S1]") are moved before it ("75% [S1].") so
   each marker belongs to its sentence.
2. The answer is split into units: sentences, or a whole list (with its "... used for:"
   line), so one citation at the end of a list covers the list. After a line ending in ":",
   plain lines without a list mark also belong to the list, up to the first one with [S#].
3. A unit without a valid [S#] is dropped (E2: cite after every sentence), except: the
   citation of a paragraph's last sentence covers the earlier sentences of that paragraph
   (owner, 2026-12-16, Q8: the dropped first sentence was the actual answer). Their numbers
   are checked against that source, and the cover only counts if the last sentence is kept,
   so a kept sentence is never left without a marker after it.
4. Every number in a unit (days, years, amounts, percentages) must appear in the text or
   label of a source that unit cites; otherwise the unit is dropped. The label counts, so
   "changed by Circular 10 dated 18 Nov 2026" is grounded by "[S2] ... Circular 10 ·
   2026-11-18".
5. Wording check (owner's Q2, 2026-12-16): a unit with one citation whose words are clearly
   from another source gets that source's marker. Q2: the model wrote "one week post the
   event [S1]"; [S1] (page 2) says "at least a week in advance ... Post the event", [S2]
   (page 4) says "latest by one week post the event". Measure: the longest run of words the
   unit shares with a source. It moves only if another single source shares at least
   MIN_SHARED_RUN words in a row, covering MIN_QUOTED_SHARE of the unit's words (the unit is
   really quoted from it), and MOVE_MARGIN more than the cited one (ties: no move). The
   number check then runs against the new source. (Groq's Q2 paraphrase shared only the
   generic "within one week after" with the Attendance Policy: 4 of 12 words, no move.)
6. Whole dates (9C C4): a day with a month in the unit ("3 December", "December 3",
   "03.12.2026") must be a day + month the cited source has too, so "3 December" is not
   grounded by "03.11.2026" just because 3 appears somewhere. A source that prints the day
   and the month apart (a calendar table row) still counts when it names that month and
   has that day number.
7. The document's own date (in the label) grounds a number only in a sentence that says
   "dated" or "issued" (9C C4): an issue date is not an event date. Numbers in the title
   ("Circular 10", "AY 2025-26") and the page always count.
8. Day counts (D80): "16 days" next to "4 to 19 January 2027" is accepted when code counts the
   same and both dates are in the cited source; a wrong count is not, even if its number is
   printed somewhere else in the source (services/durations.py).
9. Lists (D80): when a whole list fails, each item is checked on its own; only the bad items
   go. One wrong number used to delete a list of six right dates.
10. Tables (D80): a Markdown table is read as a list, one item per row, before the checks
   (each table line used to need its own citation, so the header and rows were dropped).
11. Sums (D81): a calculation with commas, decimals or currency is checked by code
   (services/calculations.py); "3 years" is grounded by "three years" and "4.2 million" by
   "4,200,000"; a decimal ("9.1") must be a number of the source, not two of its digits.
12. What a date stands for (D89, services/claims.py): the row or line that prints it must be
   about what the sentence says. "12" in the November column of a working-day table is no
   exam date.
If no unit is left, the caller turns the answer into "not found".
"""

import datetime as dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise

from app.services.calculations import (
    checked_sums,
    implied_sums,
    number_words,
    unknown_decimals,
    values_in,
)
from app.services.claims import records_of, unproved_dates
from app.services.context import Source
from app.services.datecheck import find_dates
from app.services.durations import checked_day_counts, wrong_day_counts
from app.services.record_check import record_problems
from app.services.rows import semester_of

_MARKER = re.compile(r"\[S(\d+)\]")
_MARKERS_AFTER_STOP = re.compile(r"([.!?])((?:\s*\[S\d+\])+)")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'*" + "\u201c\u2018" + "])")
# "B.", "B.Sc.", "Dr." at the end of a piece: an abbreviation, not the end of a sentence.
_ABBREVIATION_END = re.compile(
    r"(?:\b[A-Z](?:\.[A-Za-z]{1,3})*|\b(?:Dr|Mr|Mrs|Ms|Prof|No|Nos|Rs|St|Sr|Jr|vs|approx))\.$"
)
# "- x", "1. x", "2) x", "a. x", "b) x" (lowercase only: "B. Tech ..." is not a list item)
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)]|[a-z][.)])\s+")
_NUMBER = re.compile(r"\d+")
_WORD = re.compile(r"[^\W_]+")
MIN_SHARED_RUN = 4  # words in a row the better source must share with the sentence
MIN_QUOTED_SHARE = 0.6  # ... covering this share of the sentence's words
MOVE_MARGIN = 2  # ... and this many more than the cited source
_THOUSANDS = re.compile(r"(?<=\d),(?=\d)")
_MONTH_NUMBER = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MONTH_WORD = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_ORDINAL = r"(?:st|nd|rd|th)?"
# "3 December", "3rd of Dec", "3-5 November" / "3 to 5 November" (both days)
_DAY_MONTH = re.compile(
    rf"(?<![\d])(\d{{1,2}}){_ORDINAL}(?:\s*(?:-|\u2013|to|and|&)\s*(\d{{1,2}}){_ORDINAL})?"
    rf"(?:\s+(?:of\s+)?|[-/])\s*{_MONTH_WORD}(?![a-z])",
    re.I,
)
# "December 3", "Dec. 3rd", "November 3-5"
_MONTH_DAY = re.compile(
    rf"(?<![a-z]){_MONTH_WORD}\s+(\d{{1,2}}){_ORDINAL}(?:\s*(?:-|\u2013|to)\s*(\d{{1,2}}){_ORDINAL})?"
    r"(?![\d])",
    re.I,
)
# "dated 18 Nov 2026", or (D80) a document's name with its date: "Circular 15 (11 Dec 2026)"
_DATED = re.compile(
    r"\b(?:dated|issued|dt\.)"
    r"|\b(?:circular|calendar|notification|notice|order|memo|policy|guidelines|corrigendum)\b"
    r"[^()\n;:]{0,40}\(\s*"
    rf"(?:\d{{1,2}}{_ORDINAL}\s+{_MONTH_WORD}\.?,?\s+\d{{4}}|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{4}})\s*\)",
    re.I,
)


@dataclass(frozen=True)
class Grounded:
    text: str
    kept: int
    dropped_uncited: int = 0
    dropped_ungrounded: int = 0
    unsupported_numbers: list[int] = field(default_factory=list)
    moved_citations: int = 0
    # D80: what was removed and why, for the staff debug view only (never logged or saved)
    dropped: list[dict] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.dropped_uncited or self.dropped_ungrounded or self.moved_citations)


_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


_HEADING = re.compile(r"^\s*(?:#{1,6}\s+[^.!?]+|\*\*[^*.!?]+\*\*\s*:?|[^.!?]+:)\s*$")
HEADING_WORDS = 12


def _is_heading(units: list[str]) -> bool:
    """D80: "**Even Semester (AY 2026-27)**" on its own line: a label, not a claim."""
    return (
        len(units) == 1
        and bool(_HEADING.match(units[0]))
        and len(units[0].split()) <= (HEADING_WORDS)
    )


_NO_CLAIM = {"source", "sources", "ref", "reference", "references", "see", "from", "answer", "s"}
_NO_CLAIM |= {"yes", "no"}
_ECHO = re.compile(r"\bS\.?\s?\d+\b", re.I)  # "S.1 [S1]": the marker said twice


def _only_markers(line: str) -> bool:
    """ "Source: [S1]", "Sources: [S1][S2]", "[S1]": a line that is just a citation. A bare
    "Yes [S1]" gives no reason either. "75% [S1]" is a whole answer (D93: it was deleted)."""
    return bool(_MARKER.search(line)) and set(_words(_ECHO.sub(" ", line))) <= _NO_CLAIM


def tables_to_lists(text: str) -> str:
    """D80: "| Regular | 4 Jan | 19 Jan |" -> "- Regular: Start: 4 Jan, End: 19 Jan". The chat
    shows no Markdown tables, and a row carries its own facts, so it is checked as an item. A
    citation line right under the table ("Source: [S1]") goes to every row without its own."""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        is_table = (
            _TABLE_LINE.match(lines[i])
            and i + 1 < len(lines)
            and _TABLE_RULE.match(lines[i + 1])
            and "-" in lines[i + 1]
        )
        if not is_table:
            out.append(lines[i])
            i += 1
            continue
        header = _cells(lines[i])
        i += 2
        rows = []
        while i < len(lines) and _TABLE_LINE.match(lines[i]):
            rows.append(_cells(lines[i]))
            i += 1
        after = i
        while after < len(lines) and not lines[after].strip():
            after += 1
        below = ""
        if after < len(lines) and _only_markers(lines[after]):
            below = " " + " ".join(f"[S{n}]" for n in _MARKER.findall(lines[after]))
            i = after + 1
        if out and out[-1].strip():
            out.append("")
        for row in rows:
            facts = [
                f"{header[n]}: {cell}" if n < len(header) and header[n] else cell
                for n, cell in enumerate(row)
                if n and cell and cell not in ("-", "\u2013", "\u2014")
            ]
            line = f"- {row[0]}: " + ", ".join(facts) if facts else f"- {row[0]}"
            out.append(line if _MARKER.search(line) else line + below)
        out.append("")
    return "\n".join(out)


def move_markers_before_stop(text: str) -> str:
    return _MARKERS_AFTER_STOP.sub(lambda m: f" {m.group(2).strip()}{m.group(1)}", text)


def split_sentences(line: str) -> list[str]:
    pieces: list[str] = []
    for piece in _SENTENCE_BREAK.split(line.strip()):
        if pieces and _ABBREVIATION_END.search(pieces[-1]):
            pieces[-1] += " " + piece
        else:
            pieces.append(piece)
    return [p for p in pieces if p.strip()]


def _paragraphs(text: str) -> list[tuple[str, list[str], int]]:
    """[("list", [unit], paragraph) | ("text", [sentence, ...], paragraph)], one per line or
    list. As in Markdown, a paragraph ends at a blank line (a single line break, like the
    "  \n" hard break gpt-oss writes, stays inside it); a list is a paragraph of its own."""
    out: list[tuple[str, list[str], int]] = []
    lines = text.splitlines()
    paragraph = 0
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            paragraph += 1
            i += 1
            continue
        has_next = i + 1 < len(lines) and lines[i + 1].strip()
        intro = line.endswith(":") and has_next
        if intro or _LIST_ITEM.match(line):
            block = [line]
            i += 1
            while i < len(lines) and lines[i].strip():
                # bullets always continue the list; plain lines only after an intro and
                # until the list's citation (Q7: "a. Field data collection\nLaboratory ...")
                plain_ok = intro and not _MARKER.search("\n".join(block))
                if not (_LIST_ITEM.match(lines[i]) or plain_ok):
                    break
                block.append(lines[i].rstrip())
                i += 1
            paragraph += 1
            out.append(("list", ["\n".join(block)], paragraph))
            paragraph += 1
            continue
        out.append(("text", split_sentences(line), paragraph))
        i += 1
    return out


def numbers_in(text: str) -> set[int]:
    return {int(n) for n in _NUMBER.findall(_THOUSANDS.sub("", text))}


def _claimed_numbers(unit: str) -> set[int]:
    """Numbers the answer states: not [S#] markers and not list marks like "2)"."""
    lines = (_LIST_ITEM.sub("", line, count=1) for line in _MARKER.sub("", unit).splitlines())
    return numbers_in("\n".join(lines))


_SHORT_YEAR = re.compile(r"\b(?:19|20)\d{2}\s*[-\u2013/]\s*(\d{2})\b")


def _supported(n: int, allowed: set[int], short_years: set[int] = frozenset()) -> bool:
    """A full year must appear as written: "AY 2025-26" does not ground "2026" (owner's Q4
    mistake came from exactly that calendar). A two-digit number counts as a short year
    only where the unit writes it after a full year ("2027-28"), 9C2 AN11/ST3: before, any
    "26" (26 students) passed when a source said 2026."""
    if n == 0 or n in allowed:  # "11:00" -> 0 says nothing
        return True
    if n < 100 and n in short_years:  # "2027-28" when the source writes "2027-2028"
        return any(a >= 1900 and a % 100 == n for a in allowed)
    return False


# 9C2 ST1: arithmetic the answer shows ("75% of 40 = 30", "40 - 30 = 10") is checked by code;
# its result is then grounded when its inputs are.
_NUM = r"(\d+(?:\.\d+)?)"
_PERCENT_OF = re.compile(rf"{_NUM}\s*%\s*of\s*{_NUM}\s*(?:=|is|are)\s*{_NUM}", re.I)
_OPERATION = re.compile(rf"{_NUM}\s*([+\-\u2212x\u00d7*/\u00f7])\s*{_NUM}\s*=\s*{_NUM}")


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 0.01 * max(1.0, abs(b))


def checked_results(unit: str, allowed: set[int]) -> set[int]:
    """Results of the calculations in the unit whose inputs are allowed and whose result
    is right (also rounded up or down: "at least 34" after "75% of 45 = 33.75")."""
    import math

    found: set[int] = set()

    def grounded(*values: str) -> bool:
        return all(float(v) == int(float(v)) and int(float(v)) in allowed for v in values)

    for match in _PERCENT_OF.finditer(unit):
        pct, base, result = match.groups()
        if grounded(pct, base) and _close(float(pct) * float(base) / 100, float(result)):
            value = float(result)
            found |= {math.floor(value), math.ceil(value)}
    for match in _OPERATION.finditer(unit):
        a, op, b, result = match.groups()
        x, y, r = float(a), float(b), float(result)
        ops = {"+": x + y, "-": x - y, "\u2212": x - y, "x": x * y, "\u00d7": x * y, "*": x * y}
        if op in "/\u00f7":
            ops[op] = x / y if y else float("nan")
        if grounded(a, b) and _close(ops[op], r):
            found |= {math.floor(r), math.ceil(r)}
    return found


# 9G (row 117): an attendance answer worked out in the head ("40 classes mein 30 attend karne
# honge, to 10 miss kar sakta hai") states numbers no source and no question contains. When a
# cited source gives a percentage and the student gave a count, the code works out the two
# numbers itself: must attend = ceil(p% of count), may miss = count - that. Each is accepted
# only in its own role, so "miss 30" (the attend number turned into a miss number) still fails.
_SOURCE_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b|per\s*cent\b)", re.I)
_MISS_CUE = re.compile(r"\b(?:miss|skip|bunk|absent|chhod|leave)\w*", re.I)
_ATTEND_CUE = re.compile(
    r"\b(?:attend|present|need|must|required|minimum|least|chahiye|zaroori)\w*", re.I
)


def implied_attendance(percent_texts: Iterable[str], counts: set[int]) -> tuple[set[int], set[int]]:
    """(must attend, may miss) for every percentage in the texts and every count."""
    import math

    attend: set[int] = set()
    miss: set[int] = set()
    for text in percent_texts:
        for match in _SOURCE_PERCENT.finditer(text):
            pct = float(match.group(1))
            if not 0 < pct <= 100:
                continue
            for count in counts:
                need = math.ceil(pct * count / 100 - 1e-9)
                attend.add(need)
                miss.add(count - need)
    return attend, miss


def _nearest_cue(unit: str, n: int) -> str | None:
    """ "miss" or "attend": the cue word closest to any place the unit writes n."""
    best: tuple[int, str] | None = None
    for place in re.finditer(rf"(?<![\d.]){n}(?![\d.]\d)", unit):
        for cue, pattern in (("miss", _MISS_CUE), ("attend", _ATTEND_CUE)):
            for word in pattern.finditer(unit):
                gap = (
                    word.start() - place.end()
                    if word.start() >= place.end()
                    else place.start() - word.end()
                )
                if best is None or gap < best[0]:
                    best = (gap, cue)
    return best[1] if best else None


def _role_fits(unit: str, n: int, attend: set[int], miss: set[int]) -> bool:
    if n in attend and n in miss:
        return True
    cue = _nearest_cue(unit, n)
    if n in attend:
        return cue != "miss"
    if n in miss:
        return cue != "attend"
    return False


NOT_IN_DOCUMENTS = re.compile(r"^\s*\**not in the documents\**\s*:", re.I)

_NOT_IN_DOCUMENTS_ANYWHERE = re.compile(
    r"\bnot in the documents\**\s*:"
    # the same said in the model's own words
    r"|\b(?:(?:is|are|was|were) )?not (?:mentioned|found|given|stated|specified|listed|available)"
    r" in (?:any|the)(?: \w+)? (?:documents?|sources?)\b",
    re.IGNORECASE,
)
# 9C2 ST1: the question's own counts and percentages ("40 classes held", "72% hai") need no
# source. Ordinals, years and dates do: "the 5th convocation" must not ground "5th" (a
# near-miss question about a convocation the documents don't list).
_QUESTION_COUNT = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)(?!\s*(?:st|nd|rd|th)\b)\s*(?:%|percent\b|per cent\b|"
    r"(?:classes|class|lectures|lecture|periods|days|hours|credits|marks|subjects|courses|"
    r"times|leaves|attempts|students)\b|(?:hui|hue|held|attended)\b)",
    re.I,
)


_OWN_FIGURE = re.compile(
    r"\b[cs]?gpa\s*(?:of|is|=|:)?\s*(\d{1,2}(?:\.\d+)?)|(\d{1,2}(?:\.\d+)?)\s*[cs]?gpa\b"
    r"|(\d{1,3}\.\d+)\s*(?:%|percent\b|per cent\b)",
    re.I,
)


_AS_LIMIT = r"(?:minimum|maximum|at least|at most|cut-?off|limit)[^.;\d]{0,30}"


def _without_own_figures(unit: str, question: str) -> str:
    """D94: the student's own CGPA or "74.5%" needs no source; the check even read 7.5 as the
    7th of May. As a limit ("the minimum is 7.5") it is a claim and is checked."""
    for m in _OWN_FIGURE.finditer(question):
        value = next(g for g in m.groups() if g)
        if re.search(rf"{_AS_LIMIT}{re.escape(value)}(?!\d)", unit, re.I):
            continue
        unit = re.sub(rf"(?<![\d.]){re.escape(value)}(?!\.?\d)", " ", unit)
    return unit


def question_counts(question: str) -> set[int]:
    """Whole numbers the student gave as counts or percentages (see _QUESTION_COUNT)."""
    out = set()
    for match in _QUESTION_COUNT.finditer(question):
        value = float(match.group(1))
        if value == int(value) and value < 1900:
            out.add(int(value))
    return out


def _says_what_is_missing(unit: str) -> bool:
    """A real "Not in the documents: <part>." line names the part in words (qwen once wrote
    "Not in the documents: [S1] [S2] ..." instead of answering)."""
    rest = NOT_IN_DOCUMENTS.sub("", _MARKER.sub(" ", unit), count=1)
    return len(_WORD.findall(rest)) >= 2


MISSING_PART_CHARS = 200  # it goes into the next question: a topic, not a text


def missing_parts(answer: str) -> list[str]:
    """D81: what the answer itself says it could not find, one text per line, with the words
    before the phrase ("Even semester, regular exams: Not in the documents: the dates")."""
    parts = []
    for line in answer.splitlines():
        if _NOT_IN_DOCUMENTS_ANYWHERE.search(line):
            text = " ".join(_MARKER.sub(" ", _NOT_IN_DOCUMENTS_ANYWHERE.sub(" ", line)).split())
            text = text.replace("*", "").strip(" -•.:")
            if _WORD.search(text):
                parts.append(text[:MISSING_PART_CHARS])
    return parts


_NAMED_MISSING = re.compile(r"not in the documents\**\s*:\s*([^\n\[]+)", re.I)


def named_missing(answer: str) -> list[str]:
    """D96: what the AI called missing, also in the middle of a line. The check deletes such a
    line when it carries sources, and then nobody told the student about that part."""
    return [
        text[:MISSING_PART_CHARS]
        for m in _NAMED_MISSING.finditer(answer)
        if _WORD.search(text := m[1].strip(" -\u2022.:*<>"))
    ]


_PLACEHOLDER = re.compile(r"(not in the documents\**\s*:\s*)<([^<>\n]+)>", re.I)


def without_placeholder(answer: str) -> str:
    """D86: a small AI copies the brackets of "Not in the documents: <part>" from the prompt."""
    return _PLACEHOLDER.sub(r"\1\2", answer)


def only_missing(answer: str, question: str) -> bool:
    """D86: every line only says what is not in the documents. A source marker on such a line
    does not make it an answer; a line with a number of its own may hold a fact."""
    lines = [x for x in answer.splitlines() if x.strip()]
    asked = numbers_in(question)
    return bool(lines) and all(
        NOT_IN_DOCUMENTS.match(x) and numbers_in(_MARKER.sub(" ", x)) <= asked for x in lines
    )


def without_missing(answer: str) -> str:
    """The answer without the lines missing_parts reads."""
    lines = [x for x in answer.splitlines() if not _NOT_IN_DOCUMENTS_ANYWHERE.search(x)]
    return "\n".join(lines).strip()


def day_months(text: str) -> set[tuple[int, int]]:
    """(day, month) of every date in the text that names its day and month together."""
    found: set[tuple[int, int]] = {(f.day.day, f.day.month) for f in find_dates(text)}
    for match in _DAY_MONTH.finditer(text):
        month = _MONTH_NUMBER[match.group(3)[:3].lower()]
        for raw in (match.group(1), match.group(2)):
            if raw and 1 <= int(raw) <= 31:
                found.add((int(raw), month))
    for match in _MONTH_DAY.finditer(text):
        month = _MONTH_NUMBER[match.group(1)[:3].lower()]
        for raw in (match.group(2), match.group(3)):
            if raw and 1 <= int(raw) <= 31:
                found.add((int(raw), month))
    return found


def _source_numbers(source: Source, unit: str) -> set[int]:
    """Numbers a citation of this source may state (rule 7: the document date only in a
    sentence that says "dated"/"issued")."""
    allowed = numbers_in(source.content) | numbers_in(source.title)
    if source.page is not None:
        allowed.add(source.page)
    if source.section:
        allowed |= numbers_in(source.section)
    if source.kind == "catalog" or (source.doc_date and _DATED.search(unit)):
        allowed |= numbers_in(source.label)
    return allowed


def _date_supported(
    day_month: tuple[int, int], cited: Iterable[Source], unit: str, trusted: set[tuple[int, int]]
) -> bool:
    if day_month in trusted:
        return True
    for source in cited:
        text = source.content
        if source.kind == "catalog" or (source.doc_date and _DATED.search(unit)):
            text = f"{text}\n{source.label}"
        if day_month in day_months(text):
            return True
        # a calendar row that prints the month and the day apart, the day beside its month
        # (D89: "12" anywhere and "November" anywhere proved every date of a whole grid)
        if records_of(source, day_month):
            return True
    return False


def _asked_days_inside(unit: str, question: str, cited: Iterable[Source]) -> list[dt.date]:
    """D86: "6 October falls in the mid-term exams, 5 to 8 October": the day of the question is
    not printed, but the sentence names a printed range around it, with both its ends."""
    asked = {f.day for f in find_dates(question)}
    said = day_months(_MARKER.sub("", unit))
    if not asked:
        return []
    inside = set()
    for line in (line for source in cited for line in source.content.splitlines()):
        days = [f.day for f in find_dates(line)]
        for first, last in pairwise(days):
            if {(first.day, first.month), (last.day, last.month)} <= said:
                inside |= {d for d in asked if first < d < last}
    return sorted(inside)


_DENIED = re.compile(
    r"\b(?:not|instead\s+of|rather\s+than)\s+(?:(?:on|from|between|until|by|the)\s+)*"
    rf"((?:\d{{1,4}}{_ORDINAL}(?!\w)|{_MONTH_WORD}(?![a-z])|to\b|and\b|[-\u2010-\u2015,./\s])+)",
    re.I,
)


def _without_denied(unit: str, question: str) -> str:
    """D80: "20 to 23 January, not 25 to 28 January": the student's own wrong numbers, denied
    by the answer, are in no source. They are not checked when the sentence also states a
    number of its own (which is checked as always)."""
    asked = numbers_in(question)
    if not asked or not _claimed_numbers(_DENIED.sub(" ", unit)):
        return unit

    def strip(match: re.Match) -> str:
        return _NUMBER.sub(lambda n: "" if int(n.group()) in asked else n.group(), match.group())

    return _DENIED.sub(strip, unit)


def _sums(
    unit: str, cited: Sequence[Source], question: str, stated: str, trusted: set[int]
) -> tuple[list[str], list[str]]:
    """D81: (numbers of the unit that code worked out itself, wrong results and unknown
    decimals)."""
    plain = "\n".join(_LIST_ITEM.sub("", x, count=1) for x in _MARKER.sub("", unit).splitlines())
    known: set = set()
    for s in cited:
        known |= values_in(f"{s.title}\n{s.section or ''}\n{s.content}")
    before = values_in(_MARKER.sub("", stated))
    known |= before | {Decimal(n) for n in trusted}
    sums = checked_sums(plain, known | values_in(question))
    # what the unit itself states and a source confirms, for "it rose by ..."
    own = {v for v in values_in(plain) if v in known}
    results = [*sums.results, *implied_sums(plain, sorted(own | before))]
    # a full number for "4.2 million", or the other way round
    results += [
        m.group(0)
        for m in re.finditer(r"\d+(?:,\d+)*(?:\.\d+)?(?:\s*[A-Za-z]+)?", plain)
        if (full := values_in(m.group(0))) and max(full) >= 1000 and max(full) in known
    ]
    inputs = [str(i) for i in sums.inputs]
    known |= {v for x in results for v in values_in(x)} | sums.inputs
    return [*results, *inputs], [*sums.wrong, *unknown_decimals(plain, known)]


def _missing_numbers(
    unit: str,
    cited: list[int],
    sources: Mapping[int, Source],
    trusted: set[int] = frozenset(),
    trusted_dates: set[tuple[int, int]] = frozenset(),
    whole_dates: bool = True,
    worked_out: set[int] | None = None,
    counts: set[int] = frozenset(),
    question: str = "",
    stated: str = "",
    grids_only: bool = False,
    above: str = "",
    verdicts: bool = False,
) -> list[int]:
    """worked_out (9G): filled with the results this unit's checked arithmetic produced.
    counts (9G): the student's own counts, for the attendance numbers (implied_attendance).
    question (D80): for the student's numbers that the answer denies.
    stated (D81): the sentences kept so far; a sum may use their numbers.
    above (D91): the heading the unit stands under. verdicts (D91): refuse a sentence about a
    table that gives no value of it; reported as the number 0."""
    unit = _without_own_figures(_without_denied(unit, question), question)
    allowed: set[int] = set(trusted)
    for n in cited:
        if whole_dates:
            allowed |= _source_numbers(sources[n], unit)
        else:  # before 9C: label and content numbers, no date check
            allowed |= numbers_in(sources[n].label) | numbers_in(sources[n].content)
    for _ in range(3):  # 9C2 ST1: "75% of 40 = 30" then "40 - 30 = 10" (chained steps)
        more = checked_results(unit, allowed) - allowed
        if not more:
            break
        allowed |= more
        if worked_out is not None:
            worked_out |= more
    if counts:
        attend, miss = implied_attendance((sources[n].content for n in cited), counts)
        fits = {
            n
            for n in _claimed_numbers(unit) - allowed
            if (n in attend or n in miss) and _role_fits(_MARKER.sub("", unit), n, attend, miss)
        }
        allowed |= fits
        if worked_out is not None:
            worked_out |= fits
    short_years = {int(m.group(1)) for m in _SHORT_YEAR.finditer(unit)}
    chosen = [sources[n] for n in cited]
    wrong: set[int] = set()
    if whole_dates:
        results, unknown = _sums(unit, chosen, question, stated, trusted)
        fits = numbers_in(" ".join(results))
        allowed |= fits | set().union(*(number_words(s.content) for s in chosen), set())
        if worked_out is not None:
            worked_out |= fits
        wrong |= {n for x in unknown for n in numbers_in(x)}
    if whole_dates:  # D80: "16 days" worked out from the two dates next to it
        texts = [s.content for s in chosen]
        documents = {s.document_id for s in chosen}
        rules = [s.content for s in sources.values() if s.document_id in documents]
        plain = _MARKER.sub("", unit)
        fits = checked_day_counts(plain, texts, rules)
        wrong |= wrong_day_counts(plain, texts, rules) - trusted
        if worked_out is not None:
            worked_out |= fits - allowed
        allowed = allowed | fits
    inside = _asked_days_inside(unit, question, chosen) if whole_dates else []
    for day in inside:
        allowed = allowed | {day.day, day.month, day.year}
        trusted_dates = set(trusted_dates) | {(day.day, day.month)}
    missing = {n for n in _claimed_numbers(unit) if not _supported(n, allowed, short_years)}
    missing |= wrong
    if not whole_dates:
        return sorted(missing)
    for day_month in day_months(_MARKER.sub("", unit)):
        if not _date_supported(day_month, chosen, unit, trusted_dates):
            missing.add(day_month[0])
    # D89: a date that stands in the source for something else proves nothing
    said = day_months(_MARKER.sub("", unit)) - trusted_dates
    missing |= {d for d, _ in unproved_dates(unit, chosen, said, question, stated, grids_only)}
    if not missing:  # D91: the value is there, but does it stand for this?
        missing |= record_problems(
            unit, chosen, above, verdicts=verdicts and not grids_only, meaning=not grids_only
        )
    return sorted(missing)


def _cited(unit: str, sources: Mapping[int, Source]) -> list[int]:
    return [int(n) for n in _MARKER.findall(unit) if int(n) in sources]


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(_MARKER.sub(" ", text))]


_ARTICLES = frozenset(("a", "an", "the"))


def _quoted_words(text: str) -> list[str]:
    """Without articles: "in the name of the Faculty supervisor" is quoted from "in the name of
    Faculty supervisor" (D93)."""
    return [w for w in _words(text) if w not in _ARTICLES]


def shared_run(a: list[str], b: list[str]) -> int:
    """Length of the longest run of words that a and b have in common."""
    best = 0
    previous = [0] * (len(b) + 1)
    for word in a:
        current = [0] * (len(b) + 1)
        for j, other in enumerate(b, start=1):
            if word == other:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def better_source(unit: str, cited: int, sources: Mapping[int, Source]) -> int | None:
    """The one source the unit's wording clearly comes from, if it is not the cited one."""
    words = _quoted_words(unit)
    runs = {n: shared_run(words, _quoted_words(s.content)) for n, s in sources.items()}
    top = max(runs.values(), default=0)
    leaders = [n for n, r in runs.items() if r == top]
    if len(leaders) != 1 or leaders[0] == cited:
        return None
    if top < MIN_SHARED_RUN or top < MIN_QUOTED_SHARE * len(words):
        return None
    if top < runs.get(cited, 0) + MOVE_MARGIN:
        return None
    return leaders[0]


def quoted_from(unit: str, sources: Mapping[int, Source]) -> int | None:
    """The source a sentence is quoted from, by the same measure as better_source. Neighbouring
    pieces repeat each other's text; then the first one."""
    words = _quoted_words(unit)
    if not words:
        return None
    runs = {n: shared_run(words, _quoted_words(s.content)) for n, s in sources.items()}
    top = max(runs.values(), default=0)
    if top < MIN_SHARED_RUN or top < MIN_QUOTED_SHARE * len(words):
        return None
    return next(n for n, r in runs.items() if r == top)


def cite_quotes(text: str, sources: Mapping[int, Source]) -> str:
    """D93: a small AI copies the right sentence and forgets its marker, and the answer was
    hidden. A sentence that is quoted from a source gets that source's marker; a sentence in
    other words stays without one. Every other check still follows."""
    out = []
    for line in move_markers_before_stop(text).splitlines():
        if _MARKER.search(line) or NOT_IN_DOCUMENTS.match(line):
            out.append(line)
            continue
        units = []
        for unit in split_sentences(line):
            if n := quoted_from(unit, sources):
                unit = re.sub(r"\s*([.!?]?)\s*$", rf" [S{n}]\1", unit, count=1)
            units.append(unit)
        out.append(" ".join(units) if units else line)
    return "\n".join(out)


_STATES = re.compile(
    r"\b(?:is|are|was|were|will|must|should|shall|can|cannot|may|has|have|had|leads?|gets?|"
    r"requires?|needs?)\b",
    re.I,
)
MIN_OWN_WORDS = 4


def without_false_missing(text: str, question: str, sources: Mapping[int, Source]) -> str:
    """D93: "Not in the documents: If the appeal is rejected, the exam will be cancelled [S7]" is
    an answer with a wrong label. The label goes when what follows is a whole statement quoted
    from a source, with words the question does not have. A missing part that is only named
    ("the hostel fee") keeps it."""
    asked = set(_words(question))
    out = []
    for line in text.splitlines():
        rest = NOT_IN_DOCUMENTS.sub("", line, count=1).strip()
        statement = (
            NOT_IN_DOCUMENTS.match(line)
            and not _MARKER.sub("", rest).strip().endswith("?")
            and _STATES.search(rest)
            and len(set(_words(rest)) - asked) >= MIN_OWN_WORDS
            and quoted_from(rest, sources) is not None
        )
        out.append(rest if statement else line)
    return "\n".join(out)


def repoint(unit: str, sources: Mapping[int, Source]) -> tuple[str, bool]:
    cited = set(_cited(unit, sources))
    if len(cited) != 1:
        return unit, False  # several sources (or none): leave it to the model
    (n,) = cited
    better = better_source(unit, n, sources)
    if better is None:
        return unit, False
    return unit.replace(f"[S{n}]", f"[S{better}]"), True


_MARKERS = re.compile(r"(?:\[S\d+\]\s*)+")


def cite_right(unit: str, sources: Mapping[int, Source], is_right) -> tuple[str, bool]:
    """D91: "CLA-2 marks: 29 April 2027 [S8]" is true, but it stands in [S5], the piece beside
    it. A line with a date that its own source does not prove gets the one source that proves
    all of it. is_right(line, [n]) is the full check, so nothing weaker passes."""
    out, changed = [], False
    for line in unit.splitlines():
        cited, days = _cited(line, sources), {f.day for f in find_dates(line)}
        if cited and days and not is_right(line, cited):
            # it must print these very dates, the year too: a grid of day numbers is no proof
            printing = [
                n
                for n, s in sources.items()
                if n not in cited and days <= {f.day for f in find_dates(s.content)}
            ]
            right = [n for n in printing if is_right(line, [n])]
            if right:
                marks = iter([f"[S{right[0]}]"])
                line = _MARKERS.sub(
                    lambda m, marks=marks: next(marks, "") + (" " if m[0][-1:] == " " else ""), line
                )
                changed = True
        out.append(line)
    return "\n".join(out), changed


def _list_groups(unit: str) -> tuple[list[str], list[list[str]]]:
    """(the lines before the first item, each item with its deeper lines)."""
    intro: list[str] = []
    groups: list[list[str]] = []
    base = None
    for line in unit.splitlines():
        indent = len(line) - len(line.lstrip())
        if _LIST_ITEM.match(line) and (base is None or indent <= base):
            base = indent if base is None else base
            groups.append([line])
        elif groups:
            groups[-1].append(line)
        else:
            intro.append(line)
    return intro, groups


def good_items(unit: str, cited: list[int], is_good, sources: Mapping[int, Source]) -> str | None:
    """D80, rule 9: the list without the items that fail; None when nothing useful is left. As
    in rule 3, a citation covers the items without one only if its own item is kept."""
    intro, groups = _list_groups(unit)
    if len(groups) < 2 or (intro and not is_good("\n".join(intro), cited)):
        return None
    items = ["\n".join(g) for g in groups]
    own = [_cited(item, sources) for item in items]
    passed = [is_good(item, mine or cited) for item, mine in zip(items, own, strict=True)]
    covered = all(ok for ok, mine in zip(passed, own, strict=True) if mine)
    kept = [i for i, ok, m in zip(items, passed, own, strict=True) if ok and (m or covered)]
    if not kept or len(kept) == len(items):
        return None
    return "\n".join([*intro, *kept])


def ground_answer(
    text: str,
    sources: Mapping[int, Source],
    *,
    trusted_numbers: set[int] = frozenset(),
    trusted_dates: set[tuple[int, int]] = frozenset(),
    whole_dates: bool = True,
    counts: set[int] = frozenset(),
    question: str = "",
    grids_only: bool = False,
) -> Grounded:
    """trusted_numbers / trusted_dates: numbers and (day, month) dates AskDesk itself gave the
    model (the dates it resolved from "tomorrow" or "next week", SPEC D10). They need no
    source. counts: the question's own counts (9G, the attendance numbers). grids_only (D90):
    an AI has judged what each date stands for, so words are compared only for number grids."""
    text = move_markers_before_stop(tables_to_lists(text))

    def is_right(line: str, cited: list[int]) -> bool:
        return not _missing_numbers(
            line, cited, sources, trusted_numbers, trusted_dates, counts=counts, question=question
        )

    kept_paragraphs: list[tuple[str, list[str], int]] = []
    kept = uncited = ungrounded = moved = 0
    said_missing = False
    unsupported: list[int] = []
    dropped: list[dict] = []
    lines = []
    for kind, units, paragraph in _paragraphs(text):
        repointed = [repoint(unit, sources) for unit in units]
        if whole_dates and question and not grids_only:
            repointed = [
                (fixed, moved_before or again)
                for unit, moved_before in repointed
                for fixed, again in [cite_right(unit, sources, is_right)]
            ]
        moved += sum(1 for _, changed in repointed if changed)
        lines.append((kind, [unit for unit, _ in repointed], paragraph))
    # each paragraph's closing citation, if its last sentence survives the check
    covers: dict[int, list[int]] = {}
    for _, units, paragraph in lines:
        cover = _cited(units[-1], sources)  # later lines of the paragraph overwrite this
        missing_last = _missing_numbers(
            units[-1],
            cover,
            sources,
            trusted_numbers,
            trusted_dates,
            whole_dates,
            counts=counts,
            question=question,
            grids_only=grids_only,
            stated="\n".join(units[:-1]),
            verdicts=True,
        )
        covers[paragraph] = [] if missing_last else cover
    carried: set[int] = set()  # results of checked arithmetic in kept sentences (9G)
    heading: tuple[str, int] | None = None  # D80: waits for the list below it

    def drop_heading() -> None:
        nonlocal uncited, heading
        if heading is not None:
            uncited += 1
            dropped.append({"text": heading[0], "reason": "no_citation", "numbers": []})
            heading = None

    for kind, units, paragraph in lines:
        cover = covers[paragraph]
        if kind == "text":
            drop_heading()
            if not cover and not _cited(units[0], sources) and _is_heading(units):
                heading = (units[0], paragraph)
                continue
        kept_units = []
        for unit in units:
            cited = _cited(unit, sources) or cover
            if NOT_IN_DOCUMENTS.match(unit) and not _says_what_is_missing(unit):
                uncited += 1  # an empty "Not in the documents:" line
                dropped.append({"text": unit, "reason": "empty", "numbers": []})
                continue
            if not cited and NOT_IN_DOCUMENTS.match(unit) and not said_missing:
                # 9C2 ST2: one honest "Not in the documents: <part>." needs no source
                said_missing = True
                kept_units.append(unit)
                continue
            if not cited:
                uncited += 1
                dropped.append({"text": unit, "reason": "no_citation", "numbers": []})
                continue
            new_results: set[int] = set()
            missing = _missing_numbers(
                unit,
                cited,
                sources,
                set(trusted_numbers) | carried,
                trusted_dates,
                whole_dates,
                worked_out=new_results,
                counts=counts,
                question=question,
                grids_only=grids_only,
                stated="\n".join(u for _, us, _ in kept_paragraphs for u in us)
                + "\n"
                + "\n".join(kept_units),
                above=heading[0] if heading else "",
                verdicts=bool(_cited(unit, sources)),  # else its last sentence was checked
            )
            if missing:
                ungrounded += 1
                unsupported.extend(missing)
                dropped.append({"text": unit, "reason": "not_in_source", "numbers": missing})
                rest = None
                if kind == "list" and whole_dates:

                    def is_good(part: str, part_cited: list[int]) -> bool:
                        return not _missing_numbers(
                            part,
                            part_cited,
                            sources,
                            set(trusted_numbers) | carried,  # noqa: B023 (called at once)
                            trusted_dates,
                            counts=counts,
                            question=question,
                            grids_only=grids_only,
                            above=title,  # noqa: B023
                        )

                    first_line = unit.splitlines()[0]
                    title = first_line if semester_of(first_line) else ""
                    title = title or (heading[0] if heading else "")
                    rest = good_items(unit, cited, is_good, sources)
                if rest is None:
                    continue
                dropped[-1]["kept_part"] = rest
                unit = rest
            carried |= new_results if not missing else set()  # 9G: a later sentence may use it
            kept_units.append(unit)
            # D80: "Source: [S1]" alone says nothing; it must not count as an answer
            kept += 0 if _only_markers(unit) else 1
        if heading is not None and kept_units and kind == "list":
            # a heading lives and dies with its list, and its numbers need the list's sources
            wrong = _missing_numbers(
                heading[0],
                _cited(kept_units[0], sources),
                sources,
                trusted_numbers,
                trusted_dates,
                whole_dates,
                counts=counts,
                question=question,
                grids_only=grids_only,
            )
            if not wrong:
                kept_paragraphs.append(("text", [heading[0]], heading[1]))
                heading = None
        drop_heading()
        if kept_units:
            kept_paragraphs.append((kind, kept_units, paragraph))
    drop_heading()
    # 9C2 AN6: keep the Markdown shape: lines of one paragraph stay on their own lines,
    # paragraphs and lists stay apart by a blank line (they were all run together before).
    pieces: list[str] = []
    last_paragraph = None
    for kind, units, paragraph in kept_paragraphs:
        if pieces:
            pieces.append("\n" if paragraph == last_paragraph else "\n\n")
        pieces.append(units[0] if kind == "list" else " ".join(units))
        last_paragraph = paragraph
    final = "".join(pieces)
    return Grounded(
        text=final,
        kept=kept,
        dropped_uncited=uncited,
        dropped_ungrounded=ungrounded,
        unsupported_numbers=unsupported,
        moved_citations=moved,
        dropped=dropped,
    )
