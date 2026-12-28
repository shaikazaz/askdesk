"""Two editions of one document, both published (DECISIONS D83).

"Amended Academic Calendar AY 2026-27" beside "Academic Calendar AY 2026-27": the older one
leaves the ranking, so an old date is never given as today's, unless the question is about the
old edition itself. (The clean way is to upload the amended file as a new version, SPEC B5.)
"""

import datetime as dt
import re
from collections.abc import Sequence

from app.services.rag.query.focus import academic_years_in
from app.services.rag.retrieval.search import SearchHit

_VERSION_WORD = re.compile(r"\b(?:amended|revised|updated|corrected|final|new|v\d+)\b", re.I)
_ASKS_OLD = re.compile(
    r"\b(?:original|old|older|earlier|previous)\s+(?:\w+\s+){0,2}"
    r"(?:calendar|version|edition|schedule|circular|document|dates?|notice|one)\b"
    r"|\bwhat (?:has |was |is |have )?changed\b|\bun-?amended\b"
    r"|\bbefore the (?:amend\w*|revision|change)\b",
    re.I,
)


def asks_for_old(question: str) -> bool:
    return bool(_ASKS_OLD.search(question))


def _same_paper(title: str) -> tuple[str, frozenset[int]]:
    """The title without its version words, and its academic years."""
    words = re.findall(r"[a-z]{3,}", _VERSION_WORD.sub(" ", title).lower())
    return " ".join(w for w in words if w != "for"), frozenset(academic_years_in(title))


def older_editions(documents: Sequence) -> set:
    """The ids of documents with a newer, amended edition beside them."""
    old = set()
    for d in documents:
        for other in documents:
            newer = (other.doc_date or dt.date.min) > (d.doc_date or dt.date.min)
            same = _same_paper(other.title or "") == _same_paper(d.title or "")
            has_year = bool(_same_paper(d.title or "")[1])
            if newer and same and has_year and _VERSION_WORD.search(other.title or ""):
                old.add(d.id)
    return old


def current_editions(question: str, hits: Sequence[SearchHit]) -> list[SearchHit]:
    if asks_for_old(question):
        return list(hits)
    old = older_editions(list({h.document.id: h.document for h in hits}.values()))
    return [h for h in hits if h.document.id not in old]
