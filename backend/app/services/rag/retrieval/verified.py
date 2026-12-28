"""Serving approved verified answers (SPEC F3, E5, E6).

Used before normal search when the workspace's "verified_matching" flag is on (F3), and
when the LLM can't be used: the daily cap (verified-answers-only mode, E5) or an outage (E6).

A question matches only when it is near-identical to the verified question:
- cosine similarity of the bge-m3 question embeddings >= VERIFIED_MATCH_MIN_SIMILARITY
  (0.965, tuned on near-miss pairs from the pilot documents: see docs/DECISIONS.md), and
- the same numbers on both sides (years, dates, semesters: "holidays 2026" never matches
  "holidays 2027", "closed on 3 November" never matches "4 November"). Number words up to
  twenty and ordinals ("sixth") count as their digits.
The nearest few approved answers are checked, so a near-miss nearest one does not hide a
real match behind it.

Permission (SPEC D1): an answer is skipped if any of its source documents is not visible
to the viewer (draft, staff-only for members, replaced, unpublished), using the one filter.
An answer with no source left, a knowledge gap, or any status but approved is never served.
"""

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import and_, exists, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, VerifiedAnswer, VerifiedAnswerSource
from app.services.authentication.permissions import Viewer, document_filter

CANDIDATES = 5

_NUMBER_WORDS = {
    word: str(n)
    for n, words in enumerate(
        [
            (),
            ("one", "first"),
            ("two", "second"),
            ("three", "third"),
            ("four", "fourth"),
            ("five", "fifth"),
            ("six", "sixth"),
            ("seven", "seventh"),
            ("eight", "eighth"),
            ("nine", "ninth"),
            ("ten", "tenth"),
            ("eleven", "eleventh"),
            ("twelve", "twelfth"),
            ("thirteen", "thirteenth"),
            ("fourteen", "fourteenth"),
            ("fifteen", "fifteenth"),
            ("sixteen", "sixteenth"),
            ("seventeen", "seventeenth"),
            ("eighteen", "eighteenth"),
            ("nineteen", "nineteenth"),
            ("twenty", "twentieth"),
        ]
    )
    for word in words
}
_TOKEN = re.compile(r"[a-z]+|\d+")


_ROMAN = {
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6,
    "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12,
}  # fmt: skip
_ROMAN_WORD = r"(xii|xi|x|ix|viii|vii|vi|v|iv|iii|ii|i)"
_UNIT = r"(?:sem|semester|year|yr|part|unit|module)"
# 9C2 TR1: "Semester IV" vs "Semester VI", "II year" vs "III year" (only next to these words,
# so the pronoun "I" never counts)
_ROMAN_AFTER = re.compile(rf"\b{_UNIT}[\s.-]*{_ROMAN_WORD}\b", re.I)
_ROMAN_BEFORE = re.compile(rf"\b{_ROMAN_WORD}[\s.-]*{_UNIT}\b", re.I)


def numbers_in(text: str) -> set[str]:
    """Digits, number words and Roman numerals next to sem/year/part as numbers:
    '6th AY 2025-26' -> {'6', '2025', '26'}; 'Semester IV' -> {'4'}."""
    found = {
        str(_ROMAN[m.group(1).lower()])
        for pattern in (_ROMAN_AFTER, _ROMAN_BEFORE)
        for m in pattern.finditer(text)
    }
    for token in _TOKEN.findall(text.lower()):
        if token.isdigit():
            found.add(str(int(token)))  # "03" == "3"
        elif token in _NUMBER_WORDS:
            found.add(_NUMBER_WORDS[token])
    return found


_RELATIVE_PERIOD = re.compile(
    r"\b(?:this|next|last|coming|current|previous)\s+(?:year|sem|semester|term|academic year)\b",
    re.I,
)


def has_relative_date(text: str) -> bool:
    """9C C1: "tomorrow", "next week", "this year"... The answer depends on the day it is
    asked, so a verified answer (fixed text) must never be served for it, nor approved."""
    from app.services.rag.query.dates import resolve_dates  # here: dates is a leaf module

    if _RELATIVE_PERIOD.search(text):
        return True
    return resolve_dates(text, dt.date.today()).found


def key_terms_agree(asked: str, verified: str) -> bool:
    """The near-miss guard: both questions mention exactly the same numbers, and neither
    depends on today's date ("Is tomorrow a holiday?" asked on two days, 9C C1)."""
    if has_relative_date(asked) or has_relative_date(verified):
        return False
    return numbers_in(asked) == numbers_in(verified)


@dataclass(frozen=True)
class VerifiedMatch:
    id: uuid.UUID
    question: str
    answer: str
    similarity: float
    sources: list[dict] = field(default_factory=list)  # title and date of each document
    approved_at: dt.datetime | None = None  # shown as "Verified on 17 Dec 2026" (9C C2)


async def find_verified_answer(
    session: AsyncSession,
    viewer: Viewer,
    vector: Sequence[float] | None,
    *,
    min_similarity: float,
    asked: str | None = None,
) -> VerifiedMatch | None:
    """The approved answer for a near-identical question, or None. `asked` is the
    question text for the number guard (None skips it: only for lookups by vector)."""
    if vector is None:
        return None
    hidden_source = exists(
        select(VerifiedAnswerSource.document_id)
        .join(Document, Document.id == VerifiedAnswerSource.document_id)
        .where(
            VerifiedAnswerSource.verified_answer_id == VerifiedAnswer.id,
            not_(document_filter(viewer)),
        )
    )
    any_source = exists(
        select(VerifiedAnswerSource.document_id).where(
            VerifiedAnswerSource.verified_answer_id == VerifiedAnswer.id
        )
    )
    distance = VerifiedAnswer.question_embedding.cosine_distance(list(vector))
    rows = (
        await session.execute(
            select(VerifiedAnswer, (1 - distance).label("similarity"))
            .where(
                and_(
                    VerifiedAnswer.workspace_id == viewer.workspace_id,
                    VerifiedAnswer.status == "approved",
                    VerifiedAnswer.is_knowledge_gap.is_(False),
                    VerifiedAnswer.question_embedding.is_not(None),
                    any_source,
                    not_(hidden_source),
                )
            )
            .order_by(distance)  # 9C2 SE4: distance only, so an index can be used
            .limit(CANDIDATES)
        )
    ).all()
    rows = sorted(rows, key=lambda r: (-float(r[1]), str(r[0].id)))
    for answer, similarity in rows:
        if float(similarity) < min_similarity:
            break  # ordered by distance: the rest are further away
        if asked is not None and not key_terms_agree(asked, answer.question):
            continue
        return VerifiedMatch(
            id=answer.id,
            question=answer.question,
            answer=answer.answer,
            similarity=float(similarity),
            sources=await _source_list(session, answer.id),
            approved_at=answer.approved_at,
        )
    return None


async def _source_list(session: AsyncSession, answer_id: uuid.UUID) -> list[dict]:
    rows = await session.execute(
        select(Document.id, Document.title, Document.doc_date)
        .join(VerifiedAnswerSource, VerifiedAnswerSource.document_id == Document.id)
        .where(VerifiedAnswerSource.verified_answer_id == answer_id)
        .order_by(Document.title)
    )
    return [
        {
            "document_id": str(doc_id),
            "title": title,
            "doc_date": doc_date.isoformat() if doc_date else None,
        }
        for doc_id, title, doc_date in rows.all()
    ]
