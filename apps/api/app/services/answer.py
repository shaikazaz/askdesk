"""Answer one question as a stream of events (SPEC D2-D4, E1-E6, F3).

Verified answers first (F3): if the workspace's "verified_matching" flag is on and the
question is near-identical to an approved verified answer's question, that answer is served
without search or LLM. "Not my question" asks again with skip_verified.
Daily cap reached (E5): no LLM call; a close approved verified answer or a clear message.
All providers failed (E6): a close approved verified answer or a friendly message.

Steps: follow-up rewrite (D3) -> embed -> hybrid search (D2) -> weak? not found without an
LLM call (E3) -> context (D4) -> prompt (E2) -> stream through the provider chain (E1)
-> NOT_FOUND gate and live citations (E3) -> grounding check (uncited sentences and numbers
not in the cited sources are dropped) -> save the answer (E4) -> done.

Events (E4): meta, token, citation, done, error. Exactly one of done / error ends a stream.
Every outcome is saved as an assistant message: answer_type, citations, tokens, latency,
provider, model and prompt_version.
"""

import asyncio
import contextlib
import datetime as dt
import re
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

import anyio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import current_request_id
from app.core.logging import get_logger
from app.core.ratelimit import KOLKATA
from app.core.security import utcnow
from app.ingest.chunking import count_tokens
from app.ingest.pii import without_masked
from app.models import Conversation, Document, Message, Workspace
from app.providers.base import ChatMessage, Embedder, EmbeddingError, LLMUsage
from app.providers.chain import (
    AllProvidersFailed,
    DataScope,
    LLMChain,
    StreamBroken,
    StreamStarted,
)
from app.providers.openai_compat import estimate_tokens
from app.services import profiles
from app.services.ai_rag import pipeline as ai_rag
from app.services.ai_rag.calls import AIFailed
from app.services.calculations import asked_sums, unsaid_sums
from app.services.catalog import CATALOG_TITLE
from app.services.citations import (
    NotFoundGate,
    check_citations,
    looks_not_found,
    new_valid_citations,
)
from app.services.clarify import clarify_message, closest_documents, is_vague
from app.services.context import Context, Source, add_catalog, build_context
from app.services.datecheck import date_warnings, find_dates, with_right_weekdays
from app.services.durations import (
    asks_for_days,
    duration_notes,
    with_calendar_days,
    with_right_day_counts,
)
from app.services.evidence import (
    NOT_SURE_ALL,
    Evidence,
    completed,
    exam_kind_note,
    left_open,
    names_another_office,
    unmet,
    unsure_list,
    without_foreign_rows,
    without_midterm_dates,
    without_mixed_rows,
)
from app.services.freshness import annotate_citations
from app.services.grounding import (
    cite_quotes,
    day_months,
    ground_answer,
    missing_parts,
    named_missing,
    numbers_in,
    only_missing,
    question_counts,
    split_sentences,
    without_false_missing,
    without_missing,
    without_placeholder,
)
from app.services.holidays import read_days
from app.services.language import language_note
from app.services.meaning import Asked, missing_names, outside_period, understand
from app.services.permissions import Viewer, document_filter
from app.services.personal_records import classify as classify_personal
from app.services.personal_records import close_call as personal_close_call
from app.services.personal_records import reply_for as personal_reply
from app.services.plan import closest_facts, own_branch_first, proved, told_without_time
from app.services.point_rules import borrowed_fine, read_point_rules
from app.services.prompts import answer_messages, format_today, today_in_kolkata
from app.services.proof import with_proof
from app.services.query_rewrite import rewrite_for_search
from app.services.reading import (
    read_by_meaning,
    read_documents,
    read_evidence,
    read_further,
)
from app.services.retrieve import Retrieval, embed_many, retrieve
from app.services.rewrite import Turn, rewrite_question
from app.services.rows import Row, rows_of
from app.services.search import SearchHit, SearchResult
from app.services.short_answer import (
    NO_WORD_OF_IT,
    ask_short,
    by_rule,
    by_sentence,
    incomplete,
    of_named_documents,
    said_clearly,
    worth_a_second_look,
)
from app.services.short_answer import PROMPT_VERSION as SHORT_PROMPT
from app.services.short_answer import fits as fits_short
from app.services.verdict import other_year, unsound
from app.services.verified import find_verified_answer

log = get_logger("app.services.answer")

MISSING_PARTS = 4  # searched again, one vector each

NOT_FOUND_MESSAGE = (
    "I couldn't find this in the published documents. "
    "Try asking with other words, or ask a coordinator."
)
# D80: the search and the model found something, but nothing of the answer passed the source
# check: that is not "it isn't in the documents", so don't say so.
CHECK_REMOVED_MESSAGE = (
    "I found documents about this, but I couldn't check my answer against them, so I'm not "
    "showing it. Open the closest documents, ask about one thing at a time, or ask a "
    "coordinator."
)
LLM_DOWN_MESSAGE = "The AI helper is not available right now. Please try again in a few minutes."
STREAM_BROKEN_MESSAGE = "The answer stopped halfway. Please ask again."
LEFT_OUT_MESSAGE = "A part of the answer did not pass the check against its sources: I left it out."
CUT_MESSAGE = "This answer was cut short. Ask about one part at a time to see the rest."
INTERNAL_MESSAGE = "Something went wrong while answering. Please try again."
DAILY_CAP_MESSAGE = (
    "Today's AI answers are used up; verified answers still work. "
    "Please try again tomorrow or ask a coordinator."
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


TRIED_WHEN_WEAK = 5  # hits listed for staff when search was too weak to call the LLM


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


def _rewriter(ctx: AskContext, scope: DataScope):
    if ctx.search_rewriter is not None:
        return ctx.search_rewriter
    chain = ctx.search_rewrite_chain
    if chain is None:
        return None

    async def rewrite(question: str, notes: list[str]):
        if not await _use_llm(ctx):  # 9C Q3: the search rewrite costs quota too
            return None
        return await rewrite_for_search(chain, scope, question, notes=notes)

    return rewrite


def question_notes(
    found: Retrieval,
    question: str = "",
    sources: Sequence[Source] = (),
    evidence: Evidence | None = None,
) -> list[str]:
    """What AskDesk worked out about the question, for the answer prompt (answer-v3+)."""
    notes = [f"{n} (resolved from today's date)" for n in found.date_notes]  # SPEC D10
    notes += [f'"{term}" means "{meaning}" (college glossary)' for term, meaning in found.glossary]
    language = language_note(question)  # SPEC D11
    if language:
        notes.append(language)
    if found.named:  # D80
        notes.append("the question names these documents: " + "; ".join(found.named))
    # D80: day counts worked out by code, for "how many days" questions
    notes += duration_notes(
        question, [(s.n, s.content) for s in sources], [s.document_id for s in sources]
    )
    if evidence is not None:  # D83: what a complete answer needs, and what code found
        notes += evidence.notes(sources)
        notes += exam_kind_note(question, sources)
    if sums := asked_sums(question):
        notes.append("worked out by AskDesk from the question's own numbers: " + "; ".join(sums))
    return notes


TRACE_HITS = 20


def retrieval_trace(
    found: Retrieval, ranked: Sequence[SearchHit], context, read: Sequence[SearchHit] = ()
) -> dict[str, Any]:
    """D80: what the search did, for the staff "why this answer?" view (never for students)."""
    used = {s.chunk_id: s.n for s in context.sources if s.chunk_id is not None}
    first = list(ranked[:TRACE_HITS])
    hits = first + [h for h in ranked[TRACE_HITS:] if h.chunk.id in used]
    shown = {h.chunk.id for h in hits}  # D81: pieces read beyond the search's own
    hits += [h for h in read if h.chunk.id not in shown]
    return {
        "queries": found.queries,
        "corrections": found.corrections,
        "parts": found.parts,
        "named_documents": found.named,
        "academic_years": sorted(found.years) if found.years else [],
        "weak": found.weak,
        "best_similarity": found.result.best_similarity,
        "context": context.text,
        "hits": [
            {
                "rank": i,
                "source": used.get(h.chunk.id),
                "chunk_id": str(h.chunk.id),
                "document_id": str(h.document.id),
                "title": h.document.title,
                "doc_date": h.document.doc_date.isoformat() if h.document.doc_date else None,
                "page": h.chunk.page,
                "section": h.chunk.section,
                "similarity": h.similarity,
                "vector_rank": h.vector_rank,
                "keyword_rank": h.keyword_rank,
                "score": h.score,
                "content": h.chunk.content,
            }
            for i, h in enumerate(hits, start=1)
        ],
    }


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


def closest_note(rows: Sequence[Row]) -> str:
    """D86: "not in the documents" is more useful with what they do say near the question."""
    if not rows:
        return ""
    lines = [
        f"- {r.line() or r.text} ({r.hit.document.title}, page {r.hit.chunk.page})" for r in rows
    ]
    return "\n\nThe closest facts in the documents, which may not answer your question:\n\n" + (
        "\n".join(lines)
    )


async def _nothing_found(
    ctx: AskContext,
    question: str,
    found: Retrieval,
    *,
    reason: str,
    closest: Sequence[Row] = (),
    may_clarify: bool = True,
    **kw,
) -> Outcome:
    """SPEC D12: not a dead end. A too-vague question gets a clarifying question listing the
    closest documents; any other question gets "not found" plus those documents, and what
    was searched (9C2 ST4).

    reason (D80, saved in checks): weak_search (nothing close enough, no LLM call),
    model_not_found (the LLM read the sources and found no answer), no_citation and
    check_removed (there was an answer; the source check took it away).
    may_clarify: False after the AI engine, whose planner decides that itself (D90)."""
    kw["checks"] = (kw.get("checks") or {}) | {"reason": reason}
    _route(ctx, reason)
    log.info("nothing_found", reason=reason)
    suggestions = closest_documents(
        found.result.candidates, min_similarity=ctx.settings.SUGGEST_MIN_SIMILARITY
    )
    if may_clarify and suggestions and is_vague(question):
        return Outcome("clarify", clarify_message(suggestions), suggestions=suggestions, **kw)
    if reason in ("check_removed", "no_citation"):
        message = CHECK_REMOVED_MESSAGE
    else:
        message = f"{NOT_FOUND_MESSAGE} {await searched_note(ctx)}"
    message += closest_note(closest)
    return Outcome("not_found", message, suggestions=suggestions, **kw)


def _ms(ctx: AskContext) -> int:
    return int((time.perf_counter() - ctx.started) * 1000)


def message_origin(preview_drafts: bool, skip_verified: bool) -> str | None:
    """9G TR7: a staff draft preview or a "Not my question" re-ask is not a new student
    question; Insights leaves both rows out."""
    if preview_drafts:
        return "preview"
    if skip_verified:
        return "reask"
    return None


async def _save(ctx: AskContext, outcome: Outcome, session: AsyncSession | None = None) -> Message:
    message = Message(
        workspace_id=ctx.workspace_id,
        conversation_id=ctx.conversation_id,
        role="assistant",
        content=outcome.content,
        answer_type=outcome.answer_type,
        citations=outcome.citations,
        prompt_tokens=outcome.prompt_tokens,
        completion_tokens=outcome.completion_tokens,
        latency_ms=_ms(ctx),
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


async def _finish(ctx: AskContext, outcome: Outcome) -> Event:
    message = await _save(ctx, outcome)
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
        return Event("error", {**data, "code": outcome.error_code, "message": outcome.content})
    return Event("done", data)


async def _embed(ctx: AskContext, text: str) -> list[float] | None:
    try:
        (vector,) = await ctx.embedder.embed([text])
        return vector
    except EmbeddingError as exc:  # search still runs on keywords
        log.warning("question_embedding_failed", error=str(exc))
        return None


async def _verified(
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
    return [Event("token", {"text": match.answer}), await _finish(ctx, outcome)]


async def _use_llm(ctx: AskContext) -> bool:
    """Count one LLM call against the daily caps (9C Q3). False = cap reached: don't call."""
    if ctx.on_llm_use is None:
        return True
    allowed = await ctx.on_llm_use()
    return allowed is not False


DISCONNECTED_MESSAGE = "The answer stopped because the page was closed. Please ask again."


async def _save_disconnected(ctx: AskContext) -> None:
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
                await _save(ctx, outcome, session=fresh)
        log.info("answer_disconnect_saved")
    except Exception:  # the database itself is gone: nothing more to do
        log.warning("answer_disconnect_not_saved", exc_info=True)


async def answer_events(ctx: AskContext) -> AsyncIterator[Event]:
    finished = False
    try:
        async for event in _answer(ctx):
            if event.name in ("done", "error"):
                finished = True
            yield event
    except (asyncio.CancelledError, GeneratorExit):
        if not finished:
            log.info("answer_client_gone")
            await _save_disconnected(ctx)
        raise
    except Exception:
        log.exception("answer_failed")
        await ctx.session.rollback()
        try:
            yield await _finish(ctx, Outcome("error", INTERNAL_MESSAGE, error_code="internal"))
        except Exception:
            log.exception("answer_error_not_saved")
            yield Event("error", {"code": "internal", "message": INTERNAL_MESSAGE})


BRANCH_CHECK_TOP = 3  # the best sources looked at for "the rules differ by branch"


def branch_specific(sources: list[Source]) -> list[Source]:
    return [s for s in sources if s.applies.programmes]


def branch_question(sources: list[Source]) -> str:
    """9E E1: the clarify text when sources for different branches compete."""
    names = []
    for s in sources:
        for p in s.applies.programmes:
            if p not in names:
                names.append(p)
    return (
        "Which branch are you in? The documents give different rules for "
        + ", ".join(names[:-1])
        + f" and {names[-1]}. Set your branch at the top of the chat, or ask again with it, "
        f'for example "{names[0]} lab exam dates".'
    )


def _suggestion(s: Source) -> dict:
    return {
        "document_id": str(s.document_id),
        "chunk_id": str(s.chunk_id),
        "title": s.title,
        "doc_date": s.doc_date,
        "page": s.page,
    }


_SHOWN_MARKER = re.compile(r"\[S(\d+)\]")


def shown_numbers(text: str, valid: Sequence[int]) -> dict[int, int]:
    """9G: {[S#] number: the number the student sees}, 1, 2, ... in order of first citation."""
    order: list[int] = []
    for match in _SHOWN_MARKER.finditer(text):
        n = int(match.group(1))
        if n in valid and n not in order:
            order.append(n)
    order += [n for n in valid if n not in order]
    return {n: i + 1 for i, n in enumerate(order)}


def audience_notes(
    cited: list[Source], asker: profiles.Profile, shown: dict[int, int] | None = None
) -> list[str]:
    """ "Source 2 is for ME students, not ECE." for every cited branch-specific source (the
    number the student sees, 9G)."""
    told: dict[str, list[int]] = {}  # who -> the sources for them: one line, not one each
    for s in cited:
        if s.applies.everyone:
            continue
        who = profiles.audience(s.applies)
        if profiles.fit(s.applies, asker) == "other" and asker.programme:
            who += f", not {asker.programme}"
        told.setdefault(who, []).append((shown or {}).get(s.n, s.n))
    return [
        f"Source {numbers[0]} is for {who}."
        if len(numbers) == 1
        else f"Sources {profiles.listed([str(n) for n in numbers])} are for {who}."
        for who, numbers in told.items()
    ]


def _meta_event(ctx: AskContext, standalone: str) -> Event:
    s = ctx.settings
    return Event(
        "meta",
        {
            "conversation_id": str(ctx.conversation_id),
            "user_message_id": str(ctx.user_message.id),
            "standalone_question": standalone,
            "prompt_version": s.ANSWER_PROMPT_VERSION,
            "mode": "verified_only" if ctx.verified_only else "normal",
            "remaining_today": ctx.remaining_today,
            # 9C2 ST10: "12 of 15 left today"
            "daily_limit": s.MEMBER_ASK_PER_DAY if ctx.remaining_today is not None else None,
        },
    )


NOTHING_ABOUT = "I found nothing I could check about: {}."


def _nothing_about(gaps: Sequence[str]) -> str:
    return NOTHING_ABOUT.format("; ".join(g.strip(" .?") for g in gaps))


def _gaps(text: str, sources: dict[int, Source], evidence: Evidence) -> list[str]:
    """D83: the parts of the question the answer has nothing about: what it says itself, or
    what the question's own list of parts shows."""
    return missing_parts(text) or [n.label for n in unmet(evidence.needs, text, sources)]


class _Partial(NamedTuple):
    """D81: an answer that says one part is missing, or whose end was cut."""

    text: str
    sources: dict[int, Source]
    provider: str | None
    model: str | None
    cut: bool


def _joined(
    first: _Partial, text: str, sources: dict[int, Source]
) -> tuple[str, dict[int, Source]]:
    """The first answer without its "not in the documents" lines, then what the second reading
    found for them; its sources get the numbers after the first ones."""
    offset = max(first.sources, default=0)
    text = check_citations(text, set(sources)).text  # 【S3】 and other spellings -> [S3]
    for n in sorted(sources, reverse=True):  # [S12] before [S1]
        text = re.sub(rf"\bS{n}\b(?=[^\[\]]*\])", f"S{n + offset}", text)
    moved = {
        n + offset: replace(
            src, n=n + offset, label=src.label.replace(f"[S{n}]", f"[S{n + offset}]", 1)
        )
        for n, src in sources.items()
    }
    return f"{without_missing(first.text)}\n\n{text.strip()}".strip(), {**first.sources, **moved}


def _finished_part(text: str) -> str:
    """A cut reply without its unfinished end: "exams: 20" reads like a fact."""
    head, _, last = text.rstrip().rpartition("\n")
    if re.search(r"[.!?\])】*]$", last):
        return text
    ends = list(re.finditer(r"[.!?\]](?=\s)", last))
    return (f"{head}\n{last[: ends[-1].end()]}" if ends else head).strip()


BY_CODE = ("askdesk", "table-rows")  # the "provider" and "model" of an answer without AI


def _with_needed(
    sources: dict[int, Source], first: dict[int, Source], evidence: Evidence
) -> dict[int, Source]:
    """D87: a second reading has other sources. The pieces of the looked-up facts come back,
    numbered after them, so code can still cite them."""
    have = {s.chunk_id for s in sources.values()}
    needed = {h.chunk.id for h in evidence.hits()} - have
    n, out = max(sources, default=0), dict(sources)
    for src in first.values():
        if src.chunk_id in needed:
            n += 1
            label = src.label.replace(f"[S{src.n}]", f"[S{n}]", 1)
            out[n] = replace(src, n=n, label=label)
    return out


def _add_attempt(ctx: AskContext, **what) -> None:
    """D87: every reply of an AI and what it had read; the last one used to hide the others."""
    if ctx.trace is not None:
        ctx.trace.setdefault("attempts", []).append(what)


def _route(ctx: AskContext, name: str) -> None:
    """D88: who gave the final answer, for the staff view and the log (no text, no names)."""
    if ctx.trace is not None:
        ctx.trace["final_route"] = name
    log.info("answer_route", route=name)


def _has_name(text: str, names: Sequence[str]) -> bool:
    return not missing_names(names, text)


async def _by_meaning(
    ctx: AskContext,
    scope: DataScope,
    question: str,
    found: Retrieval,
    evidence: Evidence,
    today: dt.date,
) -> tuple[Asked | None, Evidence, list[str]]:
    """D91: the rules found no complete plan, so an AI says what the question means and the
    rows are looked up by meaning. (what was understood, the evidence, names no document has)"""
    if not any(r.cells for hits in evidence.pieces.values() for r in rows_of(hits)):
        return None, evidence, []  # text without tables: nothing to look up
    asked = await understand(question, chain=ctx.chain, scope=scope, allow=lambda: _use_llm(ctx))
    if asked is None:
        return None, evidence, []
    meaning = await read_by_meaning(
        ctx.session,
        ctx.viewer,
        question,
        asked,
        found,
        evidence,
        ctx.embedder,
        preview_drafts=ctx.preview_drafts,
        today=today,
    )
    if ctx.trace is not None:
        ctx.trace["meaning"] = meaning.trace()
    new, old = meaning.plan, evidence.plan
    log.info(
        "question_understood",
        kind=asked.kind,
        things=len(asked.things),
        facts=len(new.facts) if new else 0,
        missing=len(new.missing) if new else 0,
        complete=bool(new and new.complete),
    )
    if new is None:
        return asked, evidence, meaning.absent
    better = old is None or not old.facts or len(new.missing) < len(old.missing)
    if new.complete or new.disputed:
        evidence = replace(evidence, plan=new, rows=None, closest=[], differences=[])
    elif better and new.facts:
        evidence = replace(evidence, plan=new)
    return asked, evidence, []


async def _from_rows(ctx: AskContext, evidence: Evidence, asker) -> Event | None:
    """D86: an answer written by code from the table rows, with a source on every line."""
    hits = evidence.hits()
    sources = build_context(hits, budget=10**6, keep_all=True).by_number()
    if {h.chunk.id for h in hits} - {src.chunk_id for src in sources.values()}:
        return None  # a piece is missing: the usual way
    text, added = completed("", evidence, sources)
    check = check_citations(text, set(sources))
    if not added or not check.valid:
        return None
    contents = {x.chunk_id: x.content for x in sources.values()}
    if evidence.plan and not evidence.rows and not proved(evidence.plan, contents):
        log.warning("code_answer_not_proved", kind=evidence.plan.kind)  # D88: its own check
        return None
    shown = shown_numbers(check.text, check.valid)
    citations = [sources[n].citation() | {"shown": shown[n]} for n in check.valid]
    if ctx.settings.DATE_CHECK and not (evidence.plan and evidence.plan.kind == "check"):
        warnings = date_warnings(check.text, [sources[n].content for n in check.valid])
        if evidence.plan:  # not twice: it may stand beside its record already
            beside = " ".join(f.warning for f in evidence.plan.facts)
            told = {d.day for d in find_dates(beside)}
            warnings = [w for w in warnings if not {d.day for d in find_dates(w)} <= told]
    else:
        warnings = []
    notes = audience_notes([sources[n] for n in check.valid], asker, shown)
    citations = await annotate_citations(
        ctx.session, ctx.viewer, check.text, citations, preview=ctx.preview_drafts
    )
    log.info("answered_by_code", facts=added)
    _route(ctx, "code")
    provider, model = BY_CODE
    return await _finish(
        ctx,
        Outcome(
            "answer",
            "\n\n".join([check.text, *warnings, *(["\n".join(notes)] if notes else [])]),
            citations=citations,
            checks={"by_code": added},
            provider=provider,
            model=model,
            conflict=bool(evidence.differences or (evidence.plan and evidence.plan.conflicts)),
            partial=bool(evidence.plan and evidence.plan.partial),
        ),
    )


async def _from_ai_engine(
    ctx: AskContext, scope: DataScope, question: str, asker: profiles.Profile, today: dt.date
) -> Event | None:
    """D90: the AI engine (services/ai_rag). None: it could not do every step, checks
    included, and the classic way answers."""
    s = ctx.settings
    asking = ai_rag.Asking(
        session=ctx.session,
        viewer=ctx.viewer,
        settings=s,
        chain=ctx.chain,
        scope=scope,
        embedder=ctx.embedder,
        today=today,
        allow=lambda: _use_llm(ctx),
        preview=ctx.preview_drafts,
        notes=[n for n in [profiles.profile_note(asker)] if n],
    )
    try:
        done = await ai_rag.answer(asking, question)
    except AIFailed as exc:
        log.warning("ai_engine_gave_up", reason=exc.reason, calls=asking.budget.calls)
        if ctx.trace is not None:
            ctx.trace["ai"] = {"gave_up": exc.reason, "calls": asking.budget.log}
        return None
    if ctx.trace is not None:
        ctx.trace |= {"ai": done.trace, "question_used": question, "attempts": []}
        ctx.trace["context"] = "\n\n".join(f"{x.label}\n{x.content}" for x in done.sources.values())
    ctx.sources_tried = tried_sources(done.hits[: s.SEARCH_TOP_N])
    last = asking.budget.last
    common = {
        "provider": last.provider if last else None,
        "model": last.model if last else None,
        "prompt_version": ai_rag.PROMPT_VERSION,
        "prompt_tokens": asking.budget.prompt_tokens,
        "completion_tokens": asking.budget.completion_tokens,
    }
    if done.clarify:
        _route(ctx, "ai_engine")
        return await _finish(ctx, Outcome("clarify", done.clarify, checks=done.checks, **common))
    if not done.text:
        result = SearchResult(done.hits, len(done.hits), 0, None, done.hits)
        found = Retrieval(result=result, weak=False)
        return await _finish(
            ctx,
            await _nothing_found(
                ctx,
                question,
                found,
                reason=done.reason,
                may_clarify=False,
                checks=done.checks,
                **common,
            ),
        )
    _route(ctx, "ai_engine")
    check = check_citations(done.text, set(done.sources))
    shown = shown_numbers(check.text, check.valid)
    cited = [done.sources[n] for n in check.valid]
    text = check.text
    if s.DATE_CHECK:  # DECISIONS D14: a printed weekday that the calendar does not have
        text = "\n\n".join([text, *date_warnings(text, [x.content for x in cited])])
    if done.missing:
        text += "\n\n" + _nothing_about(done.missing)
    if done.left_out:
        text += "\n\n" + LEFT_OUT_MESSAGE
    if for_whom := audience_notes(cited, asker, shown):
        text += "\n\n" + "\n".join(for_whom)
    citations = await annotate_citations(
        ctx.session,
        ctx.viewer,
        text,
        [x.citation() | {"shown": shown[x.n]} for x in cited],
        preview=ctx.preview_drafts,
    )
    return await _finish(
        ctx,
        Outcome(
            "answer",
            text,
            citations=citations,
            checks=done.checks,
            partial=bool(done.missing or done.left_out),
            offer_coordinator=bool(done.missing or done.left_out),
            conflict=done.conflict,
            **common,
        ),
    )


async def _answer(ctx: AskContext) -> AsyncIterator[Event]:
    s = ctx.settings
    scope = DataScope.of(ctx.workspace)
    question = ctx.user_message.content

    # 9E E2: the asker's own records, or someone else's: a fixed reply, no search, no LLM call
    record_kind = classify_personal(question)
    if record_kind is not None:
        ctx.user_message.standalone_question = question
        yield _meta_event(ctx, question)
        offer = record_kind == "refused" and personal_close_call(question)
        yield await _finish(
            ctx, Outcome(record_kind, personal_reply(record_kind), offer_coordinator=offer)
        )
        return

    # D3: follow-up -> standalone question (needs the LLM, so not in verified-only mode)
    history = [] if ctx.verified_only else ctx.history
    if history and not await _use_llm(ctx):
        ctx.verified_only, history = True, []  # the cap was reached just now
    rewrite = await rewrite_question(
        ctx.chain,
        scope,
        history,
        question,
        history_limit=s.REWRITE_HISTORY_MESSAGES,
        timeout_seconds=s.REWRITE_TIMEOUT_SECONDS,
    )
    standalone = rewrite.question
    ctx.user_message.standalone_question = standalone
    yield _meta_event(ctx, standalone)
    # Search never sees masked personal data (9C P1): "AP*****03" only adds noise.
    search_text = without_masked(standalone) or standalone
    vector = await _embed(ctx, search_text)

    # F3: a near-identical approved verified answer comes before normal search
    if ctx.verified_matching and not ctx.skip_verified:
        events = None
        if rewrite.rewritten:
            # 9F: the student's own words first: a rewrite may paraphrase a question that is
            # itself a verified one (only a near-identical question matches, so a short
            # follow-up like "and when?" never does; it matches below, rewritten)
            own = without_masked(question) or question
            events = await _verified(ctx, question, await _embed(ctx, own), reason="match")
        if events is None:
            events = await _verified(ctx, standalone, vector, reason="match")
        if events is not None:
            for event in events:
                yield event
            return

    # E5: daily workspace cap reached -> verified answers only, no LLM call
    if ctx.verified_only:
        events = (
            None
            if ctx.skip_verified or not ctx.verified_matching  # 9C2 TR2: the flag rules all
            else await _verified(ctx, standalone, vector, reason="daily_cap")
        )
        for event in events or ():
            yield event
        if events is not None:
            return
        # D88: table facts need no AI, so the search goes on; the AI is not called below

    today = ctx.today or (
        s.DEMO_TODAY if ctx.workspace.is_demo and s.DEMO_TODAY else today_in_kolkata()
    )
    if s.ANSWER_ENGINE == "ai" and not ctx.verified_only:  # D90
        options = profiles.options_of(ctx.workspace.settings)
        asker = profiles.with_question(ctx.profile, standalone, options)
        if event := await _from_ai_engine(ctx, scope, standalone, asker, today):
            yield event
            return

    # D2, D5-D13: retrieval through the one permission filter
    found = await retrieve(
        ctx.session,
        ctx.viewer,
        search_text,
        settings=s,
        embedder=ctx.embedder,
        vector=vector,
        today=today,
        preview_drafts=ctx.preview_drafts,
        rewriter=None if ctx.verified_only else _rewriter(ctx, scope),
    )
    result = found.result
    # 9E E1 + 9G G-E1: never hide a document because of the branch: the asker's branch and
    # "everyone" first, the best other-branch hits in the last reserved context slots,
    # labelled (profiles.ranked_by_fit). A branch named in the question wins.
    options = profiles.options_of(ctx.workspace.settings)
    asker = profiles.with_question(ctx.profile, standalone, options)
    ranked = profiles.ranked_by_fit(
        list(result.candidates),
        lambda h: profiles.fit(profiles.applies_of(getattr(h.document, "applies_to", None)), asker),
        top_n=s.SEARCH_TOP_N,
    )
    # D83: what code can read itself: the question's parts, table rows, differing dates
    evidence = await read_evidence(
        ctx.session,
        ctx.viewer,
        standalone,
        found,
        ranked,
        settings=s,
        preview_drafts=ctx.preview_drafts,
    )
    understood = None
    if s.ANSWER_BY_CODE and not evidence.direct:
        days = await read_days(  # D94: "is 25th a holiday?", "when is the next holiday?"
            ctx.session, ctx.viewer, standalone, today, asker, preview_drafts=ctx.preview_drafts
        )
        if days is not None:
            evidence = replace(evidence, plan=days, rows=None, closest=[], differences=[])
        # D97: "the fine for ...": the point of the policy and the block for its number
        elif points := read_point_rules(standalone, evidence.pieces):
            evidence = replace(evidence, plan=points, rows=None, closest=[], differences=[])
    if asker.programme and evidence.plan is not None:  # D94: the asker's own circular first
        own_branch_first(
            evidence.plan,
            evidence.pieces,
            lambda d: profiles.fit(profiles.applies_of(d.applies_to), asker) == "match",
        )
    if told := told_without_time(evidence.plan, evidence.pieces):  # D95: "exam timings"
        evidence = replace(evidence, plan=told)
    if s.UNDERSTAND_BY_AI and not (
        evidence.direct or found.weak or found.catalog_text or ctx.verified_only
    ):
        understood, evidence, absent = await _by_meaning(
            ctx, scope, standalone, found, evidence, today
        )
        if absent and not any(_has_name(h.chunk.content, absent) for h in ranked):
            ctx.sources_tried = tried_sources(result.hits[:TRIED_WHEN_WEAK])
            yield await _finish(
                ctx,
                await _nothing_found(
                    ctx,
                    standalone,
                    found,
                    reason="name_not_in_documents",
                    closest=closest_facts(standalone, evidence.pieces),
                ),
            )
            return
    if told := told_without_time(evidence.plan, evidence.pieces):
        evidence = replace(evidence, plan=told)
    catalog_tokens = count_tokens(found.catalog_text) if found.catalog_text else 0
    budget = max(s.CONTEXT_TOKEN_BUDGET - catalog_tokens, s.CONTEXT_TOKEN_BUDGET // 3)
    reading = await read_documents(  # D81: whole documents when they fit
        ctx.session,
        ctx.viewer,
        standalone,
        ranked,
        asked=found.asked,
        settings=s,
        budget=budget,
        per_document=found.per_document or s.CONTEXT_MAX_CHUNKS_PER_DOC,
        preview_drafts=ctx.preview_drafts,
        needed=evidence.hits(),
    )

    def with_catalog(context: Context) -> Context:
        if not found.catalog_text:  # D13: list questions also see the document catalog
            return context
        return add_catalog(context, found.catalog_text, today.isoformat(), CATALOG_TITLE)

    context = with_catalog(reading.context)
    chosen = {src.chunk_id for src in reading.best.sources}
    ctx.sources_tried = tried_sources(
        [h for h in ranked if h.chunk.id in chosen] if chosen else result.hits[:TRIED_WHEN_WEAK]
    )
    if ctx.trace is not None:
        ctx.trace |= retrieval_trace(found, ranked, context, reading.hits) | {
            "question_used": standalone,
            "evidence": evidence.trace(),
            "attempts": [],
        }
    cap_reached = Outcome("error", cap_message(ctx), error_code="daily_cap")
    if ctx.verified_only and not (evidence.certain and context.sources):
        _route(ctx, "daily_cap")
        yield await _finish(ctx, cap_reached)
        return
    if (found.weak and not evidence.certain) or not context.sources:
        log.info(
            "weak_search",
            best_similarity=result.best_similarity,
            keyword_hits=result.keyword_count,
        )
        yield await _finish(  # E3: no LLM call
            ctx,
            await _nothing_found(
                ctx, standalone, found, reason="weak_search", closest=evidence.closest
            ),
        )
        return

    # 9E E1: the rules differ by branch and we don't know the asker's: ask (no LLM call)
    if asker.programme is None:
        branch_sources = branch_specific(reading.best.sources[:BRANCH_CHECK_TOP])
        if len({tuple(s.applies.programmes) for s in branch_sources}) >= 2:
            yield await _finish(
                ctx,
                Outcome(
                    "clarify",
                    branch_question(branch_sources),
                    suggestions=[_suggestion(s) for s in branch_sources],
                ),
            )
            return

    # D86: code found every fact the question asks for: the rows are the answer
    by_code = s.ANSWER_BY_CODE and evidence.direct
    if by_code and (event := await _from_rows(ctx, evidence, asker)):
        yield event
        return

    # E2 + E1: prompt and streamed answer
    usage: list[LLMUsage] = []
    spent: list[LLMUsage] = []  # one per reading
    gate = NotFoundGate()
    full = ""
    cited: set[int] = set()
    provider = model = None
    read = reading.read
    passes_left = s.READ_FURTHER if s.READ_WHOLE_DOCUMENTS and not found.catalog_text else 0
    first: _Partial | None = None  # an unfinished answer, while a better one is made
    effort = {"reasoning_effort": s.LLM_REASONING_EFFORT} if s.LLM_REASONING_EFFORT else {}
    cut = False
    skipped: list[dict] = []  # D88: the models that did not answer, and why

    def prompt_for(
        context: Context, only: Sequence[str] = ()
    ) -> tuple[list[str], list[ChatMessage]]:
        asked = standalone
        if only:
            asked += "\n\nThe rest is answered already. Answer only this part: " + "; ".join(only)
        notes = question_notes(found, standalone, context.sources, evidence)
        notes += [n for n in [profiles.profile_note(asker)] if n]  # 9E E1: who is asking
        return notes, answer_messages(
            workspace_name=ctx.workspace.name,
            question=asked,
            sources_text=context.text,
            today=today,
            version=s.ANSWER_PROMPT_VERSION,
            notes=notes,
        )

    notes, messages = prompt_for(context)
    if ctx.trace is not None:
        ctx.trace |= {"notes": notes, "prompt": messages, "providers_skipped": skipped}
    sources = context.by_number()
    allowed = set(sources)
    first_sources = sources  # the ones that hold the evidence, also after reading further

    async def from_documents(**common) -> Event | None:
        """D83: the AI gave no answer that passes the checks, but code has the facts."""
        text, added = completed("", evidence, first_sources)
        if not added:
            return None
        log.info("answered_by_code", facts=added)
        _route(ctx, "code_after_ai")
        check = check_citations(text, set(first_sources))
        numbers = shown_numbers(check.text, check.valid)
        citations = [first_sources[n].citation() | {"shown": numbers[n]} for n in check.valid]
        citations = await annotate_citations(
            ctx.session, ctx.viewer, check.text, citations, preview=ctx.preview_drafts
        )
        for_whom = audience_notes([first_sources[n] for n in check.valid], asker, numbers)
        gaps = _gaps(check.text, first_sources, evidence)  # one half alone must say so
        if evidence.plan and "facts" in added:  # D87: what no row was found for
            gaps = list(dict.fromkeys([*evidence.plan.missing, *gaps]))
        return await _finish(
            ctx,
            Outcome(
                "answer",
                "\n\n".join(
                    [
                        check.text,
                        *([_nothing_about(gaps)] if gaps else []),
                        *(["\n".join(for_whom)] if for_whom else []),
                    ]
                ),
                citations=citations,
                checks={"by_code": added},
                partial=bool(gaps),
                offer_coordinator=bool(gaps),
                conflict=bool(evidence.plan and evidence.plan.conflicts),
                **common,
            ),
        )

    def citation_events() -> list[Event]:
        found = new_valid_citations(full, allowed, cited)
        cited.update(found)
        return [Event("citation", sources[n].citation()) for n in found]

    # E5: the cap was reached, before this question or while it was searched
    if ctx.verified_only or not await _use_llm(ctx):
        events = (
            None
            if ctx.verified_only or ctx.skip_verified or not ctx.verified_matching  # 9C2 TR2
            else await _verified(ctx, standalone, vector, reason="daily_cap")
        )
        if events is None and (event := await from_documents()):
            events = [event]
        if events is None:
            _route(ctx, "daily_cap")
            events = [await _finish(ctx, cap_reached)]
        for event in events:
            yield event
        return

    def checked(text: str, sources: dict[int, Source]):
        """The grounding check, the same for both ways."""
        # SPEC D10: today's date and the resolved dates come from AskDesk, not from a source
        # 9C C3: ...but only when the question had a relative date. Otherwise an invented
        # "classes end on 17 December 2026 [S1]" asked on 17 Dec 2026 would pass.
        resolved = format_today(today) + " " + " ".join(found.date_notes)
        if s.GROUNDING_WHOLE_DATES and not found.date_notes:
            resolved = ""
        # D83: the sums the question asks for with its own numbers
        own_numbers = numbers_in(" ".join(sums).replace(",", ""))
        contents = [x.content for x in sources.values()]
        if other_year(text, standalone, sources):  # D94: "Convocation 2028" got 2026's date
            text = ""
        return ground_answer(
            # D91: a weekday the student wrote is quoted, never "corrected" inside the quote
            with_right_weekdays(with_right_day_counts(text, contents), [*contents, standalone]),
            sources,
            trusted_numbers=numbers_in(resolved) | counts | own_numbers,
            trusted_dates=day_months(resolved),
            whole_dates=s.GROUNDING_WHOLE_DATES,
            question=standalone,
            counts=counts,  # 9G row 117: "40 held" + "75%" -> attend 30 / miss 10, by role
        )

    # 9C2 ST1: counts and percentages the student wrote ("40 classes held") need no source
    counts = question_counts(standalone)
    sums = asked_sums(standalone)
    prompt_version = s.ANSWER_PROMPT_VERSION
    grounded = None
    asked_short = False
    # D93: a small local model first gets the few best pieces and a short prompt
    first_client = next(iter(ctx.chain.clients_for(scope)), None)
    if (
        s.SHORT_ANSWER_FIRST
        and first_client is not None
        and first_client.provider == "ollama"
        and (
            (clear := said_clearly(standalone, ranked) if incomplete(evidence) else "")
            or fits_short(standalone, found, evidence)
        )
    ):
        asked_short = True
        own = question_notes(found, standalone)
        near = of_named_documents(standalone, ranked)
        short = await ask_short(standalone, near, own, chain=ctx.chain, scope=scope)
        if short is not None:
            spent.append(LLMUsage(short.reply.prompt_tokens, short.reply.completion_tokens))
            if borrowed_fine(short.text, standalone, evidence.pieces):  # D97
                short = replace(short, text="")
            grounded = checked(short.text, short.sources)
            _add_attempt(
                ctx,
                provider=short.reply.provider,
                model=short.reply.model,
                raw_answer=short.reply.text,
                sources=[
                    {"n": n, "chunk_id": str(x.chunk_id), "page": x.page}
                    for n, x in short.sources.items()
                ],
                context="",
                removed=[{"text": x["text"], "reason": x["reason"]} for x in grounded.dropped],
            )
            if not grounded.kept or grounded.dropped_ungrounded:
                rule, rule_sources = by_rule(standalone, near)  # D94: the rule, word for word
                quoted = checked(rule, rule_sources) if rule else None
                if quoted and quoted.kept and not quoted.dropped_ungrounded:
                    short, grounded = replace(short, text=rule, sources=rule_sources), quoted
            if grounded.kept and not grounded.dropped_ungrounded:
                full, sources, messages = short.text, short.sources, short.messages
                provider, model = short.reply.provider, short.reply.model
                prompt_version = SHORT_PROMPT
                if clear:  # D99: the rows code had guessed are not what was asked
                    evidence = replace(evidence, plan=None, rows=None, differences=[])
            else:
                grounded = None
        if grounded is None and not await _use_llm(ctx):
            yield await _finish(ctx, cap_reached)
            return

    async def from_a_sentence(**common) -> Event | None:
        """D99: the small AI found nothing, and one sentence is clearly about the question."""
        if provider != "ollama":
            return None
        near = of_named_documents(standalone, ranked)
        text, held = by_sentence(standalone, near)
        done = checked(text, held) if text else None
        way = "sentence_after_ai"
        if (
            (done is None or not done.kept)
            and not asked_short
            and worth_a_second_look(standalone, evidence, len(sources))
            and await _use_llm(ctx)
        ):
            # a question of two parts went the long way; the short one reads fewer pieces
            own = question_notes(found, standalone)
            late = await ask_short(standalone, near, own, chain=ctx.chain, scope=scope)
            if late is not None and not borrowed_fine(late.text, standalone, evidence.pieces):
                text, held, way = late.text, late.sources, "short_after_ai"
                done = checked(text, held)
        if done is None or not done.kept or done.dropped_ungrounded:
            return None
        check = check_citations(done.text, set(held))
        numbers = shown_numbers(check.text, check.valid)
        citations = [held[n].citation() | {"shown": numbers[n]} for n in check.valid]
        citations = await annotate_citations(
            ctx.session, ctx.viewer, check.text, citations, preview=ctx.preview_drafts
        )
        for_whom = audience_notes([held[n] for n in check.valid], asker, numbers)
        _route(ctx, way)
        return await _finish(
            ctx,
            Outcome(
                "answer",
                "\n\n".join([check.text, *(["\n".join(for_whom)] if for_whom else [])]),
                citations=citations,
                checks={"by_code": ["sentence"]},
                **common,
            ),
        )

    def still_hidden() -> bool:  # 9C2 AN7: nothing of this reply was shown yet
        return not gate.decided or gate.not_found

    # D81: "not found" after reading a part of the documents is only a guess: read on in the
    # best ones (services/reading.py) before saying it to the student. The same when one part
    # of the question is missing: only that part is asked again and added to the answer.
    while grounded is None:
        try:
            async for item in ctx.chain.stream(
                messages,
                scope=scope,
                on_usage=usage.append,
                still_hidden=still_hidden,
                skipped=skipped,
                **effort,
            ):
                if isinstance(item, StreamStarted):
                    # a new attempt (the first, or the next provider after a hidden failure)
                    provider, model = item.provider, item.model
                    full, gate, cited = "", NotFoundGate(), set()
                    continue
                full += item
                shown = gate.feed(item)
                if first is not None:  # quiet: "done" brings the better of the two answers
                    continue
                if shown:
                    if ctx.first_token_ms is None:
                        ctx.first_token_ms = _ms(ctx)  # 9E E6
                    yield Event("token", {"text": shown})
                if not gate.not_found:
                    for event in citation_events():
                        yield event
            tail = gate.finish()
            if tail and first is None:
                yield Event("token", {"text": tail})
                for event in citation_events():
                    yield event
        except AllProvidersFailed as exc:
            # E6: retries and fallback are done -> a verified answer if one matches, else a
            # friendly message.
            log.warning("all_llm_providers_failed", error=str(exc)[:300])
            if first is not None:
                full, sources, provider, model, cut = first
                gate.not_found = False
                break
            if spent:  # D81: the second look could not run; the first one said "not found"
                gate.not_found = True
                break
            events = (
                None
                if ctx.skip_verified or not ctx.verified_matching  # 9C2 TR2
                else await _verified(ctx, standalone, vector, reason="outage")
            )
            if events is None and (event := await from_documents()):
                events = [event]
            if events is None:
                _route(ctx, "ai_unavailable")
                outcome = Outcome("error", LLM_DOWN_MESSAGE, error_code="llm_unavailable")
                events = [await _finish(ctx, outcome)]
            for event in events:
                yield event
            return
        except StreamBroken:
            if first is not None:
                full, sources, provider, model, cut = first
                gate.not_found = False
                break
            if event := await from_documents():  # D88: the found facts do not depend on it
                yield event
                return
            # 9C2 AN10: the tokens were spent anyway; save estimates (the provider sent no usage)
            yield await _finish(
                ctx,
                Outcome(
                    "error",
                    STREAM_BROKEN_MESSAGE,
                    provider=provider,
                    model=model,
                    prompt_version=s.ANSWER_PROMPT_VERSION,
                    error_code="stream_broken",
                    prompt_tokens=estimate_tokens(messages),
                    completion_tokens=count_tokens(full),
                ),
            )
            return
        spent.append(usage[-1] if usage else LLMUsage(None, None))
        raw, mixed, late = full, [], []
        if s.EVIDENCE_BY_CODE and not gate.not_found:
            full = without_midterm_dates(full, standalone, sources)
            full, mixed = without_mixed_rows(full, evidence.plan, sources)
            if mixed:
                log.info("answer_mixed_rows", lines=len(mixed))
            if understood is not None:  # D91: "9 March" in a list for January and February
                full, late = outside_period(full, understood, standalone)
        _add_attempt(
            ctx,
            provider=provider,
            model=model,
            raw_answer=raw,
            sources=[
                {"n": n, "chunk_id": str(x.chunk_id), "page": x.page} for n, x in sources.items()
            ],
            context=context.text,
            removed=[{"text": x, "reason": "dates_of_another_row"} for x in mixed]
            + [{"text": x, "reason": "outside_the_period"} for x in late],
        )
        if first is not None:
            cut = bool(usage and usage[-1].cut)
            good = not (gate.not_found or cut) and check_citations(full, set(sources)).has_citations
            if good and not first.cut:
                joined, both = _joined(first, full, sources)
                # still missing the same: the first answer says it already
                good = len(_gaps(joined, both, evidence)) < len(
                    _gaps(first.text, first.sources, evidence)
                )
                if good:
                    full, sources = joined, both
            if not good:
                full, sources, provider, model, cut = first
            gate.not_found = False
            break
        cut = bool(usage and usage[-1].cut) and not gate.not_found
        if cut and provider == "groq" and s.READ_FURTHER:
            # its thinking used up the answer's room: once more without it
            if not await _use_llm(ctx):
                break
            log.info("answer_cut_asking_again")
            first, usage = _Partial(full, sources, provider, model, cut=True), []
            effort = {"reasoning_effort": "none"}
            continue
        missing = [] if gate.not_found else _gaps(full, sources, evidence)
        if not (gate.not_found or missing) or passes_left < 1:
            break
        passes_left -= 1
        asked = found.asked
        if missing:
            texts = missing[:MISSING_PARTS]
            vectors = await embed_many(ctx.embedder, texts)
            asked = [*zip(texts, vectors, strict=True), *found.asked]
        more = await read_further(
            ctx.session,
            ctx.viewer,
            ranked,
            read,
            asked=asked,
            settings=s,
            budget=s.CONTEXT_TOKEN_BUDGET,
            preview_drafts=ctx.preview_drafts,
        )
        if more is None or not await _use_llm(ctx):
            break
        log.info("reading_further", sources=len(more.context.sources))
        if missing:
            first = _Partial(full, sources, provider, model, cut=False)
        read |= more.read
        context, usage = more.context, []
        notes, messages = prompt_for(context, missing[:MISSING_PARTS])
        sources = context.by_number()
        allowed = set(sources)
        if ctx.trace is not None:
            ctx.trace |= retrieval_trace(found, ranked, context, more.hits)
            ctx.trace |= {"notes": notes, "prompt": messages}

    common = {
        "provider": provider,
        "model": model,
        "prompt_version": prompt_version,
        "prompt_tokens": sum(u.prompt_tokens or estimate_tokens(messages) for u in spent),
        "completion_tokens": sum(u.completion_tokens or count_tokens(full) for u in spent),
    }
    if ctx.trace is not None:
        ctx.trace["raw_answer"] = full
    if cut:
        full = _finished_part(full)
    full = without_placeholder(full)
    full = cite_quotes(without_false_missing(full, standalone, sources), sources)  # D93
    full = with_proof(full, sources)  # D97: a right number without the right marker
    if s.EVIDENCE_BY_CODE and borrowed_fine(full, standalone, evidence.pieces):
        log.info("answer_borrowed_fine")
        full = ""
    if s.EVIDENCE_BY_CODE:  # D96: rows of another department or outside the days asked for
        full, foreign = without_foreign_rows(full, standalone, evidence, found.years)
        if not foreign and names_another_office(full, standalone, evidence.pieces):
            full, foreign = "", [full]
        if foreign:
            log.info("answer_foreign_rows", lines=len(foreign))
            grounded = None
            _add_attempt(
                ctx,
                raw_answer="",
                removed=[{"text": x, "reason": "row_of_something_else"} for x in foreign],
            )
    allowed = set(sources)
    check = check_citations(full, allowed)
    gate.not_found = gate.not_found or bool(full and looks_not_found(full))
    if gate.not_found or not check.has_citations or only_missing(full, standalone):
        # D81: only "Not in the documents: ..." is an honest "not found", not a failed check
        nothing = gate.not_found or bool(missing_parts(full))
        if not nothing:
            log.info("answer_without_valid_citations", invalid=check.invalid)
        reason = "model_not_found" if nothing else "no_citation"
        if event := await from_documents(**common) or await from_a_sentence(**common):
            yield event
            return
        yield await _finish(
            ctx,
            await _nothing_found(
                ctx, standalone, found, reason=reason, closest=evidence.closest, **common
            ),
        )
        return
    # Grounding check: move a citation to the source the sentence's wording comes from, drop
    # uncited sentences and sentences with numbers their cited sources don't contain;
    # nothing left -> not found.
    if grounded is None:
        grounded = checked(check.text, sources)
        # D93, D94: a verdict against its own reason; "travel is not mentioned [S1]" alone
        told = split_sentences(grounded.text)
        if provider == "ollama" and (
            unsound(grounded.text, standalone) or (len(told) == 1 and NO_WORD_OF_IT.search(told[0]))
        ):
            grounded = checked("", sources)
    if ctx.trace is not None:
        ctx.trace["dropped"] = grounded.dropped
    checks = {
        "dropped_uncited": grounded.dropped_uncited,
        "dropped_ungrounded": grounded.dropped_ungrounded,
        "moved_citations": grounded.moved_citations,
    }
    if grounded.changed:
        # Counts only: the dropped text and numbers may hold personal data (SPEC I4).
        log.info("answer_checked", kept=grounded.kept, **checks)
    if grounded.kept == 0:
        if event := await from_documents(**common) or await from_a_sentence(**common):
            yield event
            return
        yield await _finish(
            ctx,
            await _nothing_found(
                ctx,
                standalone,
                found,
                reason="check_removed",
                closest=evidence.closest,
                checks=checks,
                **common,
            ),
        )
        return
    shown_text = grounded.text
    if asks_for_days(standalone):  # D80: "11 exam days" alone -> "16 calendar days, 11 ..."
        shown_text = with_calendar_days(shown_text, [x.content for x in sources.values()])
    if not cut:  # D83: rows and dates the answer left out, from the sources, by code
        sources = _with_needed(sources, first_sources, evidence)
        allowed = set(sources)
        by_ai = shown_text
        shown_text, added = completed(shown_text, evidence, sources)
        if added:
            checks["by_code"] = added
            log.info("answer_completed_by_code", facts=added)
    final = check_citations(shown_text, allowed)
    # 9G: the student sees "Source 1, 2, ..." in the order the answer cites them (an answer
    # citing only [S2] said "Source 2" with no Source 1); [S#] in the text stays as it is
    shown = shown_numbers(final.text, final.valid)
    citations = [sources[n].citation() | {"shown": shown[n]} for n in final.valid]
    text = final.text
    if s.DATE_CHECK:
        # DECISIONS D14: never change the document's date; say when its weekday is wrong.
        warnings = date_warnings(text, [sources[n].content for n in final.valid])
        checks["date_warnings"] = len(warnings)
        if warnings:
            log.info("answer_date_warning", count=len(warnings))
            text = text.rstrip() + "\n\n" + "\n".join(warnings)
    if left := unsaid_sums(sums, text):
        text = text.rstrip() + "\n\nWorked out from the numbers in your question: "
        text += "; ".join(left) + "."
    gaps = _gaps(final.text, sources, evidence)
    if evidence.plan and "facts" in checks.get("by_code", ()):
        # D87: an AI that left out facts may have left out the rest too: say so, never COMPLETE
        gaps = list(dict.fromkeys([*gaps, *left_open(by_ai, evidence.plan)]))
    if not gaps:  # D96: said by the AI, and deleted with its line
        gaps = named_missing(full)
    unsure = unsure_list(final.text, standalone, evidence)
    if unsure:
        text = text.rstrip() + "\n\n" + NOT_SURE_ALL
    if gaps and not missing_parts(final.text):  # the answer does not say it itself
        text = text.rstrip() + "\n\n" + _nothing_about(gaps)
    if cut:
        text = text.rstrip() + "\n\n" + CUT_MESSAGE
    # 9E E1: always say who a branch-specific rule is for (code, not the model's memory)
    for_whom = audience_notes([sources[n] for n in final.valid], asker, shown)
    if for_whom:
        text = text.rstrip() + "\n\n" + "\n".join(for_whom)
    # 7.7: "changed by a later circular" / "newer version" hints for the citation chips
    citations = await annotate_citations(
        ctx.session, ctx.viewer, text, citations, preview=ctx.preview_drafts
    )
    primary = ctx.chain.clients_for(scope)
    # C7 + 9E E3: "backup AI" also when a later Groq model (same provider) answered
    backup = bool(primary) and (provider, model) != (primary[0].provider, primary[0].model)
    _route(ctx, "ai_and_code" if checks.get("by_code") else "ai")
    outcome = Outcome(
        "answer",
        text,
        citations=citations,
        checks=checks,
        backup_provider=backup,
        partial=cut or bool(gaps) or unsure,
        offer_coordinator=bool(gaps),
        conflict=bool(evidence.differences or (evidence.plan and evidence.plan.conflicts)),
        **common,
    )
    yield await _finish(ctx, outcome)
