"""Why this answer? (DECISIONS D80): one question, every step of the pipeline, for staff.

POST /debug/ask runs the normal answer code (the same search, prompt, model and checks as
/ask) and returns what each step did. Nothing is saved (a rolled-back savepoint).

- Staff and admins only, and only when it is on (development, or RAG_DEBUG=true): else 404.
- By default it searches as a student, so staff see what a student gets. The one permission
  filter decides what is found, as everywhere.
- It counts against the same limits as a normal question (it uses one AI answer).
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.ask import ChainDep, EmbedderDep, clean_question
from app.api.deps import CurrentUser, RedisDep, SessionDep, SettingsDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import utcnow
from app.models import Conversation, Message
from app.services.ask_limits import WorkspaceQuota, check_ask_limits
from app.services.authentication.permissions import Viewer
from app.services.rag.generation.answer import AskContext, answer_events
from app.services.rag.preprocessing.pii import mask_personal_data, workspace_roll_pattern

router = APIRouter(prefix="/debug", tags=["debug"])
StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]

REASONS = {
    "weak_search": "Search found nothing close enough, so the AI was not asked.",
    "model_not_found": "The AI read the sources below and said the answer is not in them.",
    "no_citation": "The AI answered without naming a source, so the answer was not shown.",
    "check_removed": "The AI answered, but no sentence passed the check against its sources.",
}


class DebugIn(BaseModel):
    question: str = Field(max_length=10_000)
    as_student: bool = Field(default=True, description="Search what a student may see.")


class DebugHit(BaseModel):
    rank: int
    source: int | None = Field(description="n of [Sn] when the AI got this part, else null.")
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_date: str | None
    page: int | None
    section: str | None
    similarity: float | None
    vector_rank: int | None
    keyword_rank: int | None
    score: float
    content: str


class Dropped(BaseModel):
    text: str
    reason: str
    numbers: list[int]
    kept_part: str | None = None


class PromptMessage(BaseModel):
    role: str
    content: str


class DebugOut(BaseModel):
    question: str
    question_used: str | None = None
    queries: list[str] = []
    corrections: dict[str, str] = {}
    parts: list[str] = []
    named_documents: list[str] = []
    academic_years: list[int] = []
    evidence: dict[str, Any] = {}  # D83: the parts, table rows and dates found by code
    weak: bool | None = None
    best_similarity: float | None = None
    rerank: bool = Field(description="Is the optional AI reranking on? (off by default)")
    hits: list[DebugHit] = []
    notes: list[str] = []
    context: str = ""
    prompt: list[PromptMessage] = []
    raw_answer: str | None = None
    attempts: list[dict[str, Any]] = Field(
        default=[], description="Every AI reply with the sources it had, first to last (D87)"
    )
    ai: dict[str, Any] = Field(
        default={}, description="ANSWER_ENGINE=ai: plan, searches, facts, removed claims (D90)"
    )
    dropped: list[Dropped] = []
    providers_skipped: list[dict[str, Any]] = Field(
        default=[], description="AI models that did not answer this question, and why (D88)"
    )
    final_route: str | None = Field(
        None, description="code, ai, ai_and_code, code_after_ai, weak_search, check_removed, ..."
    )
    answer_type: str
    answer: str
    citations: list[dict[str, Any]] = []
    not_found_reason: str | None = None
    not_found_explained: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    latency_ms: int | None = None
    status: str | None = Field(None, description="COMPLETE, PARTIAL, CONFLICT, ...")
    trace_id: str | None = Field(None, description="The request id in every log line")


@router.post("/ask", response_model=DebugOut)
async def debug_ask(
    body: DebugIn,
    request: Request,
    current: StaffDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    chain: ChainDep,
    embedder: EmbedderDep,
) -> DebugOut:
    """Answer a question and show every step. Nothing is saved."""
    if not settings.rag_debug_on:
        raise AppError(404, "not_found", "Not found.")
    question = clean_question(body.question, settings.QUESTION_MAX_CHARS)
    question = mask_personal_data(question, workspace_roll_pattern(current.workspace))
    await check_ask_limits(redis, settings, user=current.user, ip=ratelimit.client_ip(request))
    quota = WorkspaceQuota.for_workspace(redis, settings, current.workspace)
    if await quota.reached():
        raise AppError(429, "daily_cap", "Today's AI answers are used up. Try again tomorrow.")
    nested = await session.begin_nested()  # rolled back below: a debug question is not kept
    conversation = Conversation(
        workspace_id=current.workspace_id, user_id=current.user.id, title="debug"
    )
    session.add(conversation)
    await session.flush()
    message = Message(
        workspace_id=current.workspace_id,
        conversation_id=conversation.id,
        role="user",
        content=question,
        created_at=utcnow(),
        origin="preview",
    )
    session.add(message)
    await session.flush()
    viewer = Viewer(current.workspace_id, "member") if body.as_student else Viewer.of(current)
    trace: dict[str, Any] = {}
    last: dict[str, Any] = {}
    ctx = AskContext(
        session=session,
        settings=settings,
        chain=chain,
        embedder=embedder,
        viewer=viewer,
        workspace=current.workspace,
        conversation=conversation,
        user_message=message,
        history=[],
        on_llm_use=quota.try_consume,
        search_rewrite_chain=request.app.state.search_rewrite_chain,
        trace=trace,
        dry_run=True,
    )
    try:
        async for event in answer_events(ctx):
            if event.name in ("done", "error"):
                last = event.data
    finally:
        if nested.is_active:
            await nested.rollback()
    reason = (last.get("checks") or {}).get("reason")
    return DebugOut(
        **trace,
        question=question,
        rerank=settings.LLM_RERANK,
        answer_type=last.get("answer_type", "error"),
        answer=last.get("content", ""),
        citations=last.get("citations", []),
        not_found_reason=reason,
        not_found_explained=REASONS.get(reason or ""),
        provider=last.get("provider"),
        model=last.get("model"),
        prompt_version=last.get("prompt_version"),
        latency_ms=last.get("latency_ms"),
        status=last.get("status"),
        trace_id=last.get("trace_id"),
    )
