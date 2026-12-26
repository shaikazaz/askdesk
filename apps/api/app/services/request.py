"""What a question asks for, and how it wants the answer (DECISIONS D88).

"Compare the feedback window and the exam registration for both semesters. Give the exact
starting dates, ending dates, and weekdays for all four periods." asks for four records. The
second sentence only says how to show them, but the planner looked for a table row called
"weekdays for all four periods", found none and gave the question to the AI.

So every phrase of a question is one of three things:

- a fact:   it names something ("examination registration"): a table row must be found;
- a form:   all its words say how to show the facts: the ends of a period, weekdays, the order,
            a table, "all four of them";
- judged:   a sentence only a reader can answer ("Which one is longer, and why?").

The document decides in doubt: a word that stands in the name of one of its rows ("Purchase
order") is never a form, and a phrase that only names columns of the found rows ("venue") is
answered by these rows. Nothing here knows a document, a college or a date."""

import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field

Words = Callable[[str], frozenset[str]]

EDGES = frozenset(("start", "end"))
# A closed list on purpose: the layout of an answer, and words that point back at the facts.
_LAYOUT_TEXT = """
    chronological chronologically chronology sequence sequentially sorted sort order ordered
    arrange arranged table tables tabular bullet bullets column columns row rows format formatted
    brief briefly concise concisely short clear clearly precise precisely accurate accurately
    neat neatly page pages number numbers source sources citation citations cite reference
    references display show write state keep
    """
_POINTER_TEXT = """
    weekday weekdays week include includes including mention mentioned provide specify present
    separate separately one two three four five six seven eight nine ten eleven twelve record
    records entry entries item items value values them they these those ones
    """
_COMMAND = re.compile(
    r"^\W*(?:(?:and|also|please|then)\s+)*"
    r"(?:mention|specify|provide|write|include|including|present|display|answer|state(?=\s+the\b))\b",
    re.I,
)
# "present the result in a table": the object of a layout verb is no fact either
_LAID_OUT = re.compile(
    r"\b(?:present|show|display|put|write|give|return|answer)\s+(?:(?:the|your)\s+)?"
    r"(?:results?|answers?|output|comparison|it|them)?\s*(?:in|as)\s+"
    r"(?:an?\s+)?(?:\w+\s+){0,2}(?:table|list|form(?:at)?|points)\b",
    re.I,
)
_TOKEN = re.compile(r"[A-Za-z][A-Za-z'\u2019]*(?![A-Za-z'\u2019]|\s*[\-\u2010-\u2015]\s*[A-Za-z])")
_WEEKDAYS = re.compile(r"\bweek\s?days?\b|\bdays? of the week\b", re.I)
_IN_ORDER = re.compile(
    r"\bchronolog\w*|\b(?:in|by)\s+(?:the\s+)?(?:order of\s+)?dates?(?:\s+order)?\b(?!\s*\d)"
    r"|\b(?:sort\w*|order\w*|arrange\w*)\s+(?:\w+\s+){0,2}by\s+date",
    re.I,
)
_LEAD_IN = re.compile(
    r"^\W*(?:(?:compare|give|list|tell|show|find|me|are|is|was|do|does|the|of|for|and|exact|"
    r"what|when|in)\s+)+",
    re.I,
)
_TAIL = re.compile(
    r"(?:\s+(?:for|in|of|with|both|two|each|every|all|the|odd|even|sem(?:ester)?s?))+\W*$", re.I
)


# D95: a time of day is not a date: "exam timings", "at what time", "how many hours"
_CLOCK = re.compile(
    r"\b(?:(?:exact|daily|exam)\s+)*timings?\b|\b(?:at|from|by)?\s*(?:what|which)\s+(?:exact\s+)?time\b"
    r"|\btime of (?:the )?day\b"
    r"|\b(?:start(?:ing)?|end(?:ing)?|reporting|clock|exact|daily)\s+times?\b"
    r"|\bhow many hours\b|\bkitne baje\b",
    re.I,
)
_TIME_OF_DAY = re.compile(
    r"\b\d{1,2}:\d{2}\b|\b\d{1,2}(?:[.:]\d{2})?\s*(?:a\.?m|p\.?m|hrs|noon)\b"
    r"|(?<![\d.])\d{1,2}\.\d{2}\s*(?:to|[-\u2010-\u2015])\s*\d{1,2}\.\d{2}(?![\d.])",
    re.I,
)
# "when does the even semester begin": the start of a semester is a fact of its own (D95)
_SEMESTER_STARTS = re.compile(
    r"\bsem(?:ester)?s?\s+(?:begin|start|commence|open)s?\b"
    r"|\b(?:start|beginning|commencement|opening)\s+of\s+(?:the\s+)?(?:\w+\s+)?sem(?:ester)?s?\b",
    re.I,
)


def parts_of(question: str) -> list[str]:
    """ "When is A, and what is B?" -> both questions."""
    return [p for p in re.split(r"(?<=[?!])\s+", question) for p in _NEXT_QUESTION.split(p) if p]


def asks_clock(question: str) -> bool:
    return bool(_CLOCK.search(question))


def without_clock(question: str) -> str:
    return " ".join(_CLOCK.sub(" ", question).split())


def has_clock(text: str) -> bool:
    return bool(_TIME_OF_DAY.search(text))


_NEXT_QUESTION = re.compile(
    r",?\s+(?:and|but)\s+(?=(?:also\s+)?(?:when|what|which|how|who|whom|where|why)\b)", re.I
)


_NEXT_PART = re.compile(
    r"(?:\?\s+|[,;]\s*(?:and\s+|also\s+)*|\s+and\s+(?:also\s+)?)"
    r"(?=(?:when|what|which|how|who|is|are|does|do)\b)",
    re.I,
)
_POINTS_BACK = re.compile(r"\b(?:it|its|they|them|their|that|this|these|those|one|longer)\b", re.I)


def whole_parts(question: str) -> list[str]:
    """D98: "When do classes begin, how long is the break, and when is the convocation?" ->
    three questions, each of which can be asked alone; [] when one points back to another."""
    parts = [p.strip(" ,;.?") for p in _NEXT_PART.split(question)]
    parts = [p for p in parts if p]
    alone = len(parts) > 1 and not any(_POINTS_BACK.search(p) for p in parts)
    return parts if alone else []


@dataclass
class Request:
    facts: list[str] = field(default_factory=list)  # phrases to look up
    form: list[str] = field(default_factory=list)  # how to show them
    judged: list[str] = field(default_factory=list)  # sentences left to the AI
    both_ends: bool = False  # "starting and ending dates": one date is not enough
    weekdays: bool = False
    in_order: bool = False


def asked_name(phrase: str) -> str:
    """The phrase as a name: "Compare the hostel fee window" -> "hostel fee window"."""
    return _TAIL.sub("", _LEAD_IN.sub("", phrase)).strip(" .,;:?") or phrase


def wants_order(question: str) -> bool:
    return bool(_IN_ORDER.search(question))


def form_words(words_of: Words, names: Iterable[str] = ()) -> tuple[frozenset, frozenset]:
    """(all words of a layout, those that only point at the facts), without the words that name
    something in this document."""
    known = frozenset().union(*(words_of(n) for n in names))
    pointers = words_of(_POINTER_TEXT) - known
    return (words_of(_LAYOUT_TEXT) - known) | pointers, pointers


def _without(phrase: str, drop: Collection[str], words_of: Words) -> str:
    """ "examination registration open" -> "examination registration" (drop: {"start"})."""

    def keep(m: re.Match) -> str:
        words = words_of(m[0])
        compound = re.match(r"\s+(?:term|sem)", phrase[m.end() :], re.I)  # "end semester exams"
        return " " if words and words <= set(drop) and not compound else m[0]

    return " ".join(_TOKEN.sub(keep, phrase).split())


def read_request(
    question: str,
    *,
    split: re.Pattern,
    sentence: re.Pattern,
    judged: re.Pattern,
    words_of: Words,
    names: Iterable[str],
) -> Request:
    out = Request(
        weekdays=bool(_WEEKDAYS.search(question)),
        in_order=wants_order(question),
    )
    form, pointers = form_words(words_of, names)
    lookup = []
    sentences = []
    for one in filter(str.strip, sentence.split(question)):
        # D95: "when does the semester begin and what is the hostel fee?": the second half is
        # for a reader, the first one is not
        parts = _NEXT_QUESTION.split(one)
        mixed = len({bool(judged.search(p)) for p in parts}) == 2
        sentences += parts if mixed else [one]
    for one in sentences:
        if judged.search(one):
            out.judged.append(one.strip())
        else:
            lookup.append(_LAID_OUT.sub(" ", one))
    bare: set[str] = set()  # "ending dates" alone: an end of every period, not a fact
    edged: set[str] = set()
    phrases = []
    for piece in split.split(" ".join(lookup)):
        phrase = _COMMAND.sub("", piece or "").strip()
        words = words_of(phrase)
        if not words:
            continue
        rest = words - form
        if rest == {"start"} and _SEMESTER_STARTS.search(phrase):
            edged |= rest
            phrases.append(_without(phrase, pointers, words_of))
        elif rest <= EDGES:
            bare |= rest
            out.form.append(phrase.strip(" .,;:?"))
        else:
            edged |= rest & EDGES
            phrases.append(_without(phrase, pointers, words_of))
    if bare and bare | edged == EDGES:
        out.both_ends = True
        phrases = [_without(p, EDGES, words_of) for p in phrases]
    out.facts = [p for p in phrases if words_of(p)]
    return out
