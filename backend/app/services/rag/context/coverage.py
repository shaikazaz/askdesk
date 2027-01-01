"""What was NOT read for an answer, said openly (DECISIONS D107).

An answer can only be as complete as what was read. Code knows two gaps and names them:

- pages of the document that the reader could not read (their status:
  services/rag/extraction/quality.py);
- a question for "every ..." about a long document, of which only the closest parts were read.
  For a named word ("every mention of 'attendance'") code looks through the whole document and
  names the pages that the answer does not cite.
"""

import re
from collections.abc import Iterable, Sequence

from app.services.rag.extraction.quality import INCOMPLETE, OCR_REQUIRED, UNREADABLE, WARNINGS

_EVERY = re.compile(
    r"\b(?:find|list|identify|show|give|name|which|what)\b[^.?!]{0,60}\b(?:all|every|each)\b"
    r"|\b(?:every|all)\s+(?:\w+\s+)?(?:mentions?|occurrences?|places?|pages?|references?)\b"
    r"|\bcomplete list\b",
    re.I,
)
_MENTIONS = r"(?:mentions?|occurrences?|references?|appearances?)"
_MENTION_OF = re.compile(
    rf"\b{_MENTIONS}\s+(?:of|to)\s+(?:the\s+(?:word|term|phrase)\s+)?"
    r"[\"\u201c']?([\w][\w &/-]{1,50}?)[\"\u201d']?\s*(?=[.?!,;]|$|\b(?:in|on|with|from|and)\b)",
    re.I,
)
MOST_PAGES = 12  # more are counted, not named


def asks_for_every(question: str) -> bool:
    return bool(_EVERY.search(question))


def word_to_find(question: str) -> str:
    """ "Find every mention of UGAPEC in the rulebook" -> "UGAPEC"; "" for other questions."""
    m = _MENTION_OF.search(question)
    return m[1].strip() if m else ""


def pages_text(pages: Iterable[int]) -> str:
    """ "page 3", "pages 3, 4 and 9"."""
    every = sorted(set(pages))
    shown = [str(p) for p in every[:MOST_PAGES]]
    if len(every) > MOST_PAGES:
        shown.append(f"{len(every) - MOST_PAGES} more")
    if len(shown) == 1:
        return f"page {shown[0]}"
    return f"pages {', '.join(shown[:-1])} and {shown[-1]}"


def _pages_with(document, statuses: Sequence[str]) -> list[int]:
    stored = getattr(document, "extraction", None) or {}
    return [p["page"] for p in stored.get("pages", []) if p.get("status") in statuses]


def unread_note(documents: Iterable) -> str:
    """The pages of these documents that could not be read; "" when all were."""
    notes = []
    for d in documents:
        if pages := _pages_with(d, (UNREADABLE, INCOMPLETE, OCR_REQUIRED)):
            notes.append(
                f"AskDesk could not fully read {pages_text(pages)} of {d.title}. "
                "Open the document to check there too."
            )
    return "\n".join(notes)


def doubtful_note(cited: Iterable[tuple[object, int | None]]) -> str:
    """cited: (document, page) of the sources of the answer. A page that was hard to read is no
    safe proof, so the reader is told to compare it."""
    bad: dict[str, set[int]] = {}
    for document, page in cited:
        if page in _pages_with(document, (WARNINGS, INCOMPLETE)):
            bad.setdefault(document.title, set()).add(page)
    return "\n".join(
        f"The text of {pages_text(pages)} of {title} may have reading mistakes. "
        "Compare it with the document."
        for title, pages in bad.items()
    )


def missed_note(word: str, missed: Sequence[int]) -> str:
    return (
        f'"{word}" also stands on {pages_text(missed)}. This answer does not cover that.'
        if missed
        else ""
    )


PARTS_ONLY = (
    "AskDesk read the parts of this document that are closest to your question, not every page. "
    "There may be more."
)
