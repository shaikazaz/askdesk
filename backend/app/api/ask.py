"""Ask and search (SPEC D1-D4, E1-E6).

POST /ask streams the answer as Server-Sent Events: meta, token, citation, done, error.
Checks that can fail with a normal HTTP error run before the stream starts: the question
(422), rate limits (429) and the conversation (404 if it is not the caller's own).

GET /search shows the raw hybrid search hits (members, staff, admins; guests may only ask).
Both use the one permission filter; draft preview only widens the view of staff (B6).
"""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, RedisDep, SessionDep, SettingsDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import utcnow
from app.models import Conversation, Message
from app.providers.base import Embedder, EmbeddingError
from app.providers.chain import LLMChain
from app.services import flags
from app.services.ask_limits import WorkspaceQuota, check_ask_limits
from app.services.authentication.permissions import Viewer
from app.services.documents import profiles
from app.services.rag.generation.answer import AskContext, Event, answer_events, message_origin
from app.services.rag.preprocessing.pii import mask_personal_data, workspace_roll_pattern
from app.services.rag.query.rewrite import Turn
from app.services.rag.retrieval.search import hybrid_search

router = APIRouter(tags=["ask"])

AskerDep = Annotated[
    CurrentUser, Depends(require_roles("member", "staff", "admin", allow_guests=True))
]
SearcherDep = Annotated[CurrentUser, Depends(require_roles("member", "staff", "admin"))]

CONVERSATION_NOT_FOUND = "Conversation not found."
ALREADY_ASKED = "This question is already being answered."
EMPTY_QUESTION = "Please type a question."
SSE_HEADERS = {"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"}
SEARCH_PER_MINUTE = 30


def get_llm_chain(request: Request) -> LLMChain:
    return request.app.state.llm_chain


def get_embedder(request: Request) -> Embedder:
    return request.app.state.embedder


ChainDep = Annotated[LLMChain, Depends(get_llm_chain)]
EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


class AskIn(BaseModel):
    question: str = Field(max_length=10_000, description="At most 500 characters after trimming.")
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Continue a conversation (follow-up questions)."
    )
    question_id: uuid.UUID | None = Field(
        default=None,
        description="An id the client makes for this question. Send the same one to try again: "
        "the question is then stored once, and the new answer replaces the failed one.",
    )
    preview_drafts: bool = Field(
        default=False, description="Staff only: also search draft documents (SPEC B6)."
    )
    skip_verified: bool = Field(
        default=False,
        description='"Not my question": skip the verified answer, use normal search (SPEC F3).',
    )


class ClosingStreamingResponse(StreamingResponse):
    """9G G-AN2: when the client goes away, Starlette stops reading the stream but doesn't
    close it; Python closed it later (garbage collection), after the request's database
    session was gone, so the "closed mid-answer" row was never saved. Close it here, inside
    the request, shielded from the cancellation."""

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()  # type: ignore[attr-defined]


def sse(event: Event) -> str:
    return f"event: {event.name}\ndata: {json.dumps(event.data, ensure_ascii=False)}\n\n"


def clean_question(raw: str, max_chars: int) -> str:
    question = raw.strip()
    if not question:
        raise AppError(422, "validation_error", EMPTY_QUESTION)
    if len(question) > max_chars:
        raise AppError(
            422, "question_too_long", f"Questions can be at most {max_chars} characters."
        )
    return question


async def _asked_before(
    session, current: CurrentUser, question_id: uuid.UUID | None, question: str
) -> Message | None:
    """The stored question that this request tries again: the asker's own, with the same text,
    and still the newest one of its chat. Anything else is a new question."""
    if question_id is None:
        return None
    asked = await session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.id == question_id,
            Message.role == "user",
            Conversation.workspace_id == current.workspace_id,
            Conversation.user_id == current.user.id,  # only your own (SPEC A1, I1)
        )
    )
    if asked is None or asked.content != question:
        return None
    newest = await session.scalar(
        select(Message.id)
        .where(Message.conversation_id == asked.conversation_id, Message.role == "user")
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return asked if newest == asked.id else None


async def _conversation(
    session,
    current: CurrentUser,
    conversation_id,
    question: str,
    roll=None,
    *,
    skip_verified=False,
    before: Message | None = None,
):
    """The chat and its earlier turns. before: the question that is tried again; it and its
    failed answer are not history."""
    if before is not None:
        conversation_id = before.conversation_id
    if conversation_id is None:
        conversation = Conversation(
            workspace_id=current.workspace_id, user_id=current.user.id, title=question[:200]
        )
        session.add(conversation)
        await session.flush()
        return conversation, []
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == current.workspace_id,
                Conversation.user_id == current.user.id,  # only your own (SPEC A1, I1)
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise AppError(404, "not_found", CONVERSATION_NOT_FOUND)
    rows = await session.execute(
        select(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.answer_type.is_distinct_from("error"),  # "the AI is down" is no answer
            *([Message.created_at < before.created_at] if before is not None else []),
        )
        .order_by(Message.created_at.desc(), Message.id)
        .limit(20)
    )
    messages = list(reversed(list(rows.scalars())))
    if skip_verified and before is None and messages and messages[-1].answer_type == "verified":
        # 9C C8: "Not my question": the rejected verified answer (and the question it was
        # given for, asked again now) must not steer the follow-up rewrite.
        messages = messages[:-2] if len(messages) >= 2 else []
    # Rows saved before 9C may hold unmasked text: mask again before it reaches the LLM.
    history = [Turn(m.role, mask_personal_data(m.content, roll)) for m in messages]
    return conversation, history


async def _free_id(session, wanted: uuid.UUID | None) -> uuid.UUID:
    """The client's id for a new question, or a fresh one if it is taken already."""
    if wanted is None or await session.get(Message, wanted) is not None:
        return uuid.uuid4()
    return wanted


@router.post(
    "/ask",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-Sent Events: meta, token, citation, done, error.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def ask(
    body: AskIn,
    request: Request,
    current: AskerDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    chain: ChainDep,
    embedder: EmbedderDep,
) -> StreamingResponse:
    """Ask a question; the answer streams back with [S#] citations."""
    question = clean_question(body.question, settings.QUESTION_MAX_CHARS)
    # SPEC I4 (9C P1): phone numbers, emails and roll numbers are masked before the question
    # is stored or sent to any LLM ("AP*****03", like the B7 warning). The chat already
    # warned the user before sending.
    roll = workspace_roll_pattern(current.workspace)
    question = mask_personal_data(question, roll)
    # E5: per-user (guests: per-IP) limits -> 429; daily workspace cap -> verified only.
    remaining = await check_ask_limits(
        redis, settings, user=current.user, ip=ratelimit.client_ip(request)
    )
    quota = WorkspaceQuota.for_workspace(redis, settings, current.workspace)
    verified_only = await quota.reached()
    asked_before = await _asked_before(session, current, body.question_id, question)
    conversation, history = await _conversation(
        session,
        current,
        body.conversation_id,
        question,
        roll,
        skip_verified=body.skip_verified,
        before=asked_before,
    )
    conversation.updated_at = utcnow()
    # Review P-BE1: previewing drafts is a staff option. The permission filter already ignores
    # it for members and guests; the "preview" label (left out of Insights) must ignore it too.
    preview = body.preview_drafts and Viewer.of(current).is_staff
    user_message = asked_before or Message(
        id=await _free_id(session, body.question_id),
        workspace_id=current.workspace_id,
        conversation_id=conversation.id,
        role="user",
        content=question,
        created_at=utcnow(),
        origin=message_origin(preview, body.skip_verified),  # 9G TR7
    )
    session.add(user_message)
    try:
        await session.commit()  # the question is safe before anything else happens
    except IntegrityError as exc:  # the same id twice at the same moment
        await session.rollback()
        raise AppError(409, "already_asked", ALREADY_ASKED) from exc

    ctx = AskContext(
        session=session,
        settings=settings,
        chain=chain,
        embedder=embedder,
        viewer=Viewer.of(current),
        workspace=current.workspace,
        conversation=conversation,
        user_message=user_message,
        history=history,
        preview_drafts=preview,
        verified_only=verified_only,
        on_llm_use=quota.try_consume,
        remaining_today=remaining,
        verified_matching=await flags.is_enabled(
            session, current.workspace_id, flags.VERIFIED_MATCHING
        ),
        skip_verified=body.skip_verified,
        search_rewrite_chain=request.app.state.search_rewrite_chain,
        profile=profiles.profile_of(current.user.profile),  # 9E E1
    )

    async def stream() -> AsyncIterator[str]:
        events = answer_events(ctx)
        try:
            async for event in events:
                yield sse(event)
        finally:
            with anyio.CancelScope(shield=True):
                await events.aclose()  # 9G G-AN2: answer_events saves a disconnect now

    return ClosingStreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


class SearchHitOut(BaseModel):
    rank: int
    score: float
    vector_rank: int | None
    keyword_rank: int | None
    similarity: float | None
    document_id: uuid.UUID
    title: str
    doc_date: str | None
    status: str
    page: int | None
    section: str | None
    is_ocr: bool
    chunk_index: int
    content: str


class SearchOut(BaseModel):
    query: str
    weak: bool = Field(description="True when an answer would be 'not found' without an LLM call.")
    best_similarity: float | None
    vector_count: int
    keyword_count: int
    hits: list[SearchHitOut]


@router.get("/search", response_model=SearchOut)
async def search(
    current: SearcherDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    embedder: EmbedderDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    preview_drafts: bool = False,
) -> SearchOut:
    """Hybrid search hits for a query, through the permission filter (SPEC D1, D2, B6)."""
    await ratelimit.hit(redis, "search", str(current.user.id), SEARCH_PER_MINUTE, 60)
    query = q.strip()
    try:
        (vector,) = await embedder.embed([query])
    except EmbeddingError:
        vector = None
    result = await hybrid_search(
        session,
        Viewer.of(current),
        query,
        vector,
        settings=settings,
        preview_drafts=preview_drafts,
    )
    return SearchOut(
        query=query,
        weak=result.is_weak(
            settings.SEARCH_MIN_SIMILARITY,
            any_min_similarity=settings.SEARCH_MIN_SIMILARITY_ANY,
        ),
        best_similarity=result.best_similarity,
        vector_count=result.vector_count,
        keyword_count=result.keyword_count,
        hits=[
            SearchHitOut(
                rank=i,
                score=h.score,
                vector_rank=h.vector_rank,
                keyword_rank=h.keyword_rank,
                similarity=h.similarity,
                document_id=h.document.id,
                title=h.document.title,
                doc_date=h.document.doc_date.isoformat() if h.document.doc_date else None,
                status=h.document.status,
                page=h.chunk.page,
                section=h.chunk.section,
                is_ocr=h.chunk.is_ocr,
                chunk_index=h.chunk.chunk_index,
                content=h.chunk.content,
            )
            for i, h in enumerate(result.hits, start=1)
        ],
    )
