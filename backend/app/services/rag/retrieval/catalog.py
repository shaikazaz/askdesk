"""Document catalog for list questions (SPEC D13): "which circulars came in November 2026?"

Chunks hold the text of documents, not the list of documents, so a question about which
documents exist is answered from a catalog: title, date and type of every document the
asker may see, read through permissions.document_filter (the one permission filter, D1).
It is added to the answer context as one extra source the model may cite.

A month or year in the question ("November 2026", "in 2027") narrows the catalog to the
documents dated then; otherwise the newest CATALOG_MAX_ENTRIES are listed.
"""

import datetime as dt
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document
from app.services.authentication.permissions import Viewer, document_filter
from app.services.rag.query.dates import MONTHS

CATALOG_TITLE = "Document catalog"
CATALOG_MAX_ENTRIES = 60

# Plural: "which circulars ...?" lists; "what does Circular 10 say?" asks about one.
_DOC_WORDS = (
    r"circulars|notifications|notices|documents|docs|announcements|policies|"
    r"guidelines|calendars|rules|regulations|orders|memos|files"
)
_LIST_START = re.compile(r"^\s*(?:please\s+)?(?:list|show|name|give|tell me|enumerate)\b", re.I)
_ASKING = r"which|what|how many|any|all|latest|recent|new"
_WHICH_DOCS = re.compile(
    rf"\b(?:{_ASKING})\b(?:\s+\w+){{0,3}}?\s+(?:{_DOC_WORDS})\b",
    re.I,
)
_ISSUED_IN = re.compile(
    r"\b(?:came|issued|published|released|sent|announced|declared|uploaded)\b.{0,30}"
    rf"\b(?:in|on|during|this|last)\b\s+(?:{'|'.join(MONTHS)}|\d{{4}}|month|week|year)",
    re.I,
)
_MONTH_YEAR = re.compile(rf"\b({'|'.join(MONTHS)})\b\s*,?\s*(\d{{4}})?", re.I)
_YEAR = re.compile(r"\b(20\d{2})\b")
_TYPES = (
    ("circular", "Circular"),
    ("notification", "Notification"),
    ("notice", "Notice"),
    ("calendar", "Academic calendar"),
    ("holiday", "Holiday list"),
    ("policy", "Policy"),
    ("guideline", "Guidelines"),
    ("rule", "Rules"),
    ("code of conduct", "Rules"),
    ("timeline", "Timeline"),
    ("faq", "Questions and answers"),
    ("questions and answers", "Questions and answers"),
)


@dataclass(frozen=True)
class CatalogEntry:
    title: str
    doc_date: dt.date | None
    kind: str
    document_id: uuid.UUID | None = None


_LIST_WORD = re.compile(r"^\s*(?:please\s+)?(?:list|enumerate)\b", re.I)
_ANY_DOC_WORD = re.compile(
    r"\b(?:circular|notification|notice|document|doc|announcement|policy|policies|guideline|"
    r"calendar|rule|regulation|order|memo|file)s?\b",
    re.I,
)


def is_list_question(question: str) -> bool:
    # 9C2 SE1: "tell me / give / show" alone is not a list question: "Tell me who won the
    # cricket world cup" skipped the weak-search gate and reached the LLM. Only with a
    # document word ("show the circulars of November") does it ask for a list.
    starts_a_list = bool(
        _LIST_WORD.search(question)
        or (_LIST_START.search(question) and _ANY_DOC_WORD.search(question))
    )
    return bool(starts_a_list or _WHICH_DOCS.search(question) or _ISSUED_IN.search(question))


def document_type(title: str) -> str:
    lower = title.lower()
    return next((label for word, label in _TYPES if word in lower), "Document")


def _is_month(match: re.Match, question: str) -> bool:
    """ "may" counts as May only when written "May", or with a year, or after in/of/during."""
    if match.group(1).lower() != "may" or match.group(2) or match.group(1) == "May":
        return True
    before = question[: match.start()].lower().split()
    return bool(before) and before[-1] in ("in", "of", "during", "since", "till", "until")


def date_range(question: str, today: dt.date) -> tuple[dt.date, dt.date] | None:
    """A month ("November 2026"; "in November" = the latest November up to today) or a year
    in the question. 9C2 SE6: the verb "may" is not the month May, and "December" asked in
    January is last December (the catalog lists documents already issued)."""
    match = next((m for m in _MONTH_YEAR.finditer(question) if _is_month(m, question)), None)
    if match:
        month = MONTHS.index(match.group(1).lower()) + 1
        if match.group(2):
            year = int(match.group(2))
        else:
            year = today.year if month <= today.month else today.year - 1
        first = dt.date(year, month, 1)
        last = (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        return first, last
    year = _YEAR.search(question)
    if year:
        y = int(year.group(1))
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    return None


async def build_catalog(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    today: dt.date,
    *,
    preview_drafts: bool = False,
) -> list[CatalogEntry]:
    query = select(Document.title, Document.doc_date, Document.id).where(
        document_filter(viewer, preview_drafts=preview_drafts)
    )
    window = date_range(question, today)
    if window is not None:
        query = query.where(Document.doc_date.between(*window))
    rows = await session.execute(
        query.order_by(Document.doc_date.desc().nulls_last(), Document.title).limit(
            CATALOG_MAX_ENTRIES
        )
    )
    return [CatalogEntry(t, d, document_type(t), i) for t, d, i in rows.all()]


def catalog_text(entries: list[CatalogEntry], question: str, today: dt.date) -> str:
    window = date_range(question, today)
    if window is not None:
        head = (
            f"Documents dated {window[0].isoformat()} to {window[1].isoformat()} "
            f"that you can see ({len(entries)}):"
        )
    else:
        head = f"Documents you can see, newest first ({len(entries)}):"
    lines = [head]
    for e in entries:
        date = e.doc_date.isoformat() if e.doc_date else "no date"
        lines.append(f"- {e.title} · {date} · {e.kind}")
    if not entries:
        lines.append("- none")
    return "\n".join(lines)
