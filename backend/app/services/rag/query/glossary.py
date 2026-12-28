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
from app.services.authentication.permissions import Viewer, visible_chunks

MAX_TERMS = 300  # per workspace
TERM_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.' &/-]{0,39}$")


@dataclass(frozen=True)
class Expansion:
    text: str
    used: list[tuple[str, str]]  # (term, meaning) found in the question


def term_key(term: str) -> str:
    return " ".join(term.split()).lower()


# Everyday English words that are also branch or office abbreviations.
_EVERYDAY = frozenset(
    [
        "me",
        "it",
        "is",
        "am",
        "as",
        "us",
        "or",
        "an",
        "in",
        "on",
        "at",
        "be",
        "do",
        "go",
        "he",
        "hi",
        "if",
        "my",
        "no",
        "of",
        "so",
        "to",
        "up",
        "we",
        "ok",
        "all",
        "and",
        "are",
        "can",
        "for",
        "not",
        "the",
        "was",
        "who",
        "why",
        "how",
        "may",
        "art",
        "arts",
        "bio",
        "law",
        "man",
        "new",
        "old",
        "ever",
    ]
)


def is_caps_term(term: str) -> bool:
    """ "ME", "IT", "IS": capitals that are also everyday words. Matched only as capitals
    (9C2 SE3): in "tell me the fee" the word "me" is not Mechanical Engineering. Other
    abbreviations ("OD", "ML") still match in any case, as students type them."""
    letters = [ch for ch in term if ch.isalpha()]
    caps = bool(letters) and all(ch.isupper() for ch in letters)
    return caps and term.lower() in _EVERYDAY


def _pattern(term: str) -> re.Pattern:
    words = [re.escape(w) for w in term.split()]
    flags = 0 if is_caps_term(term) else re.IGNORECASE
    return re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])", flags)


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
        at, size = match.end(), len(insert)
        text = text[:at] + insert + text[at:]
        # 9C2 SE7: every span at or after the insertion point moves by its size (before,
        # the end of a later span moved twice and covered the next term, which was skipped)
        taken = [(a + size if a >= at else a, b + size if b >= at else b) for a, b in taken]
        taken.append((match.start(), at + size))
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
        if not await session.scalar(select(func.numnode(query))):
            # 9C2 SE3: a stop word ("ME", "IT") gives an empty query that matches nothing,
            # so the term looked unused everywhere. Look for the term itself (as capitals).
            flags = "" if is_caps_term(term) else "(?i)"
            match = Chunk.content.op("~")(flags + r"\m" + re.escape(term) + r"\M")
        else:
            match = Chunk.tsv.op("@@")(query)
        used = await session.scalar(
            select(
                exists(
                    visible_chunks(viewer, preview_drafts=preview_drafts)
                    .where(match)
                    .with_only_columns(Chunk.id)
                )
            )
        )
        if not used:
            out.append((term, meaning))
    return out
