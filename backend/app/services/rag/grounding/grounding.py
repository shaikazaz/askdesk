"""Is every sentence of the answer supported by the sources it cites? (SPEC E2, E3)

The AI's answer is read sentence by sentence (a list line counts as one sentence):

1. It needs a citation, its own or the one that closes its paragraph. When the AI forgot it and
   one source has every number and date of the sentence, code adds that source. A conclusion
   ("the end is before the start") right after a kept sentence takes that sentence's source,
   when it says nothing new. Else it goes.
2. Every number and every date must stand in a cited source, and a number of days or weeks as
   such ("4" somewhere is no proof for "4 days"). When another source that the AI
   was given has them, the citation is moved there. When the sentence joins rows of several
   sources, the missing sources are added, each only for a row that the sentence names.
   Otherwise the sentence goes.
3. A sum the AI wrote itself ("500 - 200 = 300") is worked out again by Python.
4. It must share words with its source: some when it has a checked number, more when not.
   A number that stands only in a table must come from the row the sentence names (D106):
   "Category II: 54 credits" is wrong when 54 is in the row of Category I.
   A code in capitals ("DX", "UGAPEC") must stand in its source as well (D107).
5. What a sentence joins with a date must stand in a table row with that date: a group ("Robot
   Day, Department of Physics, 17 December") and the heading ("odd" or "even semester"). A line
   of the answer that only names a group counts for the list below it.

A number from the student's question ("40 classes") needs no source, but it proves nothing on
its own: "Yes, 65% is enough [S1]" is dropped when S1 does not say so.
When the source changes a rule in its very next sentence ("However, ...") and the answer leaves
that out, the sentence is quoted behind the rule (`left_out_conditions`, D107).
A sentence that fails can be replaced by the sentence of the source it tried to say, as a quote
(`_own_words`, D108). No other fact is ever added or corrected here. When no sentence is left,
the student gets "not found".
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from app.services.rag.context.context import Source
from app.services.rag.generation.calculate import TAG, CannotCalculate, arithmetic, can_calculate
from app.services.rag.grounding.datecheck import find_dates

_MARKER = re.compile(r"\[S(\d+)\]")
_MARKERS_AFTER_STOP = re.compile(r"([.!?])((?:[\s,]*\[S\d+\])+)")
_ONLY_MARKERS = re.compile(r"(?:[\s,;]*\[S\d+\])+")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'*{" + "\u201c\u2018" + "])")
_ABBREVIATION_END = re.compile(
    r"\b(?:e\.g|i\.e|etc|vs|dr|mr|mrs|ms|prof|no|nos|rs|st|dept|sec|approx|sc|b|m|ph|a|p)\.$", re.I
)
_LIST_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)]|[a-z][.)])\s+")
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]*-{2,}[\s:|-]*$")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s+.+|\*\*[^*]*[^*.!?]\*\*\s*:?|.+:)\s*$")
_PAGES = re.compile(
    r"\b(?:pages?|pp?\.|pg\.?)\s*((?:\d+(?:\s*(?:-|\u2013|,|and|&|to)\s*)?)+)", re.I
)
# "Source: [S1]", "*Page citations: S4 (categories), page 21 [S7]*": names sources, says nothing
_SOURCE_LINE = re.compile(
    r"^\W*sources?\W*(?:\[S\d+\]\W*)+$"
    r"|^[\s*_(]*(?:sources?|(?:page )?citations?|references?)\W*:.*$",
    re.I,
)
_ASKS_TABLE = re.compile(
    r"\b(?:in|as|into|with|make|draw|create|give|show|present|need|want)\s+(?:me\s+)?(?:an?|one|the)?"
    r"\s*(?:[\w-]+\s+){0,2}?table\b(?!\s+of\b)|\btabular\b|\btable (?:format|form)\b",
    re.I,
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_FULL_HOUR = re.compile(r"(?<=\d)[:.]00(?=\s*(?:[ap]\.?m|noon|hrs|hours))", re.I)
_THOUSANDS = re.compile(r"(?<=\d),(?=\d)")
_ACADEMIC_YEAR = re.compile(r"\b(20)(\d{2})\s*[-/\u2013]\s*(\d{2})\b(?![-./]\d)")
_WORD = re.compile(r"[a-z]{4,}")
_ANY_WORD = re.compile(r"[^\W_]+")
_NEGATION = re.compile(r"\b(?:no|not|never|cannot|nahi|nahin|without)\b|n't\b", re.I)
# "Not in the documents: the fee", also after a short name: "- Even semester: Not in ..."
_NOT_IN_DOCUMENTS = re.compile(r"^\W*(?:(.{1,60}?)\W*:\W*)?not in the documents\W*?:(.*)$", re.I)
_DAY_COUNT = re.compile(
    r"(\d+)[\s-]*(?:(?:calendar|working|full|consecutive)\s+)?(day|week)s?\b", re.I
)
_CELL = re.compile(r"(?:^|[|:])\s*(\d+)\s*(?=$|[|,])", re.M)  # a number alone in a table cell
_EQUATION = re.compile(
    r"([\d(][\d\s,.%()+*/\u00d7\u00f7\u2212-]*[+*/\u00d7\u00f7\u2212-][\d\s,.%()+*/\u00d7\u00f7\u2212-]*)=\s*([\d,]*\.?\d+)"
)
_ISSUED = re.compile(r"\b(?:dated?|issued|published|circular|notice|document|version)\b", re.I)
_CONSTANTS = frozenset((1.0, 2.0, 7.0, 12.0, 100.0))  # allowed inside a calculation

_ONE_TO_TWENTY = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
)
_NUMBER_WORDS = {word: str(n) for n, word in enumerate(_ONE_TO_TWENTY.split(), start=1)}
_NUMBER_WORDS |= {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "ninety": "90"}
_NUMBER_WORD = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})\b", re.I)

_MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_DAY = r"(?<![\d.])(\d{1,2})(?:st|nd|rd|th)?"
_TO = r"\s*(?:to|till|until|and|&|,|-|\u2013|\u2014)\s*"
_DAY_MONTH = re.compile(rf"{_DAY}(?:{_TO}(\d{{1,2}})(?:st|nd|rd|th)?)?\s+(?:of\s+)?{_MONTH}", re.I)
_MONTH_DAY = re.compile(
    rf"\b{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:{_TO}(\d{{1,2}}))?(?!\d)", re.I
)

_COLUMNS = (
    "Table columns: "  # services/rag/context/reading.py writes a table so, one row a line below
)
_LOGIC_WORDS = (  # they compare facts, they are no facts
    "before after earlier later longer shorter more less fewer higher lower greater smaller than "
    "same equal different difference both because since therefore thus hence so not no yes "
    "cannot start starts end ends begins comes falls while whereas means only"
)
_LOGIC = frozenset(_LOGIC_WORDS.split())
_DAY_WORDS = frozenset(
    w[:4] for w in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
)
_SMALL_WORDS = frozenset(("the", "for", "and", "not", "with", "from"))

MIN_SHARED_WORDS = 0.3  # of a sentence without numbers
MIN_SHARED_RUN = 4  # words in a row that show where a sentence was copied from
MIN_QUOTED_SHARE = 0.6
MOVE_MARGIN = 2


@dataclass(frozen=True)
class Facts:
    """The numbers and dates of a text."""

    numbers: frozenset[float]
    dates: frozenset  # whole dates (datetime.date)
    day_months: frozenset[tuple[int, int]]  # (day, month), with or without a year


@dataclass
class Grounded:
    text: str
    kept: int = 0
    dropped_uncited: int = 0
    dropped_ungrounded: int = 0
    moved_citations: int = 0
    dropped: list[dict] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.dropped_uncited or self.dropped_ungrounded or self.moved_citations)


# --- reading a text ---------------------------------------------------------------------------


def split_sentences(line: str) -> list[str]:
    parts: list[str] = []
    for piece in _SENTENCE_BREAK.split(line.strip()):
        if parts and _ABBREVIATION_END.search(parts[-1]):
            parts[-1] += " " + piece
        elif piece:
            parts.append(piece)
    return parts


def _full_years(text: str) -> str:
    """ "2026-27" and "2026-2027" are the same academic year."""
    return _ACADEMIC_YEAR.sub(
        lambda m: f"{m[1]}{m[2]} {m[1]}{m[3]}" if int(m[3]) == int(m[2]) + 1 else m[0], text
    )


def facts_of(text: str) -> Facts:
    """Every number and date. The parts of a date are no numbers of their own."""
    text = _full_years(_FULL_HOUR.sub("", text))
    whole = find_dates(text)
    days = {(d.day.day, d.day.month) for d in whole}
    spans = [(d.start, d.end) for d in whole]
    for pattern in (_DAY_MONTH, _MONTH_DAY):
        for m in pattern.finditer(text):
            month = next(g for g in m.groups() if g and g[0].isalpha())
            number = _MONTH_NAMES.index(month[:3].lower()) + 1
            days |= {(int(g), number) for g in m.groups() if g and g.isdigit()}
            spans.append(m.span())
    left = list(text)
    for start, end in spans:
        left[start:end] = " " * (end - start)
    numbers = {float(n) for n in _NUMBER.findall(_THOUSANDS.sub("", "".join(left)))}
    return Facts(frozenset(numbers), frozenset(d.day for d in whole), frozenset(days))


def _in_digits(text: str) -> str:
    """ "three years" -> "3 years"."""
    return _NUMBER_WORD.sub(lambda m: _NUMBER_WORDS[m[0].lower()], text)


def _source_facts(source: Source) -> Facts:
    """The day the document was issued is left out: it is no proof for the day of an event."""
    text = _full_years(_in_digits(f"{source.title}\n{source.content}".replace("|", " ")))
    facts = facts_of(text)
    # in a source the parts of a date count too: "2026-27", "03.08.2026" -> 2026
    every = {float(n) for n in re.findall(r"\d+", text)}
    return Facts(facts.numbers | every, facts.dates, facts.day_months)


def _words(text: str) -> set[str]:
    return {w[:4] for w in _WORD.findall(text.lower())}


def _cited(text: str, sources: Mapping[int, Source]) -> list[int]:
    return [n for n in dict.fromkeys(int(m) for m in _MARKER.findall(text)) if n in sources]


# --- the checks -------------------------------------------------------------------------------


def _has_date(day, facts: Facts) -> bool:
    if day in facts.dates:
        return True
    # "4 to 19 January 2027": the first day has no year of its own
    same_year = any(d.year == day.year for d in facts.dates) or float(day.year) in facts.numbers
    printed_with_a_year = any((d.day, d.month) == (day.day, day.month) for d in facts.dates)
    return (day.day, day.month) in facts.day_months and same_year and not printed_with_a_year


@dataclass(frozen=True)
class TableRow:
    """One line of a table in a source, under its heading."""

    heading: str
    cells: tuple[str, ...]
    columns: tuple[str, ...]
    shows: frozenset[str]  # its numbers and dates, as `as_texts` writes them

    @property
    def name(self) -> str:
        """The first cell with words: "Last Day of Teaching"."""
        return next((c for c in self.cells if _words(c) - _DAY_WORDS), "")


def as_texts(numbers: Iterable[float], dates: Iterable, day_months: Iterable) -> list[str]:
    return (
        [f"{n:.2f}".removesuffix(".00") for n in sorted(numbers)]
        + [d.isoformat() for d in sorted(dates)]
        + [f"{d}.{m}." for d, m in sorted(day_months)]
    )


def table_rows(content: str) -> list[TableRow]:
    rows: list[TableRow] = []
    before, heading, columns = "", "", ()
    for line in content.splitlines():
        if line.startswith(_COLUMNS):
            heading, columns = before, tuple(line.removeprefix(_COLUMNS).split(" | "))
        elif columns and line.count(" | ") == len(columns) - 1:
            facts = facts_of(line.replace("|", " "))
            shows = frozenset(as_texts(facts.numbers, facts.dates, facts.day_months))
            rows.append(TableRow(heading, tuple(line.split(" | ")), columns, shows))
        else:
            before, columns = line.strip(), ()
    return rows


_LABEL = r"(?:[IVX]{1,4}|[A-H]|\d{1,2})"
_LABELLED = re.compile(
    rf"\b([A-Z][a-z]+)\s+({_LABEL}(?:(?:\s*,\s*|\s*/\s*|\s+)(?:(?:and|or|&)\s+)?{_LABEL})*)\b"
)
_RANGE = re.compile(rf"\b{_LABEL}\s*(?:-|\u2013|to)\s*{_LABEL}\b")


def labels_of(text: str) -> dict[str, set[str]]:
    """ "Category II, III and IV" -> {"category": {"II", "III", "IV"}}; {} for "Category I-VI"."""
    text = text.replace("*", "")
    if _RANGE.search(text):
        return {}
    found: dict[str, set[str]] = {}
    for m in _LABELLED.finditer(text):
        found.setdefault(m[1].lower(), set()).update(re.findall(rf"\b{_LABEL}\b", m[2]))
    return found


_CODE = re.compile(r"\b[A-Z]{2,6}\b")


def _codes_not_in(plain: str, texts: Sequence[str]) -> list[str]:
    """D107: codes such as a grade "DX" or an office "UGAPEC" that none of the texts has.
    "HOD" is fine beside "Head of the Department": the letters start its words."""
    codes = dict.fromkeys(_CODE.findall(plain))
    if not codes or plain.upper() == plain:  # a line in capitals has no codes
        return []
    words = [w for t in texts for w in re.findall(r"[A-Za-z]+", t)]
    known = {w.lower() for w in words} | _COMMON_CODES
    starts = " ".join(  # the first letters, also without the small words
        "".join(w[0] for w in words if w.lower() not in left).lower()
        for left in ((), ("the",), _LINKS)
    )
    return [c for c in codes if c.lower() not in known and not (len(c) > 2 and c.lower() in starts)]


_COMMON_CODES = frozenset(["am", "pm", "ist", "ok", "pdf", "id", "ay", "fy", "rs", "inr"])
_LINKS = frozenset(["of", "the", "and", "for", "in", "to"])


def _outside_tables(content: str) -> str:
    """The normal text of a source."""
    out, columns = [], 0
    for line in content.splitlines():
        if line.startswith(_COLUMNS):
            columns = line.count(" | ")
        elif not columns or line.count(" | ") != columns:
            columns = 0
            out.append(line)
    return "\n".join(out)


def _heading_words(text: str) -> set[str]:
    return {w for w in _ANY_WORD.findall(text.lower()) if len(w) > 2} - _SMALL_WORDS


class Checker:
    """The sources of one answer, read once, and the questions asked about each sentence."""

    def __init__(self, sources: Mapping[int, Source], question: str, trusted: str) -> None:
        self.sources = sources
        self.facts = {n: _source_facts(s) for n, s in sources.items()}
        self.issued = {n: facts_of(s.doc_date or "") for n, s in sources.items()}
        self.words = {n: _words(f"{s.label} {s.content}") for n, s in sources.items()}
        self.rows = {n: table_rows(s.content) for n, s in sources.items()}
        self.headings = {
            r.heading: _heading_words(r.heading) for x in self.rows.values() for r in x
        }
        # cells that stand in several rows of a column: a department, an office, a category
        seen = Counter(
            (column, cell)
            for rows in self.rows.values()
            for row in rows
            for column, cell in zip(row.columns, row.cells, strict=True)
        )
        self.groups = {
            cell for (_, cell), times in seen.items() if times > 1 and len(_words(cell)) > 1
        }
        self.given_words = f"{question} {trusted}"
        self.under = ""  # the group that heads this part of the answer
        self.question = facts_of(question)
        self.question_words = _words(question)
        self.trusted = facts_of(trusted)  # today's date and "tomorrow = ...", from AskDesk

    def unsupported(self, sentence: str, cited: Iterable[int]) -> list[str]:
        """The numbers and dates of the sentence that none of the cited sources has."""
        plain = _LIST_ITEM.sub("", _MARKER.sub(" ", sentence))
        plain = self._without_pages(plain, cited)
        said = facts_of(plain)
        given = [self.facts[n] for n in cited] + [self.trusted]
        if _ISSUED.search(plain):  # "Circular 10 dated 18 Nov 2026"
            given += [self.issued[n] for n in cited]
        in_tags = facts_of(" ".join(m[2] for m in TAG.finditer(plain))).numbers
        numbers = {n for n in said.numbers if not any(n in f.numbers for f in given)}
        numbers -= in_tags & _CONSTANTS
        dates = {d for d in said.dates if not any(_has_date(d, f) for f in given)}
        whole = {(d.day, d.month) for d in said.dates}
        days = {d for d in said.day_months - whole if not any(d in f.day_months for f in given)}

        right, made_up = self._day_counts(plain, cited)
        sums_right, sums_wrong = _own_sums(plain, {n for f in given for n in f.numbers})
        numbers = (numbers - right - sums_right) | made_up | sums_wrong

        missing = Facts(frozenset(numbers), frozenset(dates), frozenset(days))
        missing = self._without_the_students_own(missing, said, plain)
        return (
            as_texts(missing.numbers, missing.dates, missing.day_months)
            + self._of_another_row(plain, cited)
            + self._of_another_label(plain, said, cited)
            + _codes_not_in(
                TAG.sub(" ", plain),
                [self.given_words]
                + [f"{self.sources[n].label} {self.sources[n].content}" for n in cited],
            )
        )

    def _of_another_label(self, plain: str, said: Facts, cited: Iterable[int]) -> list[str]:
        """D106: numbers of a table row with another label than the sentence: "Category II" beside
        the 54 of the row "Category I". Only when the number stands nowhere else."""
        named = labels_of(plain)
        rows = [r for n in cited for r in self.rows[n]] if named else []
        if not rows:
            return []
        prose = facts_of("\n".join(_outside_tables(self.sources[n].content) for n in cited))
        known = prose.numbers | self.question.numbers | self.trusted.numbers
        known |= {float(x) for labels in named.values() for x in labels if x.isdigit()}
        wrong = []
        for number in as_texts(said.numbers - known, (), ()):
            of_number = [labels_of(r.name) for r in rows if number in r.shows]
            for word, labels in named.items():
                has_own_row = any(labels & labels_of(r.name).get(word, set()) for r in rows)
                if (
                    of_number
                    and has_own_row
                    and all(word in x and not labels & x[word] for x in of_number)
                ):
                    wrong.append(number)
        return wrong

    def _without_pages(self, plain: str, cited: Iterable[int]) -> str:
        """ "(page 9)" is right when a cited source stands on page 9: the page is in the label
        of a source, not in its text."""
        pages = {self.sources[n].page for n in cited}

        def right(m: re.Match[str]) -> bool:
            return {int(p) for p in re.findall(r"\d+", m[1])} <= pages

        return _PAGES.sub(lambda m: " " if right(m) else m[0], plain)

    def group_named(self, line: str) -> str:
        """The table cell that a line without a fact of its own names: "**Department of Physics**
        [S3]" stands above the events of that department."""
        text = _ANY_WORD.findall(_MARKER.sub(" ", line).lower())
        cells = (c for rows in self.rows.values() for r in rows for c in r.cells)
        return next((c for c in cells if text and _ANY_WORD.findall(c.lower()) == text), "")

    def _of_another_row(self, plain: str, cited: Iterable[int]) -> list[str]:
        """What the sentence joins with a date although no row has both: a group ("Department
        of Physics"), or the heading of a similar table ("Odd Semester", "Even Semester").
        "The library has no event on 17 December" is no such claim."""
        if _NEGATION.search(plain):
            return []
        said = facts_of(plain)
        rows = [r for n in cited for r in self.rows[n]]
        wrong, dated = [], []
        for date in as_texts((), said.dates, said.day_months):
            found = [r for r in rows if date in r.shows]
            dated += found
            if found and all(self._other_heading(plain, r) for r in found):
                wrong.append(found[0].heading)
        # several rows can have the same day: the one whose name the sentence says
        by_name = [r for r in dated if r.name and r.name.lower() in plain.lower()]
        texts = [" | ".join(r.cells).lower() for r in by_name or dated]
        named = [g for g in self.groups if g.lower() in plain.lower()]
        named = named or [self.under][: bool(self.under)]
        wrong += [g for g in named if texts and not any(g.lower() in t for t in texts)]
        return list(dict.fromkeys(wrong))

    def _without_the_students_own(self, missing: Facts, said: Facts, plain: str) -> Facts:
        """A number from the question may stand beside a fact ("65% is below 75%"). A date from
        the question may be denied, or lie inside a period that the sentence names."""
        asked = self.question
        denied = bool(_NEGATION.search(plain))
        good = said.dates - missing.dates
        bad = {(d.day, d.month) for d in missing.dates} | missing.day_months
        named = {(d.month, d.day) for d in good} | {(m, d) for d, m in said.day_months - bad}

        def may_stand(day) -> bool:
            inside = bool(named) and min(named) < (day.month, day.day) < max(named)
            return (day.day, day.month) in asked.day_months and (denied or inside)

        has_fact = denied or bool(good or said.numbers - missing.numbers)
        return Facts(
            missing.numbers - asked.numbers if has_fact else missing.numbers,
            frozenset(d for d in missing.dates if not may_stand(d)),
            missing.day_months - asked.day_months if denied else missing.day_months,
        )

    def _day_counts(self, plain: str, cited: Iterable[int]) -> tuple[set[float], set[float]]:
        """(right, made up) numbers of days and weeks. Right: printed as such in the source, or
        the days between two dates of the sentence that follow each other."""
        printed = _in_digits(" ".join(self.sources[n].content for n in cited))
        known = {(m[1], m[2].lower()) for m in _DAY_COUNT.finditer(printed)}
        for unit in ("day", "week"):  # a table with a column "Total working days"
            if f"{unit}s" in printed.lower():
                known |= {(n, unit) for n in _CELL.findall(printed)}
        days = [d.day for d in find_dates(plain)]
        between = {abs((b - a).days) for a, b in pairwise(days)}
        between |= {n + 1 for n in between}  # counting both dates
        right, made_up = set(), set()
        for m in _DAY_COUNT.finditer(TAG.sub(" ", plain)):
            counted = m[2].lower() == "day" and int(m[1]) in between
            is_right = counted or (m[1], m[2].lower()) in known
            (right if is_right else made_up).add(float(m[1]))
        return right, made_up

    def shares_words(self, sentence: str, cited: Iterable[int]) -> bool:
        has_facts = facts_of(_MARKER.sub(" ", sentence)) != facts_of("")
        words = _words(_MARKER.sub(" ", TAG.sub(" ", sentence)))
        if len(words) < 3:  # "Yes [S1].", or a sentence in Telugu
            return True
        known = set(self.question_words).union(*(self.words[n] for n in cited))
        return len(words & known) >= (1 if has_facts else MIN_SHARED_WORDS * len(words))

    def supports(self, sentence: str, cited: list[int]) -> bool:
        return not self.unsupported(sentence, cited) and self.shares_words(sentence, cited)

    def right_citation(self, sentence: str, cited: list[int]) -> list[int] | None:
        """The sources that support the sentence: the cited ones, else one other source, else
        the cited ones and more ("classes start on ... [S1] and end on ... [S2]")."""
        if self.supports(sentence, cited):
            copied = self._copied_from(sentence, cited) or self._much_closer(sentence, cited)
            return [copied] if copied else cited
        others = [n for n in self.sources if n not in cited]
        # D108: the source closest to the sentence, not the first one with its numbers. When the
        # cited one is closer still, it stays: the other one only has a missing number
        if proving := [n for n in others if self._proves(sentence, n)]:
            best = max(proving, key=lambda n: self._closeness(sentence, n))
            if self._share(sentence, cited) <= self._share(sentence, [best]):
                return [best]
            return [*cited, best]
        for n in others:
            if self.supports(sentence, [*cited, n]) and self._is_about(sentence, n):
                return [*cited, n]
        return self._completed(sentence, cited)

    def _completed(self, sentence: str, cited: list[int]) -> list[int] | None:
        """The cited sources and those with the table rows of the missing numbers and dates."""
        found = list(cited)
        while missing := self.unsupported(sentence, found):
            more = (n for n in self.sources if n not in found)
            n = next((n for n in more if self._has_named_row(sentence, n, missing)), None)
            if n is None:
                return None
            found.append(n)
        return found if self.shares_words(sentence, found) else None

    def _has_named_row(self, sentence: str, n: int, missing: Sequence[str]) -> bool:
        """Does source n have a row with a missing fact whose name the sentence says?"""
        said = _words(_MARKER.sub(" ", sentence))
        for row in self.rows[n]:
            name = _words(row.name)
            if not name or not row.shows & set(missing):
                continue
            if len(name & said) >= 0.5 * len(name):
                return True
        return False

    def _other_heading(self, plain: str, row: TableRow) -> bool:
        """The sentence says "odd semester" and the row stands under "Even Semester", in a
        document that also has a table "Odd Semester". A word that the row has itself says
        nothing about another table: "(Tentative)" in the name of an event."""
        said = _heading_words(plain) - _heading_words(" ".join(row.cells))
        own = self.headings[row.heading]
        return any(
            (other - own) & said and own - other and not (own - other) & said
            for other in self.headings.values()
            if 2 * len(own & other) >= min(len(own), len(other))  # two similar headings
        )

    def conclusion(self, sentence: str, before: list[int]) -> list[int] | None:
        """The source of a sentence without a marker that only draws a conclusion from the
        sentence before it: it compares or explains, and has no fact and no topic of its own."""
        if before and TAG.search(sentence) and not self.unsupported(sentence, before):
            return before  # Python calculates with the dates of the sentence before
        words = _ANY_WORD.findall(sentence.lower())
        topics = _words(" ".join(w for w in words if w not in _LOGIC))
        if not before or not _LOGIC & set(words):
            return None
        known = self.question_words.union(*(self.words[n] for n in before))
        is_known = 2 * len(topics & known) > len(topics)
        return before if is_known and self.supports(sentence, before) else None

    def forgotten_citation(self, sentence: str) -> list[int] | None:
        """The source of a sentence without a marker, only when it has numbers or dates."""
        if facts_of(_LIST_ITEM.sub("", _MARKER.sub(" ", sentence))) == facts_of(""):
            return None
        return next(([n] for n in self.sources if self._proves(sentence, n)), None)

    def _proves(self, sentence: str, n: int) -> bool:
        return self.supports(sentence, [n]) and self._is_about(sentence, n)

    def _share(self, sentence: str, cited: Iterable[int]) -> float:
        """The part of the sentence's words that these sources have."""
        words = _words(_MARKER.sub(" ", TAG.sub(" ", sentence)))
        known = set().union(*(self.words[n] for n in cited))
        return len(words & known) / len(words) if words else 0.0

    def _closeness(self, sentence: str, n: int) -> int:
        """How many words and codes of the sentence stand close together in source n: in a long
        page they can be scattered over a table and other rules."""

        def parts(text: str) -> set[str]:
            return _words(text) | set(_CODE.findall(text))

        said = parts(_MARKER.sub(" ", TAG.sub(" ", sentence)))
        words = self.sources[n].content.split()
        starts = range(0, max(1, len(words) - _NEAR + 1), 5)
        return max(len(said & parts(" ".join(words[i : i + _NEAR]))) for i in starts)

    def _is_about(self, sentence: str, n: int) -> bool:
        """A stray "15" somewhere is not enough to move a citation: most words must fit too."""
        words = _words(_MARKER.sub(" ", TAG.sub(" ", sentence)))
        return len(words & self.words[n]) >= 0.5 * len(words)

    def _copied_from(self, sentence: str, cited: list[int]) -> int | None:
        """One wrong page cited for a sentence that is clearly copied from another one."""
        if len(cited) != 1:
            return None
        words = _ANY_WORD.findall(_MARKER.sub(" ", sentence).lower())
        run = {
            n: _longest_run(words, _ANY_WORD.findall(s.content.lower()))
            for n, s in self.sources.items()
        }
        best = max(run, key=lambda n: run[n])
        enough = max(MIN_SHARED_RUN, MIN_QUOTED_SHARE * len(words), run[cited[0]] + MOVE_MARGIN)
        return best if run[best] >= enough and self.supports(sentence, [best]) else None

    def _much_closer(self, sentence: str, cited: list[int]) -> int | None:
        """D106: another source has nearly all words of a long sentence and the cited one lacks
        many: the definition of "Category III" is on page 20, its credit limit on page 21."""
        words = _words(_MARKER.sub(" ", TAG.sub(" ", sentence)))
        if len(cited) != 1 or len(words) < MIN_WORDS_TO_COMPARE:
            return None
        share = {n: len(words & known) / len(words) for n, known in self.words.items()}
        best = max(share, key=lambda n: share[n])
        clear = share[best] >= 0.85 and share[cited[0]] <= 0.6
        return best if clear and self.supports(sentence, [best]) else None


MIN_WORDS_TO_COMPARE = 10
_NEAR = 40  # words, two or three sentences


def _own_sums(plain: str, known: Iterable[float]) -> tuple[set[float], set[float]]:
    """(right, wrong) results of sums that the AI worked out itself: "500 - 200 = 300", or the
    difference of two amounts in the sources: "It rose by 42,778.95 to 48,673.85"."""
    right, wrong = set(), set()
    text = TAG.sub(" ", plain)
    for m in _EQUATION.finditer(text):
        try:
            result = float(_THOUSANDS.sub("", arithmetic(m[1])))
        except CannotCalculate:
            continue
        said = float(_THOUSANDS.sub("", m[2]))
        (right if abs(result - said) < 0.01 else wrong).add(said)
    known = sorted(known)
    for said in {float(n) for n in _NUMBER.findall(_THOUSANDS.sub("", text)) if "." in n}:
        if any(abs(b - a - said) < 0.001 for a in known for b in known if b > a):
            right.add(said)
    return right - wrong, wrong


def _longest_run(a: list[str], b: list[str]) -> int:
    """The most words in a row that both texts share."""
    best, before = 0, [0] * (len(b) + 1)
    for word in a:
        now = [0] * (len(b) + 1)
        for i, other in enumerate(b, start=1):
            if word == other:
                now[i] = before[i - 1] + 1
                best = max(best, now[i])
        before = now
    return best


# --- the whole answer -------------------------------------------------------------------------


def _with_citation(sentence: str, cited: list[int]) -> str:
    """The sentence with these markers at its end, before the full stop."""
    text = re.sub(r"\s+([.,;:!?])", r"\1", _MARKER.sub("", sentence)).rstrip()
    markers = "".join(f"[S{n}]" for n in cited)
    end = text[-1] if text and text[-1] in ".!?" else ""
    return f"{text[: len(text) - len(end)].rstrip()} {markers}{end}"


def _by_sentence(checker: Checker, line: str, cited: list[int]) -> tuple[str, list[int], list[str]]:
    """D107: a line of a list can hold several sentences. When the line as a whole fails, each
    sentence is checked on its own: (the good ones, their sources, the failed ones)."""
    mark = m[0] if (m := _LIST_ITEM.match(line)) else ""
    sentences = split_sentences(line[len(mark) :])
    if len(sentences) < 2:
        return line, [], [line]
    good: list[str] = []
    sources: list[int] = []
    failed: list[str] = []
    for sentence in sentences:
        own = _cited(sentence, checker.sources) or cited
        right = checker.right_citation(sentence, own) if can_calculate(sentence) else None
        if right is None:
            failed.append(sentence)
            continue
        good.append(_with_citation(sentence, right))
        sources += [n for n in right if n not in sources]
    return mark + " ".join(good), sources, failed


@dataclass(frozen=True)
class AnswerRow:
    """One row of a table that the AI wrote."""

    names: tuple[str, ...]
    cells: tuple[str, ...]

    def cell_sentences(self) -> list[str]:
        """What each cell says: "Stage I: Registration: January"."""
        return [
            f"{self.cells[0]}: {n}: {c}"
            for n, c in zip(self.names[1:], self.cells[1:], strict=True)
        ]

    def as_table(self, cited: Sequence[int]) -> str:
        cells = [_MARKER.sub("", c).strip() for c in self.cells]
        return f"| {' | '.join(cells)} {''.join(f'[S{n}]' for n in cited)} |"

    @property
    def header(self) -> list[str]:
        return [f"| {' | '.join(self.names)} |", "|" + "---|" * len(self.names)]


NOT_CONFIRMED = "not confirmed"


def _by_cell(
    checker: Checker, row: AnswerRow, cited: list[int]
) -> tuple[AnswerRow, list[int], list[str]]:
    """D108: a table row that fails as a whole keeps its good cells; a cell that no source
    supports says so, and the columns stay in their places."""
    cells, sources, failed = [row.cells[0]], [], []
    for cell, sentence in zip(row.cells[1:], row.cell_sentences(), strict=True):
        own = _cited(sentence, checker.sources) or cited
        right = checker.right_citation(sentence, own) if cell and can_calculate(sentence) else None
        if cell and right is None:
            failed.append(sentence)
        cells.append(cell if right or not cell else NOT_CONFIRMED)
        sources += [n for n in right or [] if n not in sources]
    return AnswerRow(row.names, tuple(cells)), sources, failed


def _with_real_pages(unit: str, cited: list[int], sources: Mapping[int, Source]) -> str:
    """D106: the AI sometimes writes the number of a source as its page: "page 5 [S5]" for a
    source on page 21. Code knows the page, so it is written correctly; before, the 5 counted
    as a wrong fact, and the citation moved to another source that had a 5 somewhere."""
    pages = {sources[n].page for n in cited}

    def real(m: re.Match[str]) -> str:
        said = [int(p) for p in re.findall(r"\d+", m[1])]
        if len(said) != 1 or said[0] in pages or said[0] not in cited:
            return m[0]
        page = sources[said[0]].page
        return m[0] if page is None else m[0].replace(str(said[0]), str(page), 1)

    return _PAGES.sub(real, unit)


def _covering(units: list[str], at: int, sources: Mapping[int, Source]) -> list[int]:
    """The citation that covers unit `at`: its own, the next one in its paragraph, or the one
    on the line that introduces the list."""
    for unit in units[at:]:
        if cited := _cited(unit, sources):
            return cited
    first = units[0]
    return _cited(first, sources) if _MARKER.sub("", first).rstrip().endswith(":") else []


def with_left_out_conditions(text: str, sources: Mapping[int, Source]) -> str:
    """D108: each left-out condition right behind the rule it changes; below a table."""
    out, at_the_end = [], []
    already: set[str] = set()
    whole = set(left_out_conditions(text, sources))
    for line in text.splitlines():
        own = [x for x in left_out_conditions(line, sources) if x in whole and x not in already]
        already.update(own)
        if line.lstrip().startswith("|"):
            at_the_end += own
            own = []
        out.append(" ".join([line.rstrip(), *own]) if own else line)
    return "\n\n".join(["\n".join(out), *at_the_end])


def text_of(blocks: Sequence[str], kept: Sequence[str]) -> str:
    return "\n".join([*blocks, *kept])


def _heads_a_list(line: str, following: str | None) -> bool:
    """Does this line stand above a list? "- Christmas [S1]" in a list of names does not."""
    if following is None or not _LIST_ITEM.match(following):
        return False
    deeper = len(following) - len(following.lstrip()) > len(line) - len(line.lstrip())
    return deeper or not _LIST_ITEM.match(line)


def _tables_as_lists(text: str, tables: dict[str, AnswerRow]) -> str:
    """ "| Regular | 4 January |" below "| Type | Start |" -> "- Regular: Start: 4 January":
    each row can be checked on its own. tables: gets every row, to write the table again when
    the question asked for one."""
    out: list[str] = []
    names: list[str] = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            names = []
            out.append(line)
        elif _TABLE_RULE.match(line):
            continue
        else:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not names:
                names = cells
                continue
            rest = [(n, c) for n, c in rest_of(names, cells) if c]
            named = [f"{n}: {c}" for n, c in rest if not _ONLY_MARKERS.fullmatch(c)]
            markers = "".join(f" {c}" for _, c in rest if _ONLY_MARKERS.fullmatch(c))
            line = f"- {cells[0]}: {', '.join(named)}{markers}"  # a column "Source"
            kept = [(n, c) for n, c in rest_of(names, cells) if not _ONLY_MARKERS.fullmatch(c)]
            tables[line] = AnswerRow(
                (names[0], *(n for n, _ in kept)), (cells[0], *(c for _, c in kept))
            )
            out.append(line)
    return "\n".join(out)


def rest_of(names: Sequence[str], cells: Sequence[str]) -> list[tuple[str, str]]:
    """(column, cell) of a row without its first cell; a missing last cell is empty."""
    filled = [*cells, *[""] * (len(names) - len(cells))]
    return list(zip(names[1:], filled[1:], strict=False))


def missing_parts(answer: str) -> list[str]:
    """What the answer itself says is not in the documents."""
    parts = []
    for line in answer.splitlines():
        if m := _NOT_IN_DOCUMENTS.match(_MARKER.sub("", line)):
            name, part = (m[1] or "").strip(" *"), m[2].strip(" .*<>")[:200]
            if part:
                parts.append(f"{name}: {part}" if name else part)
    return parts


_CHANGES_THE_RULE = re.compile(
    r"\W*(?:however|except|provided|unless|notwithstanding|but\b|if,? however|"
    r"this (?:rule |limit |condition )?(?:does|is|shall|will) not|"
    r"in (?:all |any |such |the )?(?:other )?cases?\b|otherwise)",
    re.I,
)
_LONGEST_CONDITION = 60  # words
_MOST_CONDITIONS = 2


def left_out_conditions(text: str, sources: Mapping[int, Source]) -> list[str]:
    """D107: the answer gives a rule and leaves out the next sentence of its source, which
    changes it. That sentence is quoted, with its source; nothing is put in other words."""
    units = [u for line in text.splitlines() for u in split_sentences(line)]
    out: list[str] = []

    def is_said(change: str) -> bool:
        words, codes = _words(change), set(_CODE.findall(change))
        return any(
            len(_words(u) & words) >= 0.5 * len(words) and codes <= set(_CODE.findall(u))
            for u in units
        )

    for n in _cited(text, sources):
        own = [_words(u) for u in units if n in _cited(u, sources)]
        for rule, change in pairwise(split_sentences(" ".join(sources[n].content.split()))):
            if not _CHANGES_THE_RULE.match(change) or len(change.split()) > _LONGEST_CONDITION:
                continue
            of_rule = _words(rule)
            is_given = len(of_rule) >= 4 and any(
                len(u & of_rule) >= 0.6 * len(of_rule) for u in own
            )
            if is_given and not is_said(change):
                out.append(f'The document adds: "{change.strip()}" [S{n}]')
    return list(dict.fromkeys(out))[:_MOST_CONDITIONS]


def _own_words(sentence: str, sources: Mapping[int, Source]) -> str:
    """D108: the sentence of a source that a failed sentence of the AI tried to say, as a quote:
    a misspelled office or one wrong number should not hide the rule. Both must have most of
    their words in common; "" when no sentence is that close."""
    said = _words(_MARKER.sub(" ", TAG.sub(" ", sentence)))
    best, closest = "", 0.0
    for n, source in sources.items():
        whole = split_sentences(" ".join(_outside_tables(source.content).split()))
        for own in (part for x in whole for part in _AFTER_A_REFERENCE.split(x)):
            words = _words(own)
            if min(len(said), len(words)) < _MIN_WORDS_TO_QUOTE:
                continue
            if len(own.split()) > _LONGEST_CONDITION:
                continue
            near = len(said & words) / max(len(said), len(words))
            if near >= 0.6 and near > closest:
                best, closest = f'The document says: "{own.strip()}" [S{n}]', near
    return best


_MIN_WORDS_TO_QUOTE = 6
# "... of the PIC (ARP) (Ref: 261st Meeting) In such cases the ...": a new sentence without a stop
_AFTER_A_REFERENCE = re.compile(r"(?<=\))\s+(?=[A-Z][a-z]+\s+[a-z])")


def ground_answer(
    text: str,
    sources: Mapping[int, Source],
    *,
    question: str = "",
    trusted: str = "",
    quote: bool = False,
) -> Grounded:
    """The answer with only its supported sentences. trusted: dates that AskDesk worked out
    from "tomorrow" or "next week". quote: in the place of a failed sentence stands the sentence
    of the source that it tried to say, when there is one."""
    checker = Checker(sources, question, trusted)
    tables: dict[str, AnswerRow] = {}
    text = _tables_as_lists(_MARKERS_AFTER_STOP.sub(r"\2\1", text.strip()), tables)
    if not _ASKS_TABLE.search(question):
        tables = {}
    names: tuple[str, ...] = ()  # the columns of the table that is being written
    text = re.sub(r"\n\s*\n(?=\W*sources?\W*\[S\d)", "\n", text, flags=re.I)  # "Source: [S1]"
    result = Grounded("")
    blocks: list[str] = []
    heading = ""  # waits until a sentence below it is kept
    before: list[int] = []  # the sources of the sentence before this one, when it was kept

    def drop(sentence: str, reason: str, missing: Sequence[str] = ()) -> None:
        numbers = [int(float(m)) for m in missing if re.fullmatch(r"[\d.]*\d", m)]
        nonlocal before
        before = []
        result.dropped.append(
            {"text": sentence, "reason": reason, "numbers": numbers, "missing": list(missing)}
        )
        if reason == "no_citation":
            result.dropped_uncited += 1
        else:
            result.dropped_ungrounded += 1

    every_line = [x for x in text.splitlines() if x.strip()]
    following = dict(enumerate(every_line[1:]))
    line_number = -1
    for block in re.split(r"\n\s*\n", text):
        lines = [x for x in block.splitlines() if x.strip()]
        rows = [[x] if _LIST_ITEM.match(x) else split_sentences(x) for x in lines]
        units = [u for row in rows for u in row]
        kept_lines: list[str] = []
        at = 0
        for line, row in zip(lines, rows, strict=True):
            line_number += 1
            heads = _heads_a_list(line, following.get(line_number))
            kept: list[str] = []
            for unit in row:
                cited, at = _covering(units, at, sources), at + 1
                if _SOURCE_LINE.match(unit):  # its marker already counts for the lines above
                    continue
                if _NOT_IN_DOCUMENTS.match(_MARKER.sub("", unit)):
                    kept += [f"Not in the documents: {part}." for part in missing_parts(unit)]
                    continue
                if heads and len(row) == 1 and (group := checker.group_named(unit)):
                    heading, checker.under = unit, group
                    continue
                if not _cited(unit, sources) and len(row) == 1 and _HEADING.match(unit):
                    checker.under = ""
                    heading = "" if checker.unsupported(unit, sources) else unit
                    continue
                calculated = can_calculate(unit)
                if not cited and not (calculated and checker.forgotten_citation(unit)):
                    cited = checker.conclusion(unit, before) if calculated else None
                    if not cited:
                        drop(unit, "no_citation")
                        continue
                unit = _with_real_pages(unit, cited, sources)
                right = checker.right_citation(unit, cited) if calculated else None
                table_row = tables.get(unit)
                if right is None and table_row:
                    table_row, right, failed = _by_cell(checker, table_row, cited)
                    for cell in failed:
                        drop(cell, "not_in_source", checker.unsupported(cell, cited))
                    if not right:
                        continue
                if right is None:
                    unit, right, failed = _by_sentence(checker, unit, cited)
                    for sentence in failed:
                        drop(sentence, "not_in_source", checker.unsupported(sentence, cited))
                    said = [_own_words(x, sources) for x in failed] if quote else []
                    said = [x for x in dict.fromkeys(said) if x and x not in text_of(blocks, kept)]
                    if said:
                        unit = " ".join([unit, *said] if right else said)
                        right = _cited(unit, sources)
                    if not right:
                        continue
                result.moved_citations += right != cited
                if right != _cited(unit, sources):  # moved, or taken from the end of the paragraph
                    unit = _with_citation(unit, right)
                result.kept += 1
                before = right
                if heading:
                    kept_lines.append(heading)
                    heading = ""
                if table_row:
                    if table_row.names != names:
                        kept_lines += ["", *table_row.header]
                    names, unit = table_row.names, table_row.as_table(right)
                elif names:
                    kept_lines.append("")  # Markdown: an empty line ends the table
                    names = ()
                kept.append(unit)
            if kept:
                kept_lines.append(" ".join(kept))
        if kept_lines:
            blocks.append("\n".join(kept_lines).strip("\n"))
            names = ()
    result.text = "\n\n".join(blocks)
    return result
