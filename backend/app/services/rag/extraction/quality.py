"""How well was each page of a PDF read? (D106)

The reader (parsing.py) says how it read a page; this module looks at the text that came out.
Every page gets one status and, when something is wrong, notes in words that staff understand.
The checks are simple counts. They can find text that looks damaged; they cannot prove that a
page was read perfectly, so staff still see the draft before they publish it.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

OK = "ok"  # successfully extracted
WARNINGS = "warnings"  # extracted, but something looks wrong
OCR_REQUIRED = "ocr_required"  # a scan, and OCR is turned off
INCOMPLETE = "incomplete"  # a part of the page is missing
UNREADABLE = "unreadable"  # nothing could be read
STATUSES = (OK, WARNINGS, OCR_REQUIRED, INCOMPLETE, UNREADABLE)  # from good to bad

MIN_WORDS = 40  # a shorter text says too little about its quality
_WORD = re.compile(r"[^\W\d_]+")
# the most common English words: real English text has them everywhere, damaged text has none
_COMMON = set(
    re.findall(
        r"\w+",
        """the of and to in a is for be are or on by with as at from that this will shall may not an
    it all any if must can has have was were which who their his her its he she they you your
    should students student no than more one up per each after before other under""",
    )
)
_REPEATED_WORDS = 12  # a passage of this many words, printed 3 times, is a reading mistake


@dataclass
class PageReport:
    page: int
    status: str = OK
    method: str = "text"  # "text", "ocr" or "none"
    notes: list[str] = field(default_factory=list)

    def add(self, status: str, note: str) -> None:
        """The worst status wins; every note is kept."""
        self.status = max(self.status, status, key=STATUSES.index)
        if note not in self.notes:
            self.notes.append(note)

    def as_dict(self) -> dict:
        return {
            "page": self.page,
            "status": self.status,
            "method": self.method,
            "notes": self.notes,
        }


def common_share(text: str) -> float:
    """The share of very common English words: about 0.4 in normal text."""
    words = _WORD.findall(text.lower())
    return sum(w in _COMMON for w in words) / len(words) if words else 0.0


def looks_garbled(text: str) -> bool:
    """Plenty of words and hardly a common one: a font with a wrong letter table ("Wkh vwxghqw"),
    or another language, or a list of names. So it is only a reason to look twice."""
    words = _WORD.findall(text)
    latin = sum(w.isascii() for w in words)
    return latin >= MIN_WORDS and latin > 0.5 * len(words) and common_share(text) < 0.02


def is_better_reading(new: str, old: str) -> bool:
    """OCR replaces a text only when it is clearly real English and the old one is not."""
    return common_share(new) >= max(0.08, 3 * common_share(old))


def check_text(report: PageReport, texts: Sequence[str], rows: Sequence[str] = ()) -> None:
    """Adds what looks wrong in the text of one page. rows: its table rows; they may share a
    long label ("Department of ..."), so only the normal text is checked for repeats."""
    text = "\n".join([*texts, *rows])
    words = _WORD.findall(text)
    if len(words) >= MIN_WORDS:
        single = sum(len(w) == 1 and w.isascii() for w in words)
        if single > 0.3 * len(words):
            report.add(WARNINGS, "Many words are broken into single letters.")
        elif looks_garbled(text):
            report.add(
                WARNINGS, "The text has almost no common English words. Check it before publishing."
            )
    passages = Counter()
    for line in {t.strip(): None for t in texts}:  # each different block or row once
        passages.update(_passages(line))
    if passages and max(passages.values()) >= 3:
        report.add(WARNINGS, "The same passage was read several times.")


def _passages(text: str) -> set[tuple[str, ...]]:
    words = text.lower().split()
    n = _REPEATED_WORDS
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def summary(reports: Sequence[PageReport]) -> dict | None:
    """What is stored with the document: a count of every status, and the pages that need a
    look. None for a Word file (it has no fixed pages)."""
    if not reports:
        return None
    return {
        "counts": dict(Counter(r.status for r in reports)),
        "ocr_pages": sum(r.method == "ocr" for r in reports),
        "pages": [r.as_dict() for r in reports if r.status != OK or r.notes],
    }
