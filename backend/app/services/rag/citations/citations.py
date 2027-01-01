"""Citations and NOT_FOUND detection (SPEC D6 decision, E3).

- Markers: [S1], [S2][S3] and grouped forms like [S1, S2] or [S1; S3]. A marker is valid
  only if its number is one of the sources shown to the model; others are removed.
- NotFoundGate: a stream may split NOT_FOUND into pieces ("NOT", "_FO", "UND"). The gate
  holds back the start of the reply while it could still be NOT_FOUND, and releases it as
  soon as it can't be. So the reader never sees a half "NOT_FO" on screen.
- Zero valid citations in a finished answer means "not found" (SPEC E3).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from app.services.rag.generation.calculate import fill_in
from app.services.rag.generation.prompts import NOT_FOUND

# 9G: gpt-oss (the Groq model) sometimes writes 【S7】 (full-width brackets); it is the same marker
# D80: and invisible characters inside the marker, "[\\u200bS3]" (a right answer was hidden).
# Only inside a marker: in Telugu text such characters have a meaning.
_GAP = r"[\s\u200b-\u200d\u2060\ufeff]*"
_GROUP = re.compile(
    rf"[\[\u3010]{_GAP}(S{_GAP}\d+(?:{_GAP}[,;]{_GAP}S?{_GAP}\d+)*){_GAP}[\]\u3011]", re.IGNORECASE
)
_NUMBER = re.compile(r"\d+")
_LEADING_JUNK = " \t\r\n*_\"'`>#"
_SEPARATORS = re.compile(r"[\s_-]+")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([.,;:!?])")
# D80: gpt-oss-20b wrote "04 01 2027" with narrow spaces for the source's 04.01.2027
_SPACED_DATE = re.compile(
    r"(?<![\d./-])(0?[1-9]|[12]\d|3[01])[ \u00a0\u2009\u202f](0?[1-9]|1[0-2])"
    r"[ \u00a0\u2009\u202f]((?:19|20)\d{2})(?!\d)"
)
_DOUBLE_SPACE = re.compile(r"[ \t]{2,}")
# D100: gpt-oss writes "2026\u201127" and "5\u202f%" with special hyphens and spaces
_PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})


@dataclass(frozen=True)
class CitationCheck:
    text: str  # the answer with invalid markers removed and groups split: [S1][S2]
    valid: list[int]  # valid source numbers in order of first use
    invalid: list[int]

    @property
    def has_citations(self) -> bool:
        return bool(self.valid)


def _numbers(group: str) -> list[int]:
    return [int(n) for n in _NUMBER.findall(group)]


def check_citations(text: str, allowed: set[int]) -> CitationCheck:
    valid: list[int] = []
    invalid: list[int] = []

    def replace(match: re.Match) -> str:
        kept = []
        for n in _numbers(match.group(1)):
            if n in allowed:
                kept.append(n)
                if n not in valid:
                    valid.append(n)
            elif n not in invalid:
                invalid.append(n)
        return "".join(f"[S{n}]" for n in dict.fromkeys(kept))

    cleaned = _GROUP.sub(replace, text)
    cleaned = cleaned.replace(NOT_FOUND, "")
    cleaned = _SPACED_DATE.sub(r"\1.\2.\3", cleaned).translate(_PLAIN)
    cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
    cleaned = _DOUBLE_SPACE.sub(" ", cleaned).strip()
    return CitationCheck(text=cleaned, valid=valid, invalid=invalid)


def new_valid_citations(text: str, allowed: set[int], already: set[int]) -> list[int]:
    """Valid numbers in `text` (the answer so far) that were not reported before."""
    found = []
    for match in _GROUP.finditer(text):
        for n in _numbers(match.group(1)):
            if n in allowed and n not in already and n not in found:
                found.append(n)
    return found


def _head(text: str) -> str:
    return _SEPARATORS.sub("_", text.lstrip(_LEADING_JUNK).upper())


_TOKEN = re.compile(r"^[\s*_\"'`>#]*NOT_FOUND", re.IGNORECASE)  # the model's own token
_PHRASE = re.compile(r"^[\s*_\"'`>#]*NOT[\s_-]+FOUND", re.IGNORECASE)


def _decide(text: str) -> bool | None:
    """True = a NOT_FOUND reply, False = an answer, None = can't tell yet (stream).

    9C C6: the token NOT_FOUND counts unless a letter follows it directly ("NOT_FOUNDATION").
    The words "not found" count only when nothing but punctuation follows them, or a
    non-letter comes next: "Not found in the 2026 list, but the 2027 list says ... [S1]" is
    an answer whose cited sentences are kept."""
    for pattern, words in ((_TOKEN, False), (_PHRASE, True)):
        match = pattern.match(text)
        if match is None:
            continue
        rest = text[match.end() :]
        if words:
            rest = rest.lstrip()
            if rest and rest[0] in "*_\"'`":
                rest = rest.lstrip("*_\"'`").lstrip()
        if not rest:
            return None  # the next character decides
        return not rest[0].isalpha()
    return False


_BARE_MARKER = re.compile(r"(?<![\[\w])\(?S(\d{1,2})\)?(?![\]\w])")


def with_brackets(text: str, sources: Mapping[int, str], question: str = "") -> str:
    """ "6 February 2027 - S3" -> "... [S3]" (D104): the AI sometimes forgets the brackets of a
    marker. Not when a source or the question says "S3" (a semester, a room): it may be a fact."""
    own = {
        int(n) for content in [*sources.values(), question] for n in _BARE_MARKER.findall(content)
    }

    def marker(m: re.Match[str]) -> str:
        n = int(m[1])
        return f"[S{n}]" if n in sources and n not in own else m[0]

    return _BARE_MARKER.sub(marker, text)


# D99: "No FOUND [S1]" was shown to a student as the answer
_MISSPELLED = re.compile(r"^\W*(?:no|not)[\s_-]*found\W*(?:\[S\d+\]\W*)*$", re.I)


def looks_not_found(text: str) -> bool:
    if _MISSPELLED.match(text):
        return True
    decided = _decide(text)
    return decided is None or decided  # at the end, a bare "NOT_FOUND" is not found


class NotFoundGate:
    """Feed stream pieces in; get back the text that is safe to show now."""

    def __init__(self) -> None:
        self._held = ""
        self.decided = False
        self.not_found = False

    def feed(self, piece: str) -> str:
        if self.decided:
            return "" if self.not_found else piece
        self._held += piece
        head = _head(self._held)
        if head == "" or NOT_FOUND.startswith(head):
            return ""  # could still become NOT_FOUND: hold it
        if head.startswith(NOT_FOUND):
            decided = _decide(self._held)
            if decided is None:
                return ""  # "NOT_FOUND" so far: the next character decides
            self.decided, self.not_found = True, decided
            if decided:
                return ""
        self.decided = True
        released, self._held = self._held, ""
        return released

    def finish(self) -> str:
        """End of stream: release anything still held (unless it is exactly NOT_FOUND)."""
        if self.decided:
            return ""
        self.decided = True
        if looks_not_found(self._held):
            self.not_found = True
            self._held = ""
            return ""
        released, self._held = self._held, ""
        return released


class LiveText:
    """What the reader may see while the answer is written: nothing of a NOT_FOUND reply, and
    results instead of calculation tags ("{{days: ...}}" is held back until it is complete)."""

    def __init__(self) -> None:
        self._gate = NotFoundGate()
        self._held = ""

    @property
    def not_found(self) -> bool:
        return self._gate.not_found

    @property
    def nothing_shown(self) -> bool:
        return not self._gate.decided or self._gate.not_found

    def feed(self, piece: str) -> str:
        self._held += self._gate.feed(piece)
        opened = self._held.rfind("{")
        opened -= 1 if opened > 0 and self._held[opened - 1] == "{" else 0
        if opened >= 0 and "}}" not in self._held[opened:]:
            ready, self._held = self._held[:opened], self._held[opened:]
        else:
            ready, self._held = self._held, ""
        return fill_in(ready)

    def finish(self) -> str:
        text, self._held = self._held + self._gate.finish(), ""
        return fill_in(text)
