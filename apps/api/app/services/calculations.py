"""Numbers and sums of an answer, checked by code (SPEC E3; DECISIONS D81).

The AI may calculate, but code decides if the sum is right: "48,673.85 - 5,894.90 = 42,778.95"
is accepted when both inputs are in the cited sources (or the question) and the result is what
code gets. Before, only whole numbers were understood, so right sums with commas, decimals or
currency signs were deleted from the answer.

Also here, because they are the same question ("is this the same number?"):
- "4.2 million" is 4,200,000 and "15 lakh" is 1,500,000;
- "three years" in a document is 3.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation

_SCALE = {
    "thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5, "lacs": 10**5,
    "million": 10**6, "mn": 10**6, "crore": 10**7, "crores": 10**7, "cr": 10**7,
    "billion": 10**9, "bn": 10**9,
}  # fmt: skip
_CURRENCY = r"(?:INR|USD|EUR|GBP|AED|Rs\.?|[$\u20ac\u00a3\u20b9])"
_DIGITS = r"\d+(?:,\d+)*(?:\.\d+)?"
_VALUE = re.compile(rf"(?<![\w.,])({_DIGITS})(?![\d])(?:\s*({'|'.join(_SCALE)})\b)?", re.I)
_DECIMAL = re.compile(
    r"(?<![\w.,/:-])(\d+(?:,\d+)*\.\d+)(?![\d]|[./-]\d|\s*(?:[ap]\.?m\b|hrs?\b))", re.I
)

_SMALL = (
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
)
_WORDS = {word: n for n, word in enumerate(re.findall(r"\w+", _SMALL), start=2)} | {
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
_ONES = "one|two|three|four|five|six|seven|eight|nine"
_NUMBER_WORD = re.compile(
    rf"\b(?:(?P<tens>{_TENS})[- ](?P<ones>{_ONES})|(?P<word>{'|'.join(_WORDS)})"
    r"|(?P<one>one)(?=[- ](?:hour|day|week|month|year|semester|copy|time|page|unit)))\b",
    re.I,
)
_HUNDRED = Decimal(100)


def number_words(text: str) -> set[int]:
    """{3} for "three years"; "one" counts only before a unit ("one of the" is no number)."""
    found = set()
    for m in _NUMBER_WORD.finditer(text):
        if m["tens"]:
            ones = 1 if m["ones"].lower() == "one" else _WORDS[m["ones"].lower()]
            found.add(_WORDS[m["tens"].lower()] + ones)
        else:
            found.add(1 if m["one"] else _WORDS[m["word"].lower()])
    return found


def _decimal(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def values_in(text: str) -> set[Decimal]:
    """Every number of the text as written, and its full size after "lakh" or "million"."""
    found = set()
    for m in _VALUE.finditer(text):
        value = _decimal(m[1])
        found.add(value)
        if m[2]:
            found.add(value * _SCALE[m[2].lower()])
    return found | {Decimal(n) for n in number_words(text)}


def _places(text: str) -> int:
    return len(text.partition(".")[2])


def rounds_to(value: Decimal, written: str) -> bool:
    """`written` is `value`, exactly or rounded the way it is written: 33.75 as "33.8" or
    "34" (or cut to "33"), 42778.95 as "42,800"."""
    shown = _decimal(written)
    step = Decimal(1).scaleb(-_places(written))
    if abs(value - shown) < step and (step == 1 or abs(value - shown) <= step / 2 + step / 1000):
        return True
    zeros = len(written) - len(written.rstrip("0")) if "." not in written else 0
    size = Decimal(10) ** zeros
    return zeros >= 2 and shown >= 10 * size and abs(value - shown) <= size / 2


# --- "a + b = c" -------------------------------------------------------------------------------

_SPACE = re.compile(r"\s*")
_NUM = re.compile(
    rf"(?:{_CURRENCY}\s*)?({_DIGITS})\s*(%|percent\b|per cent\b)?"
    # the unit written after a number: "6 units", "5,894.90 INR lakh"
    r"(?:\s*(?!of\b|x\b|is\b|are\b|and\b|plus\b|minus\b|times\b)[A-Za-z][A-Za-z/.]{0,14}){0,3}",
    re.I,
)
_PLUS_MINUS = re.compile(r"[+\-\u2212\u2013]|plus\b|minus\b", re.I)
_TIMES = re.compile(r"[x\u00d7*/\u00f7]|of\b|times\b", re.I)
_EQUALS = re.compile(r"=|\u2248|is\b|equals\b", re.I)


class _NoExpression(Exception):
    pass


class _Reader:
    """Reads one expression from a place in the text: + - x / of ( ) and numbers."""

    def __init__(self, text: str, at: int) -> None:
        self.text, self.at = text, at
        self.inputs: list[Decimal] = []
        self.operations = 0

    def _skip(self) -> None:
        self.at = _SPACE.match(self.text, self.at).end()

    def _next(self, pattern: re.Pattern) -> re.Match | None:
        start = self.at
        self._skip()
        found = pattern.match(self.text, self.at)
        if not found:
            self.at = start
            return None
        self.at = found.end()
        return found

    def sum(self) -> Decimal:
        value = self.product()
        while sign := self._next(_PLUS_MINUS):
            other = self.product()
            self.operations += 1
            value = value + other if sign[0].lower() in ("+", "plus") else value - other
        return value

    def product(self) -> Decimal:
        value = self.factor()
        while sign := self._next(_TIMES):
            other = self.factor()
            self.operations += 1
            value = value / other if sign[0] in "/\u00f7" else value * other
        return value

    def factor(self) -> Decimal:
        self._skip()
        if self.text.startswith("(", self.at):
            self.at += 1
            value = self.sum()
            self._skip()
            if not self.text.startswith(")", self.at):
                raise _NoExpression
            self.at += 1
            return value
        found = _NUM.match(self.text, self.at)
        if not found:
            raise _NoExpression
        self.at = found.end()
        number = _decimal(found[1])
        self.inputs.append(number)
        return number / _HUNDRED if found[2] else number


@dataclass
class Checked:
    """The sums of a text: the right results as written, their inputs, the wrong results."""

    results: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    inputs: set[Decimal] = field(default_factory=set)


def _constants(text: str) -> set[Decimal]:
    """Numbers a sum may use without a source: 100 for percent, months in a year ..."""
    found = {_HUNDRED}
    for words, numbers in (
        (r"month|year|annual", (12,)),
        (r"week|day", (7,)),
        (r"hour|minute|day|second", (24, 60)),
    ):
        if re.search(words, text, re.I):
            found |= {Decimal(n) for n in numbers}
    return found


def checked_sums(text: str, known: Iterable[Decimal]) -> Checked:
    """The sums the text shows ("a - b = c") whose inputs are known and whose result is
    right. The result of one sum may be used by the next."""
    text = text.replace("**", "")  # bold, not a power
    allowed = set(known) | _constants(text)
    out = Checked()
    at = 0
    starts = [m.start() for m in re.finditer(rf"\(|{_CURRENCY}\s*\d|(?<![\w.,])\d", text)]
    for start in starts:
        if start < at:
            continue
        reader = _Reader(text, start)
        try:
            value = reader.sum()
        except (_NoExpression, DivisionByZero, InvalidOperation):
            continue
        if not reader.operations or not all(i in allowed for i in reader.inputs):
            continue
        while reader._next(_EQUALS):
            reader._skip()
            shown = _NUM.match(text, reader.at)
            if not shown:
                break
            percent = bool(shown[2])
            if not (
                rounds_to(abs(value), shown[1])
                or (percent and rounds_to(abs(value) * _HUNDRED, shown[1]))
            ):
                out.wrong.append(shown[1])
                break
            out.results.append(shown[1])
            out.inputs |= set(reader.inputs)
            allowed.add(_decimal(shown[1]))
            at = reader.at = shown.end()
    return out


_CHANGE_WORD = re.compile(
    r"\b(?:increas|decreas|differ|chang|total|sum|more|less|higher|lower|rose|fell|grew|growth|"
    r"drop|gap|together|combined|up by|down by|sav)\w*",
    re.I,
)


def implied_sums(text: str, stated: Sequence[Decimal]) -> list[str]:
    """ "It rose by 42,778.95" without the working: right when it is the difference, the sum or
    the percent change of two numbers the answer itself states (and which were checked). Only
    numbers with three digits or more, or a percentage: a small one could fit by chance."""
    if not _CHANGE_WORD.search(text) or not 2 <= len(stated) <= 12:
        return []
    pairs = [(a, b) for a in stated for b in stated if a > b > 0]
    found = []
    for m in re.finditer(rf"(?<![\w.,])({_DIGITS})(?!\d)\s*(%|percent\b|per cent\b)?", text):
        written, value = m[1], _decimal(m[1])
        if value in stated:
            continue
        if m[2]:
            fits = any(
                rounds_to(change * _HUNDRED, written)
                for a, b in pairs
                for change in ((a - b) / b, (a - b) / a)
            )
        else:
            digits = len(re.sub(r"\D", "", written))
            fits = digits >= 3 and any(value in (a - b, a + b) for a, b in pairs)
        if fits:
            found.append(written)
    return found


_ASKED = (
    ("+", re.compile(r"\b(?:total|sum|combined?|altogether|together|add(?:ed)?|plus)\b", re.I)),
    ("-", re.compile(r"\b(?:difference|subtract|minus|gap|how many (?:more|less|fewer))\b", re.I)),
    ("/", re.compile(r"\b(?:average|mean)\b", re.I)),
)
_ASKED_NUMBER = re.compile(rf"(?<![\w.,/:-])(?:{_CURRENCY}\s*)?({_DIGITS})(?![\w]|[./:-]\d)", re.I)
_NAME_NUMBER = re.compile(
    r"\b(?:circular|notification|notice|order|page|section|rule|clause|no)"
    r"\.?\s*(?:no\.?\s*)?$|\b(?:january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\s*$",
    re.I,
)
_SEMESTER_NUMBER = re.compile(r"\b(?:semester|sem|year)\s*$", re.I)
_MONTH_AFTER = re.compile(
    r"\s*(?:st|nd|rd|th)?\s*(?:of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I
)


def asked_sums(question: str) -> list[str]:
    """D83: the sums the student asks for with their own numbers, worked out by code: "odd has
    96 working days and even has 91, give the total and the difference" -> ["96 + 91 = 187",
    "96 - 91 = 5"]. [] when the numbers come from the documents, or are years and dates."""
    numbers = []
    for m in _ASKED_NUMBER.finditer(question):
        before, after = question[: m.start()], question[m.end() :]
        year = len(m[1]) == 4 and m[1].startswith(("19", "20"))
        # "semester 7" is a name, "the even semester 91" is a count
        ordinal = _SEMESTER_NUMBER.search(before) and _decimal(m[1]) <= 12
        if not (year or ordinal or _NAME_NUMBER.search(before) or _MONTH_AFTER.match(after)):
            numbers.append(m[1])
    if not 2 <= len(numbers) <= 6:
        return []
    values = [_decimal(n) for n in numbers]
    out = []
    for sign, words in _ASKED:
        if not words.search(question):
            continue
        if sign == "+":
            if len(values) > 2 and max(values) * 2 == sum(values):
                continue  # D94: "15% and 10%, can I get 25% in total?" gives the sum itself
            out.append(f"{' + '.join(numbers)} = {sum(values):,}")
        elif sign == "-" and len(values) == 2:
            pair = sorted(zip(values, numbers, strict=True), reverse=True)
            out.append(f"{pair[0][1]} - {pair[1][1]} = {pair[0][0] - pair[1][0]:,}")
        elif sign == "/":
            mean = (sum(values) / len(values)).quantize(Decimal("0.01")).normalize()
            out.append(f"({' + '.join(numbers)}) / {len(values)} = {mean:,f}")
    return out


def unsaid_sums(sums: Sequence[str], answer: str) -> list[str]:
    """Those whose result the answer does not say."""
    said = values_in(answer)
    return [s for s in sums if _decimal(s.rpartition("= ")[2]) not in said]


def unknown_decimals(text: str, known: set[Decimal]) -> list[str]:
    """Decimal numbers of the text that are not one of the known values: "9.1" must not pass
    because a source has a 9 and a 1 somewhere. Rounding a known value is fine."""
    return [
        m[1]
        for m in _DECIMAL.finditer(text)
        if _decimal(m[1]) not in known and not any(rounds_to(v, m[1]) for v in known)
    ]
