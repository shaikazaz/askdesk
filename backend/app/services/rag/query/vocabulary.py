"""Typo matching (SPEC D7): a per-workspace vocabulary and spelling correction.

Vocabulary: every word (3-40 letters, lower case) of the chunks a MEMBER may see, i.e.
published documents with visibility "everyone", read through permissions.visible_chunks()
(the one permission filter, SPEC D1). Draft and staff-only words never enter it, so a
correction can never reveal them. It is rebuilt in the same transaction whenever that set
of documents changes (publish, replace, unpublish, delete, visibility change, reprocess).

Correction: a question word of 5+ letters that is not in the vocabulary (and is not an
English stop word, and has no form with the same stem there) is replaced by the closest
vocabulary word that starts with the same letter, is 1 edit away (2 for 7+ letters,
Levenshtein) AND has a trigram similarity of at least TYPO_MIN_SIMILARITY (pg_trgm).
Typos rarely change the first letter, and both limits keep real words safe: "cricket"
never becomes "ticket", "there" never "theme", "Milad" never "mild". Ties: the more
frequent word.
"""

import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field

from sqlalchemy import delete, func, insert, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models import Chunk, SearchTerm
from app.services.authentication.permissions import Viewer, visible_chunks
from app.services.rag.query.query_text import HINGLISH_STOP_WORDS

log = get_logger("app.services.rag.query.vocabulary")

MIN_WORD = 5  # shorter words have too many 1-edit neighbours ("best" / "test")
_WORD = re.compile(r"[A-Za-z]+")


@dataclass(frozen=True)
class TypoFix:
    text: str
    corrections: dict[str, str] = field(default_factory=dict)  # wrong -> right (lower case)


def vocabulary_lock_key(workspace_id: uuid.UUID) -> int:
    """A signed 64-bit number for pg_advisory_xact_lock, the same for one workspace."""
    return int.from_bytes(workspace_id.bytes[:8], "big", signed=True) ^ 0x766F6361  # "voca"


async def refresh_vocabulary(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Rebuild the workspace's vocabulary from what a member can see. Does not commit.

    9C2 SE2: two rebuilds at once (two publishes) both deleted, then both inserted the same
    words: a unique violation and a 500. A transaction-level advisory lock per workspace
    makes the second wait for the first to commit; it then rebuilds from the new state."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": vocabulary_lock_key(workspace_id)}
    )
    await session.execute(delete(SearchTerm).where(SearchTerm.workspace_id == workspace_id))
    member = Viewer(workspace_id=workspace_id, role="member")
    words = (
        visible_chunks(member)
        .with_only_columns(
            func.regexp_split_to_table(func.lower(Chunk.embed_text), "[^a-z]+").label("w")
        )
        .subquery()
    )
    rows = (
        select(literal(workspace_id), words.c.w, func.count())
        .where(func.length(words.c.w).between(3, 40))
        .group_by(words.c.w)
    )
    await session.execute(
        insert(SearchTerm).from_select(["workspace_id", "term", "frequency"], rows)
    )


# Words that need no correction: English stop words (no lexeme) and words whose stem is
# in the vocabulary ("documents" when only "document" is there). The prefix check keeps
# the stem comparison to a few rows.
_KNOWN = text(
    """
    SELECT q.w AS word
    FROM unnest(CAST(:words AS text[])) AS q(w)
    WHERE to_tsvector('english', q.w) = ''::tsvector
       OR EXISTS (
           SELECT 1 FROM search_terms AS t
           WHERE t.workspace_id = :workspace_id
             AND left(t.term, 3) = left(q.w, 3)
             AND to_tsvector('english', t.term) = to_tsvector('english', q.w)
       )
    """
)
_CANDIDATES = text(
    """
    SELECT DISTINCT ON (q.w) q.w AS word, t.term AS term
    FROM unnest(CAST(:words AS text[])) AS q(w)
    JOIN search_terms AS t
      ON t.workspace_id = :workspace_id
     AND left(t.term, 1) = left(q.w, 1)
     AND abs(length(t.term) - length(q.w)) <= 2
    WHERE similarity(t.term, q.w) >= :min_similarity
      AND levenshtein(t.term, q.w) <= CASE WHEN length(q.w) >= 7 THEN 2 ELSE 1 END
    ORDER BY q.w, levenshtein(t.term, q.w), similarity(t.term, q.w) DESC,
             t.frequency DESC, t.term
    """
)


async def correct_typos(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    question: str,
    *,
    min_similarity: float = 0.45,
    known: Collection[str] = (),
) -> TypoFix:
    """The question with misspelled words replaced (case of the first letter kept).
    known: extra words never corrected (glossary terms, SPEC D8)."""
    words = {w.lower() for w in _WORD.findall(question) if len(w) >= MIN_WORD}
    words -= HINGLISH_STOP_WORDS
    words -= {k.lower() for k in known}
    if not words:
        return TypoFix(question)
    in_vocabulary = set(
        (
            await session.execute(
                select(SearchTerm.term).where(
                    SearchTerm.workspace_id == workspace_id, SearchTerm.term.in_(words)
                )
            )
        ).scalars()
    )
    unknown = sorted(words - in_vocabulary)
    if unknown:
        params = {"words": unknown, "workspace_id": workspace_id}
        known_forms = set((await session.execute(_KNOWN, params)).scalars())
        unknown = [w for w in unknown if w not in known_forms]
    if not unknown:
        return TypoFix(question)
    rows = await session.execute(
        _CANDIDATES,
        {"words": unknown, "workspace_id": workspace_id, "min_similarity": min_similarity},
    )
    corrections = {r.word: r.term for r in rows if r.word != r.term}
    if not corrections:
        return TypoFix(question)

    def fix(match: re.Match) -> str:
        word = match.group(0)
        right = corrections.get(word.lower())
        if right is None:
            return word
        return right.capitalize() if word[0].isupper() else right

    return TypoFix(_WORD.sub(fix, question), corrections)


async def unknown_words(session: AsyncSession, workspace_id: uuid.UUID, question: str) -> list[str]:
    """Words (3+ letters) the documents don't know in any form: no vocabulary word, no
    same-stem word, not an English stop word, not Hinglish filler (SPEC D6 skip rule)."""
    words = {w.lower() for w in _WORD.findall(question) if len(w) >= 3}
    words -= HINGLISH_STOP_WORDS
    if not words:
        return []
    in_vocabulary = set(
        (
            await session.execute(
                select(SearchTerm.term).where(
                    SearchTerm.workspace_id == workspace_id, SearchTerm.term.in_(words)
                )
            )
        ).scalars()
    )
    rest = sorted(words - in_vocabulary)
    if not rest:
        return []
    known = set(
        (await session.execute(_KNOWN, {"words": rest, "workspace_id": workspace_id})).scalars()
    )
    return [w for w in rest if w not in known]
