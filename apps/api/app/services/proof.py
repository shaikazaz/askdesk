"""D97: the source of a sentence whose number is right but whose marker is missing or wrong.

A small AI wrote "a review can be asked for within 30 days [S8]", and the 30 days stand in the
next piece of the same section. The check hid the right answer. Here code looks for the one
sentence of the sources that says it: every number with its unit ("3 days" and "three (3)
days"), most of the other words, and the same yes or no. Its source becomes the marker. Nothing
is added to the answer, and every other check still follows."""

import re
from collections.abc import Mapping

from app.services.context import Source
from app.services.grounding import (
    NOT_IN_DOCUMENTS,
    better_source,
    move_markers_before_stop,
    split_sentences,
)
from app.services.plan import words_of
from app.services.quoted_rule import sentences_of

ENOUGH = 0.6  # of the words of the answer
MIN_WORDS = 3
NEARLY_ALL, MIN_OWN = 0.75, 4  # a sentence without a number must follow the source closely
# how the answer talks about the number, not what it is about
_FRAME = words_of("time limit period deadline maximum minimum ask asked asking given allowed")

_SMALL = (
    *("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"),
    *("eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen"),
    *("eighteen", "nineteen", "twenty"),
)
_WORD_NUMBER = {w: i for i, w in enumerate(_SMALL, 1)} | {
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "ninety": 90,
}
_NUMBER = rf"\d[\d,]*(?:\.\d+)?|{'|'.join(sorted(_WORD_NUMBER, key=len, reverse=True))}"
_UNIT = r"days?|weeks?|months?|years?|hours?|minutes?|times|semesters?"
_AMOUNT = re.compile(
    rf"\b({_NUMBER})\)?\s*(?:\(\s*\d+\s*\)\s*)?(?:(?:working|calendar|full)\s+)?({_UNIT})\b"
    rf"|(?:\b(?:inr|rs)\b\.?|\u20b9)\s*(\d[\d,]*)|(\d[\d,]*)\s*/-|(\d+(?:\.\d+)?)\s*(?:%|percent\b)",
    re.I,
)
_NO = re.compile(r"\b(?:no|not|never|cannot|without|nor)\b|n't\b", re.I)
_MARKER = re.compile(r"\s*\[S\d+\]")
# "This is stated in the Code of Conduct [S7] where it says": a pointer, not an answer
_POINTER = re.compile(
    r"^(?:this|it|that)\s+(?:is|was|information is)\s+(?:stated|mentioned|found|given|specified|"
    r"written)\s+in\b[^:]*(?:,?\s*where\s+it\s+(?:says|states|reads)\b.*)?$",
    re.I | re.S,
)


def _value(text: str) -> float:
    return float(_WORD_NUMBER.get(text.lower()) or text.replace(",", ""))


def amounts_in(text: str) -> set[tuple[float, str]]:
    """Every number with its unit: (30, "day"), (10000, "money"), (75, "%")."""
    out = set()
    for m in _AMOUNT.finditer(text):
        if m[1]:
            out.add((_value(m[1]), m[2].lower().removesuffix("s")))
        elif money := m[3] or m[4]:
            out.add((_value(money), "money"))
        else:
            out.add((_value(m[5]), "%"))
    return out


def _bare_numbers(text: str) -> set[float]:
    return {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def proving_source(unit: str, sources: Mapping[int, Source]) -> int | None:
    """The source with a sentence that says the same as `unit`; None when none does, or when
    the unit has a number without a unit (a date, a count: other checks know those). Without
    any number nearly every word must stand there."""
    said = _MARKER.sub("", unit)
    amounts = amounts_in(said)
    if _bare_numbers(said) - {n for n, _ in amounts}:
        return None
    enough, least = (ENOUGH, MIN_WORDS) if amounts else (NEARLY_ALL, MIN_OWN)
    words = {w for w in words_of(said) if not re.search(r"\d", w)} - set(_WORD_NUMBER) - _FRAME
    if len(words) < least:
        return None
    best: tuple[float, int] | None = None
    for n, source in sources.items():
        title = words_of(source.section or "")
        for sentence in sentences_of(source.content):
            if not amounts <= amounts_in(sentence) or _opposite(said, sentence):
                continue
            share = len(words & (words_of(sentence) | title)) / len(words)
            if share >= enough and (best is None or share > best[0]):
                best = (share, n)
    return best[1] if best else None


def _opposite(a: str, b: str) -> bool:
    return bool(_NO.search(a)) != bool(_NO.search(b))


def with_proof(text: str, sources: Mapping[int, Source]) -> str:
    """Every sentence with a number whose cited source does not have it, or without a marker,
    gets the source that proves it. A sentence that only points at a document goes."""
    out = []
    for line in move_markers_before_stop(text).splitlines():
        if NOT_IN_DOCUMENTS.match(line) or line.lstrip().startswith(("|", "#")):
            out.append(line)
            continue
        units, changed = [], False
        for unit in split_sentences(line):
            if _POINTER.match(unit.strip()):
                changed = True
                continue
            cited = [int(n) for n in re.findall(r"\[S(\d+)\]", unit)]
            if len(cited) == 1 and better_source(unit, cited[0], sources):
                units.append(unit)  # a quote: the check of the answer moves it, and counts it
                continue
            has = set().union(*(amounts_in(sources[n].content) for n in cited if n in sources))
            if (not cited or not amounts_in(unit) <= has) and (n := proving_source(unit, sources)):
                body = _MARKER.sub("", unit).rstrip()
                end = body[-1] if body[-1:] in tuple(".!?") else ""
                unit = f"{body[: len(body) - len(end)].rstrip()} [S{n}]{end}"
                changed = True
            units.append(unit)
        out.append(" ".join(units) if changed else line)
    return "\n".join(out).strip()
