"""What code can still say when the small AI finds nothing or changes a quote (DECISIONS D94).

`rule_for`: the sentence of the documents that is about the question, word for word. For
"My attendance is 65%. Can I appeal?" that is "no appeal is considered for students below 60%
attendance", with "65% is more than 60%" worked out by code. No Yes or No: the student reads the
rule itself. `right_ending`: "released in the name of SRM University" when the source goes on
with "... in the name of Faculty supervisor"."""

import math
import re
from collections.abc import Sequence

from app.services.context import Source
from app.services.plan import words_of
from app.services.rows import cells_of
from app.services.verdict import PERCENT

MIN_WORDS, MAX_WORDS = 6, 60
ENOUGH = 0.6  # of the question's words must stand in the sentence
_NEEDS = 3  # and at least so many
_LIMIT = re.compile(
    r"\b(?:minimum|maximum|at\s+least|at\s+most|below|above|not\s+exceed|exceed\w*|up\s*to|"
    r"not\s+more\s+than|less\s+than)\b",
    re.I,
)
_LEAVE = re.compile(r"\b(?:leaves?|miss|bunk|skip|absent|chh?utt?i(?:yan)?)\b", re.I)
_HOW_MANY = re.compile(r"\b(?:how\s+(?:many|much)|kitn[aei])\b", re.I)
_MINIMUM = re.compile(
    r"\b(?:minimum|at\s+least)(?:\s+of)?\s+(\d{1,3}(?:\.\d+)?)\s*%\s*(?:of\s+)?attendance", re.I
)
_WHO = re.compile(r"\b(?:who|whom|whose|kaun|kisk[aei]|kisne)\b", re.I)
_WORD = re.compile(r"[a-z0-9]+")
MIN_RUN = 4
NAME_WORDS = 8
_VERB = re.compile(
    r"\b(?:is|are|was|were|will|shall|should|must|can|cannot|may|has|have|had|appl\w+)\b", re.I
)
_STARTS = re.compile(r"(?:The|No|Any|All|If|Students?|Each|Every)\s+[a-z]")
_FILE = re.compile(r"/\s*\d+\s*/\s*20\d\d")  # "SRM/Off/Policies/31/2023": a letterhead
_ASKS_NUMBER = re.compile(
    r"\b(?:how\s+(?:many|much|often|long|soon|early)|when|kitn[aei]|kab)\b", re.I
)
_NUMBER = re.compile(r"\d|\b(?:one|two|three|four|five|six|once|twice|week|month|day)\b", re.I)
_TOTAL = re.compile(r"\b(?:cumulative|overall|together|altogether|combined|in\s+all)\b", re.I)


def _words(text: str) -> frozenset[str]:
    return words_of(_TOTAL.sub("total", text))


def sentences_of(text: str) -> list[str]:
    """The sentences of a source: wrapped lines are joined, table rows are left out."""
    lines = [x.strip() for x in text.splitlines() if x.strip() and not cells_of(x)]
    # a line that starts like a sentence ends a heading or a list above it
    joined = "".join(f"\n{x}" if _STARTS.match(x) else f" {x}" for x in lines)
    parts = re.split(
        r"(?<=[.?!])\s+(?=[A-Z0-9])|\s*[\u2022\uf0b7\n]\s*|\s+(?=\d{1,2}\.\d{1,2}\)\s)", joined
    )
    parts = [
        re.sub(r"^\W*(?:\(?(?:\d{1,2}\.\d{1,2}|[a-z0-9]{1,2})[.)]\s+)?", "", p).strip()
        for p in parts
    ]
    parts = [re.sub(r"^(?:Therefore|Hence|Thus|Accordingly|However),?\s+", "", p) for p in parts]
    return [p for p in parts if MIN_WORDS <= len(p.split()) <= MAX_WORDS and not _FILE.search(p)]


def _cited(sentence: str, source: Source) -> str:
    end = sentence[-1:] if sentence[-1:] in tuple(".!?") else ""
    said = sentence[: len(sentence) - len(end)].rstrip()
    return f"{said[:1].upper()}{said[1:]} [S{source.n}]."


def _limits(sentence: str) -> list[float]:
    return [
        float(m[1])
        for m in PERCENT.finditer(sentence)
        if _LIMIT.search(sentence[max(0, m.start() - 45) : m.start()])
    ]


def _leaves(question: str, sources: Sequence[Source]) -> str:
    """ "How many leaves can I take?": the documents set an attendance, not a number of leaves."""
    if not (_LEAVE.search(question) and _HOW_MANY.search(question)):
        return ""
    for source in sources:
        for sentence in sentences_of(source.content):
            if m := _MINIMUM.search(sentence):
                rest = 100 - float(m[1])
                if 0 < rest < 100:
                    return (
                        f"{_cited(sentence, source)} 100% - {m[1]}% = {rest:g}%, so at most "
                        f"{rest:g}% of the classes of a course can be missed [S{source.n}]."
                    )
    return ""


def rule_for(question: str, sources: Sequence[Source]) -> str:
    """The rule in the documents' own words, or "": nothing is close enough."""
    if said := _leaves(question, sources):
        return said
    asked = _words(question)
    given = list(dict.fromkeys(float(m[1]) for m in PERCENT.finditer(question)))
    if len(asked) < (2 if given else _NEEDS):
        return ""
    best: tuple[float, str, Source] | None = None
    for source in sources:
        for sentence in sentences_of(source.content):
            if _ASKS_NUMBER.search(question) and not _NUMBER.search(sentence):
                continue
            if not _VERB.search(sentence):
                continue  # a heading or a table read as text
            theirs = _words(sentence)
            shared = asked & theirs
            limits = _limits(sentence) if given else []
            score = len(shared) / len(asked) + (0.3 if limits else 0)
            score += 0.5 if given and "total" in shared else 0  # a limit for the sum
            # the student's number needs a limit; fewer words are enough then
            enough = 2 if limits else max(_NEEDS, math.ceil(ENOUGH * len(asked) - 1e-9))
            if len(shared) >= enough and (best is None or score > best[0] + 1e-9):
                best = score, sentence, source
    if best is None:
        return ""
    _, sentence, source = best
    text = _cited(sentence, source)
    limits = list(dict.fromkeys(_limits(sentence)))
    if given and len(limits) == 1:
        value, limit = max(given), limits[0]
        than = "exactly" if value == limit else "less than" if value < limit else "more than"
        text += f" {value:g}% is {than} {limit:g}% [S{source.n}]."
    return text


_GPA = re.compile(r"\b[cs]?gpa\s*(?:of|is|=|:)?\s*(\d{1,2}(?:\.\d+)?)", re.I)
_NO = re.compile(r"^\W*no\b", re.I)


def second_way(text: str, question: str, sources: Sequence[Source]) -> str:
    """ "No, a CGPA of 8.00 is needed" to a student with 7.5, while the same rule goes on "or
    7.00 with a published paper": a No that hides the way that is open. The whole rule is shown
    instead, without a verdict."""
    given = {float(m[1]) for m in _GPA.finditer(question)}
    if len(given) != 1 or not _NO.match(text):
        return text
    (value,) = given
    for source in sources:
        if f"[S{source.n}]" not in text:
            continue
        rules = [x for x in sentences_of(source.content) if _GPA.search(x)]
        limits = [float(m[1]) for x in rules for m in _GPA.finditer(x)]
        if any(x > value for x in limits) and any(x <= value for x in limits):
            return " ".join(_cited(x, source) for x in rules[:3])
    return text


def _run(said: list[str], source: list[str]) -> tuple[int, int, int]:
    """(length, end in said, end in source) of the longest run of the same words."""
    best = (0, 0, 0)
    for i in range(len(said)):
        for j in range(len(source)):
            k = 0
            while i + k < len(said) and j + k < len(source) and said[i + k] == source[j + k]:
                k += 1
            if k > best[0]:
                best = (k, i + k, j + k)
    return best


def right_ending(text: str, question: str, sources: Sequence[Source]) -> str:
    """For "who" and "whose": an answer that follows a source word for word and then names
    somebody else than the source does becomes the sentence of the source."""
    if not _WHO.search(question) or len(text.split()) > MAX_WORDS:
        return text
    said = _WORD.findall(re.sub(r"\[S\d+\]", " ", text).lower())
    for source in sources:  # all that were found: the AI may not have seen the right one
        for sentence in sentences_of(source.content):
            words = _WORD.findall(sentence.lower())
            length, end, at = _run(said, words)
            name, theirs = said[end:], words[at:]
            if length >= MIN_RUN and name and theirs and not set(name) & set(theirs[:NAME_WORDS]):
                return _cited(sentence, source)
    return text
