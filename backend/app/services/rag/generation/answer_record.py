"""One answer as a record: what the stream needs, what came out of it, and how it is saved
(SPEC E4, F1, F3). The pipeline itself is in services/rag/generation/answer.py.

Every outcome is saved as an assistant message: answer type, citations, tokens, latency,
provider, model and prompt version.
"""

import contextlib
import datetime as dt
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import anyio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import current_request_id
from app.core.logging import get_logger
from app.core.ratelimit import KOLKATA
from app.core.security import utcnow
from app.models import Conversation, Document, Message, Workspace
from app.providers.base import Embedder
from app.providers.chain import LLMChain
from app.services.authentication.permissions import Viewer, document_filter
from app.services.documents import profiles
from app.services.rag.query.rewrite import Turn
from app.services.rag.retrieval.search import SearchHit
from app.services.rag.retrieval.verified import find_verified_answer

log = get_logger("app.services.rag.generation.answer")

NOT_FOUND_MESSAGE = (
    "I couldn't find this in the published documents. "
    "Try asking with other words, or ask your department office."
)
# D80: the search and the model found something, but nothing of the answer passed the source
# check: that is not "it isn't in the documents", so don't say so.
CHECK_REMOVED_MESSAGE = (
    "I found documents about this, but I couldn't check my answer against them, so I'm not "
    "showing it. Open the closest documents, ask about one thing at a time, or ask your "
    "department office."
)
# Why the AI gave no answer (AllProvidersFailed.reason) -> what the student reads. The API's
# error code is "llm_" + the reason. A time is only named when the AI service named one
# (retry_after in the event).
LLM_DOWN_MESSAGE = "The AI service can't be reached right now. Please try again later."
LLM_MESSAGES = {
    "daily_limit": "Today's free AI limit is used up. Your question is saved.",
    "rate_limited": "The AI service gets too many questions this minute. Try again in a minute.",
    "timeout": "The AI service took too long to answer. Please try again.",
    "unavailable": LLM_DOWN_MESSAGE,
    "error": "The AI service could not answer this question. Please try again later.",
}
STREAM_BROKEN_MESSAGE = "The answer stopped halfway. Please ask again."
CUT_MESSAGE = "This answer was cut short. Ask about one part at a time to see the rest."
INTERNAL_MESSAGE = "Something went wrong while answering. Please try again."
DAILY_CAP_MESSAGE = (
    "Today's AI answers are used up; verified answers still work. Please try again tomorrow."
)
# 9E E4: the public demo's cap, said kindly; the Try-these buttons are verified answers
DEMO_CAP_MESSAGE = (
    "Today's demo answers are used up, so new questions can't be answered until tomorrow. "
    "The Try these questions at the top still answer at once."
)


def cap_message(ctx: "AskContext") -> str:
    return DEMO_CAP_MESSAGE if ctx.workspace.is_demo else DAILY_CAP_MESSAGE


@dataclass(frozen=True)
class Event:
    name: str  # meta | token | citation | done | error
    data: dict[str, Any]


@dataclass
class AskContext:
    """Everything the stream needs, prepared by the endpoint before streaming starts."""

    session: AsyncSession
    settings: Settings
    chain: LLMChain
    embedder: Embedder
    viewer: Viewer
    workspace: Workspace
    conversation: Conversation
    user_message: Message
    history: list[Turn]
    preview_drafts: bool = False
    # Daily workspace cap reached (SPEC E5): no LLM call, verified answers only.
    verified_only: bool = False
    started: float = field(default_factory=time.perf_counter)
    # Called right before EVERY LLM call (follow-up rewrite, search rewrite, answer): an async
    # callable that returns False when the daily cap is reached (E5, 9C Q3). None: no cap.
    on_llm_use: Any = None
    # SPEC F3: the workspace flag, and "Not my question" (skip the verified answer).
    verified_matching: bool = False
    skip_verified: bool = False
    # What search found for this question, saved with the answer (SPEC F1 escalations).
    sources_tried: list[dict] = field(default_factory=list)
    # Today's date (Asia/Kolkata); None = the real date. The eval runner pins it (SPEC D10).
    today: dt.date | None = None
    # SPEC D6: the chain that rewrites a messy question for search (None: no rewrite)
    search_rewrite_chain: LLMChain | None = None
    search_rewriter: Any = None  # a ready rewriter (the eval runner's cached one) wins
    # Questions this user has left today (None: guests / not counted), sent in meta (ST10).
    remaining_today: int | None = None
    # 9C2 AN1: plain copies of the ids, made at the start. After a rollback the ORM objects
    # are expired and reading `workspace.id` again needs the database (MissingGreenlet), so
    # an unexpected error could not be saved.
    workspace_id: Any = None
    conversation_id: Any = None
    # 9E E1: the asker's branch / year / level (empty: not given)
    profile: profiles.Profile = field(default_factory=profiles.Profile)
    # 9E E6: ms until the first answer text was sent (None: not streamed, shown at once)
    first_token_ms: int | None = None
    # D80: the staff "why this answer?" view: a dict that collects every step (None: off).
    # dry_run: nothing is committed; the caller rolls back.
    trace: dict[str, Any] | None = None
    dry_run: bool = False

    def __post_init__(self) -> None:
        self.workspace_id = self.workspace.id
        self.conversation_id = self.conversation.id


@dataclass
class Outcome:
    answer_type: str  # answer | not_found | verified | error
    content: str
    citations: list[dict] = field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    verified_answer_id: uuid.UUID | None = None
    verified_question: str | None = None
    verified_sources: list[dict] = field(default_factory=list)
    verified_on: str | None = None  # ISO date the answer was approved (9C C2)
    error_code: str | None = None
    retry_after: int | None = None  # seconds; only what the AI service itself said
    # Sentences removed by the grounding check (no citation / a number not in its sources).
    checks: dict | None = None
    # 9C C7: a fallback provider (not the first in the chain) wrote the answer
    backup_provider: bool = False
    # SPEC D12: the closest documents when nothing was found (title, date, chunk to open)
    suggestions: list[dict] = field(default_factory=list)
    # 9G G-E2: a close-call refusal still offers "Ask a coordinator"
    offer_coordinator: bool = False
    partial: bool = False  # D83: a part of the question has no answer
    conflict: bool = False  # D86: two documents say different things about it

    @property
    def status(self) -> str:
        """D86: how far the documents carry this answer, for the API and the staff view."""
        reason = (self.checks or {}).get("reason")
        if self.answer_type == "error":
            return "ERROR"
        if self.answer_type in ("not_found", "clarify"):
            return "NOT_VERIFIED" if reason in ("check_removed", "no_citation") else "NOT_AVAILABLE"
        if self.answer_type not in ("answer", "verified"):
            return "NOT_AVAILABLE"
        return "CONFLICT" if self.conflict else "PARTIAL" if self.partial else "COMPLETE"


def tried_sources(hits: list[SearchHit]) -> list[dict]:
    """Title, date and place of each hit (no chunk text), for the escalation queue."""
    return [
        {
            "chunk_id": str(h.chunk.id),
            "document_id": str(h.document.id),
            "title": h.document.title,
            "doc_date": h.document.doc_date.isoformat() if h.document.doc_date else None,
            "page": h.chunk.page,
            "section": h.chunk.section,
        }
        for h in hits
    ]


async def searched_note(ctx: AskContext) -> str:
    """9C2 ST4: say what was searched, so "not found" doesn't read as "the bot doesn't know":
    "Searched 27 published documents; the newest is Circular 16 (11 Dec 2026)." Counted
    through the one permission filter (what this asker may see)."""
    viewer_docs = document_filter(ctx.viewer, preview_drafts=ctx.preview_drafts)
    count = await ctx.session.scalar(select(func.count()).select_from(Document).where(viewer_docs))
    newest = (
        await ctx.session.execute(
            select(Document.title, Document.doc_date)
            .where(viewer_docs, Document.doc_date.is_not(None))
            .order_by(Document.doc_date.desc(), Document.id)
            .limit(1)
        )
    ).first()
    if not count:
        return "There are no published documents to search yet."
    noun = "document" if count == 1 else "documents"
    text = f"Searched {count} published {noun}"
    if newest is not None:
        title, day = newest
        text += f"; the newest is {title} ({day.day} {day.strftime('%b %Y')})"
    return text + "."


def elapsed_ms(ctx: AskContext) -> int:
    return int((time.perf_counter() - ctx.started) * 1000)


def message_origin(preview_drafts: bool, skip_verified: bool) -> str | None:
    """9G TR7: a staff draft preview or a "Not my question" re-ask is not a new student
    question; Insights leaves both rows out."""
    if preview_drafts:
        return "preview"
    if skip_verified:
        return "reask"
    return None


async def save(ctx: AskContext, outcome: Outcome, session: AsyncSession | None = None) -> Message:
    message = Message(
        workspace_id=ctx.workspace_id,
        conversation_id=ctx.conversation_id,
        role="assistant",
        content=outcome.content,
        answer_type=outcome.answer_type,
        citations=outcome.citations,
        prompt_tokens=outcome.prompt_tokens,
        completion_tokens=outcome.completion_tokens,
        latency_ms=elapsed_ms(ctx),
        first_token_ms=ctx.first_token_ms,
        provider=outcome.provider,
        model=outcome.model,
        prompt_version=outcome.prompt_version,
        verified_answer_id=outcome.verified_answer_id,
        sources_tried=ctx.sources_tried,
        created_at=utcnow(),  # not now(): that is the transaction start, before the question
        origin=message_origin(ctx.preview_drafts, ctx.skip_verified),  # 9G TR7
    )
    if message.first_token_ms is None:  # shown all at once: the first text came with the end
        message.first_token_ms = message.latency_ms
    session = session or ctx.session
    session.add(message)
    if ctx.dry_run:
        await session.flush()
    else:
        await session.commit()
    return message


async def finish(ctx: AskContext, outcome: Outcome) -> Event:
    message = await save(ctx, outcome)
    log.info(
        "answer_done",
        answer_type=outcome.answer_type,
        provider=outcome.provider,
        model=outcome.model,
        status=outcome.status,
        latency_ms=message.latency_ms,
        citations=len(outcome.citations),
    )
    data = {
        "message_id": str(message.id),
        "conversation_id": str(ctx.conversation_id),
        "answer_type": outcome.answer_type,
        "content": outcome.content,
        "citations": outcome.citations,
        "latency_ms": message.latency_ms,
        "provider": outcome.provider,
        "model": outcome.model,
        "prompt_version": outcome.prompt_version,
        "status": outcome.status,
        "trace_id": current_request_id(),  # the same id is in every log line of this question
    }
    if outcome.checks is not None:
        data["checks"] = outcome.checks
    if outcome.answer_type == "answer":
        data["backup_provider"] = outcome.backup_provider
    if outcome.suggestions:
        data["suggestions"] = outcome.suggestions
    if outcome.offer_coordinator:
        data["offer_coordinator"] = True
    if outcome.partial:
        data["partial"] = True
    if outcome.verified_answer_id is not None:
        data["verified"] = {
            "id": str(outcome.verified_answer_id),
            "question": outcome.verified_question,
            "sources": outcome.verified_sources,
            "verified_on": outcome.verified_on,
        }
    if outcome.answer_type == "error":
        if outcome.retry_after:
            data["retry_after"] = outcome.retry_after
        return Event("error", {**data, "code": outcome.error_code, "message": outcome.content})
    return Event("done", data)


async def verified_events(
    ctx: AskContext, question: str, vector: list[float] | None, *, reason: str
) -> list[Event] | None:
    """Events serving an approved verified answer, or None if no near-identical question
    (F3, E5, E6)."""
    match = await find_verified_answer(
        ctx.session,
        ctx.viewer,
        vector,
        min_similarity=ctx.settings.VERIFIED_MATCH_MIN_SIMILARITY,
        asked=question,
    )
    if match is None:
        return None
    log.info("verified_answer_served", similarity=round(match.similarity, 3), reason=reason)
    outcome = Outcome(
        "verified",
        match.answer,
        verified_answer_id=match.id,
        verified_question=match.question,
        verified_sources=match.sources,
        verified_on=(
            match.approved_at.astimezone(KOLKATA).date().isoformat() if match.approved_at else None
        ),
    )
    return [Event("token", {"text": match.answer}), await finish(ctx, outcome)]


# The student pressed Stop, closed the page, or lost the connection: the server sees only that
# the request was closed.
DISCONNECTED_MESSAGE = "This answer was stopped before it was finished."


async def save_disconnected(ctx: AskContext) -> None:
    """9C2 AN2 + 9G G-AN2: the phone locked or the tab closed mid-answer. The quota was used,
    so the question is saved with an error row. Fully shielded (an anyio cancel scope cancels
    every later await otherwise) and with a FRESH session: the request's session may be in
    the middle of something, and it is closed when the request ends (on 18 Dec the save ran
    in a late finalizer and was lost: conversation de05d20d)."""
    try:
        with anyio.CancelScope(shield=True):
            with contextlib.suppress(Exception):
                await ctx.session.rollback()
            async with AsyncSession(
                bind=ctx.session.bind,
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ) as fresh:
                outcome = Outcome("error", DISCONNECTED_MESSAGE, error_code="client_gone")
                await save(ctx, outcome, session=fresh)
        log.info("answer_disconnect_saved")
    except Exception:  # the database itself is gone: nothing more to do
        log.warning("answer_disconnect_not_saved", exc_info=True)
