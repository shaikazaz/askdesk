"""Glossary (SPEC D8): staff-editable abbreviations and local words per workspace.

A question that uses a term is also searched with the meaning written next to it:
"OD claim deadline" -> "OD (on-duty) claim deadline". Terms match whole words, any case;
longer terms first ("end-sem" before "sem"). The original question is always searched too.

Only terms the documents do not use themselves are expanded (measured: expanding "AY" or
"sem", which the documents already use, only added noise). The check reads the viewer's
chunks through the one permission filter.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, GlossaryTerm
from app.services.permissions import Viewer, visible_chunks

MAX_TERMS = 300  # per workspace
TERM_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.' &/-]{0,39}$")


@dataclass(frozen=True)
class Expansion:
    text: str
    used: list[tuple[str, str]]  # (term, meaning) found in the question


def term_key(term: str) -> str:
    return " ".join(term.split()).lower()


def _pattern(term: str) -> re.Pattern:
    words = [re.escape(w) for w in term.split()]
    return re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])", re.IGNORECASE)


async def load_terms(session: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[str, str]]:
    rows = await session.execute(
        select(GlossaryTerm.term, GlossaryTerm.expansion)
        .where(GlossaryTerm.workspace_id == workspace_id)
        .order_by(GlossaryTerm.term_key)
    )
    return [(t, e) for t, e in rows.all()]


def expand(question: str, terms: Sequence[tuple[str, str]]) -> Expansion:
    """The question with "(meaning)" after the first use of each term."""
    text = question
    used: list[tuple[str, str]] = []
    taken: list[tuple[int, int]] = []  # spans already expanded (a shorter term inside)
    for term, meaning in sorted(terms, key=lambda x: -len(x[0])):
        if meaning.lower() in question.lower():
            continue  # the question already says it
        match = _pattern(term).search(text)
        if match is None or any(a <= match.start() < b for a, b in taken):
            continue
        insert = f" ({meaning})"
        text = text[: match.end()] + insert + text[match.end() :]
        taken = [(a, b + len(insert)) if a > match.start() else (a, b) for a, b in taken]
        taken = [
            (a + len(insert), b + len(insert)) if a > match.end() else (a, b) for a, b in taken
        ]
        taken.append((match.start(), match.end() + len(insert)))
        used.append((term, meaning))
    return Expansion(text, used)


async def unused_terms(
    session: AsyncSession,
    viewer: Viewer,
    terms: Sequence[tuple[str, str]],
    *,
    preview_drafts: bool = False,
) -> list[tuple[str, str]]:
    """The terms whose own words appear in none of the chunks this viewer may see."""
    out = []
    for term, meaning in terms:
        query = func.phraseto_tsquery("english", term)
        used = await session.scalar(
            select(
                exists(
                    visible_chunks(viewer, preview_drafts=preview_drafts)
                    .where(Chunk.tsv.op("@@")(query))
                    .with_only_columns(Chunk.id)
                )
            )
        )
        if not used:
            out.append((term, meaning))
    return out
