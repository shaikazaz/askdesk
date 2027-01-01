"""Verified answers and knowledge gaps (SPEC F2, F4). Staff and admins only.

- Propose: a question + answer + the source documents it relies on (published ones), or
  mark the question as a knowledge gap (the documents don't answer it).
- Approve: by a DIFFERENT staff member than the proposer (self-approval -> 403; the
  database has the same rule as a CHECK constraint). Only approved answers are served.
- Edit: adds a new revision to the same group, which needs approval again. The approved
  revision is served until the new one is approved; approving archives the older ones.
- needs_review (F4): a source was replaced, unpublished or deleted. Not served until a
  staff member (again not the proposer) re-approves it; each source then moves to the
  published version of its document, or the approver picks new sources.
- Every propose, approve, reject, edit, archive and knowledge gap is in the audit log.
"""

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, SessionDep, require_roles
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Document, Escalation, User, VerifiedAnswer, VerifiedAnswerSource
from app.models.verified import VERIFIED_STATUSES
from app.providers.base import Embedder, EmbeddingError
from app.services import audit
from app.services.rag.preprocessing.pii import mask_personal_data, workspace_roll_pattern
from app.services.rag.retrieval.verified import has_relative_date

router = APIRouter(prefix="/verified-answers", tags=["verified answers"])
log = get_logger("app.api.verified_answers")

StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
Status = Literal["proposed", "approved", "rejected", "needs_review", "archived"]
assert set(VERIFIED_STATUSES) == set(Status.__args__)  # noqa: S101  # in step with the DB

NOT_FOUND = "Verified answer not found."
QUESTION_MAX = 500
ANSWER_MAX = 5000
REASON_MAX = 1000
MAX_SOURCES = 10
APPROVABLE = ("proposed", "needs_review")
SEARCH_DOWN = "Search is not available right now, so the question can't be saved. Try again."


def get_embedder(request: Request) -> Embedder:
    return request.app.state.embedder


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


# --- models -------------------------------------------------------------------------------


class SourceDocOut(BaseModel):
    document_id: uuid.UUID
    title: str
    version: int
    status: str
    doc_date: dt.date | None
    published_version_id: uuid.UUID | None = Field(
        description="The published version of this document, when this one is not it (F4)."
    )


class VerifiedAnswerOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    revision: int
    question: str
    answer: str
    status: Status
    is_knowledge_gap: bool
    review_reason: str | None
    escalation_id: uuid.UUID | None
    proposed_by_email: str | None
    approved_by_email: str | None
    approved_at: dt.datetime | None
    rejected_by_email: str | None
    rejected_at: dt.datetime | None
    reject_reason: str | None
    created_at: dt.datetime
    sources: list[SourceDocOut]
    can_approve: bool = Field(description="False for your own proposals (SPEC F2).")


class RevisionOut(BaseModel):
    id: uuid.UUID
    revision: int
    status: Status
    is_knowledge_gap: bool
    proposed_by_email: str | None
    created_at: dt.datetime


class VerifiedAnswerDetailOut(VerifiedAnswerOut):
    revisions: list[RevisionOut]


class ProposeIn(BaseModel):
    question: str = Field(max_length=10_000)
    answer: str | None = Field(default=None, max_length=50_000)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    knowledge_gap: bool = Field(
        default=False, description="The documents don't answer it: no answer, no sources."
    )
    escalation_id: uuid.UUID | None = None


class EditIn(BaseModel):
    question: str = Field(max_length=10_000)
    answer: str = Field(max_length=50_000)
    document_ids: list[uuid.UUID] = Field(max_length=50)


class ApproveIn(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(
        default=None,
        max_length=50,
        description="New sources. Default: each source's published version.",
    )


class RejectIn(BaseModel):
    reason: str | None = Field(default=None, max_length=10_000)


# --- helpers ------------------------------------------------------------------------------


def _clean(raw: str | None, max_chars: int, what: str, *, required: bool = True) -> str:
    value = (raw or "").strip()
    if required and not value:
        raise AppError(422, "validation_error", f"Please type the {what}.")
    if len(value) > max_chars:
        raise AppError(
            422, "validation_error", f"The {what} can be at most {max_chars} characters."
        )
    return value


async def _embed(embedder: Embedder, question: str) -> list[float]:
    try:
        (vector,) = await embedder.embed([question])
    except EmbeddingError as exc:
        log.warning("verified_question_embedding_failed", error=str(exc)[:200])
        raise AppError(503, "embedding_unavailable", SEARCH_DOWN) from exc
    return vector


async def _published_docs(
    session: AsyncSession, current: CurrentUser, ids: list[uuid.UUID]
) -> list[Document]:
    """The chosen source documents: 1 to 10, each published in this workspace."""
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise AppError(422, "sources_required", "Pick at least one source document.")
    if len(unique) > MAX_SOURCES:
        raise AppError(422, "too_many_sources", f"Pick at most {MAX_SOURCES} documents.")
    rows = await session.execute(
        select(Document).where(
            Document.id.in_(unique), Document.workspace_id == current.workspace_id
        )
    )
    docs = {d.id: d for d in rows.scalars()}
    for doc_id in unique:
        doc = docs.get(doc_id)
        if doc is None:
            raise AppError(422, "source_not_found", "A chosen source document was not found.")
        if doc.status != "published":
            raise AppError(
                422,
                "source_not_published",
                f'"{doc.title}" (version {doc.version}) is not published. Pick published '
                "documents only.",
            )
    return [docs[i] for i in unique]


def _link_sources(session: AsyncSession, answer: VerifiedAnswer, docs: list[Document]) -> None:
    for doc in docs:
        session.add(
            VerifiedAnswerSource(
                workspace_id=answer.workspace_id,
                verified_answer_id=answer.id,
                document_id=doc.id,
            )
        )


async def _lock_group(
    session: AsyncSession, current: CurrentUser, group_id: uuid.UUID
) -> list[VerifiedAnswer]:
    """Every revision of one answer, locked in id order (edits and approvals of the same
    answer run one at a time)."""
    rows = await session.execute(
        select(VerifiedAnswer)
        .where(
            VerifiedAnswer.workspace_id == current.workspace_id,
            VerifiedAnswer.group_id == group_id,
        )
        .order_by(VerifiedAnswer.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def _get(session: AsyncSession, current: CurrentUser, answer_id: uuid.UUID):
    answer = (
        await session.execute(
            select(VerifiedAnswer)
            .where(
                VerifiedAnswer.id == answer_id,
                VerifiedAnswer.workspace_id == current.workspace_id,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if answer is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return answer


async def _get_locked(session: AsyncSession, current: CurrentUser, answer_id: uuid.UUID):
    """(the revision, every revision of its group), all locked."""
    base = await _get(session, current, answer_id)
    group = await _lock_group(session, current, base.group_id)
    answer = next((a for a in group if a.id == answer_id), None)
    if answer is None:  # never seen: rows are not deleted
        raise AppError(404, "not_found", NOT_FOUND)
    return answer, group


async def _emails(session: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = await session.execute(select(User.id, User.email).where(User.id.in_(wanted)))
    return {k: v for k, v in rows.all()}


async def _sources(
    session: AsyncSession, answer_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[SourceDocOut]]:
    if not answer_ids:
        return {}
    rows = (
        await session.execute(
            select(VerifiedAnswerSource.verified_answer_id, Document)
            .join(Document, Document.id == VerifiedAnswerSource.document_id)
            .where(VerifiedAnswerSource.verified_answer_id.in_(answer_ids))
            .order_by(Document.title, Document.version)
        )
    ).all()
    groups = {d.version_group_id for _, d in rows if d.status != "published"}
    published: dict[uuid.UUID, uuid.UUID] = {}
    if groups:
        found = await session.execute(
            select(Document.version_group_id, Document.id).where(
                Document.version_group_id.in_(groups), Document.status == "published"
            )
        )
        published = {k: v for k, v in found.all()}
    out: dict[uuid.UUID, list[SourceDocOut]] = {i: [] for i in answer_ids}
    for answer_id, d in rows:
        out[answer_id].append(
            SourceDocOut(
                document_id=d.id,
                title=d.title,
                version=d.version,
                status=d.status,
                doc_date=d.doc_date,
                published_version_id=(
                    None if d.status == "published" else published.get(d.version_group_id)
                ),
            )
        )
    return out


def _can_approve(answer: VerifiedAnswer, current: CurrentUser) -> bool:
    return (
        answer.status in APPROVABLE
        and not answer.is_knowledge_gap
        and answer.proposed_by != current.user.id
    )


async def _outs(
    session: AsyncSession, current: CurrentUser, answers: list[VerifiedAnswer]
) -> list[VerifiedAnswerOut]:
    emails = await _emails(
        session,
        {a.proposed_by for a in answers}
        | {a.approved_by for a in answers}
        | {a.rejected_by for a in answers},
    )
    sources = await _sources(session, [a.id for a in answers])
    return [
        VerifiedAnswerOut(
            id=a.id,
            group_id=a.group_id,
            revision=a.revision,
            question=a.question,
            answer=a.answer,
            status=a.status,  # type: ignore[arg-type]
            is_knowledge_gap=a.is_knowledge_gap,
            review_reason=a.review_reason,
            escalation_id=a.escalation_id,
            proposed_by_email=emails.get(a.proposed_by) if a.proposed_by else None,
            approved_by_email=emails.get(a.approved_by) if a.approved_by else None,
            approved_at=a.approved_at,
            rejected_by_email=emails.get(a.rejected_by) if a.rejected_by else None,
            rejected_at=a.rejected_at,
            reject_reason=a.reject_reason,
            created_at=a.created_at,
            sources=sources.get(a.id, []),
            can_approve=_can_approve(a, current),
        )
        for a in answers
    ]


async def _detail(
    session: AsyncSession, current: CurrentUser, answer: VerifiedAnswer
) -> VerifiedAnswerDetailOut:
    await session.refresh(answer)
    (out,) = await _outs(session, current, [answer])
    rows = await session.execute(
        select(VerifiedAnswer)
        .where(
            VerifiedAnswer.workspace_id == current.workspace_id,
            VerifiedAnswer.group_id == answer.group_id,
        )
        .order_by(VerifiedAnswer.revision.desc())
    )
    revisions = list(rows.scalars())
    emails = await _emails(session, {r.proposed_by for r in revisions})
    return VerifiedAnswerDetailOut(
        **out.model_dump(),
        revisions=[
            RevisionOut(
                id=r.id,
                revision=r.revision,
                status=r.status,  # type: ignore[arg-type]
                is_knowledge_gap=r.is_knowledge_gap,
                proposed_by_email=emails.get(r.proposed_by) if r.proposed_by else None,
                created_at=r.created_at,
            )
            for r in revisions
        ],
    )


RELATIVE_DATE = (
    'This question depends on the day it is asked ("tomorrow", "next week", "this year"). '
    'Write the real date or year instead, for example "Is 3 November 2026 a holiday?".'
)


def _no_relative_date(question: str) -> None:
    """9C C1: a verified answer is fixed text; served for "Is tomorrow a holiday?" it would
    be wrong on every other day."""
    if has_relative_date(question):
        raise AppError(422, "relative_date", RELATIVE_DATE)


def _public_question(current: CurrentUser, question: str) -> str:
    """SPEC I4 (9C P2): other students see a verified answer's question ("Verified answer
    to: ..."), so phone numbers, emails and roll numbers are masked before it is saved."""
    return mask_personal_data(question, workspace_roll_pattern(current.workspace))


def _audit(
    session: AsyncSession, current: CurrentUser, action: str, answer: VerifiedAnswer, **details
) -> None:
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action=action,
        target_type="verified_answer",
        target_id=answer.id,
        details={"group_id": str(answer.group_id), "revision": answer.revision, **details},
    )


async def _commit(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:  # the one-proposal / one-approved-per-group indexes
        await session.rollback()
        raise AppError(
            409, "conflict", "Someone else changed this answer at the same time. Reload."
        ) from exc


# --- endpoints ----------------------------------------------------------------------------


@router.get("", response_model=list[VerifiedAnswerOut])
async def list_verified_answers(
    current: StaffDep,
    session: SessionDep,
    status_filter: Annotated[Status | None, Query(alias="status")] = None,
    kind: Literal["answer", "gap"] | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[VerifiedAnswerOut]:
    """Oldest first. kind=gap is the knowledge-gap list; status=needs_review shows answers
    whose sources changed (SPEC F4)."""
    query = select(VerifiedAnswer).where(VerifiedAnswer.workspace_id == current.workspace_id)
    if status_filter is not None:
        query = query.where(VerifiedAnswer.status == status_filter)
    if kind is not None:
        query = query.where(VerifiedAnswer.is_knowledge_gap.is_(kind == "gap"))
    rows = await session.execute(
        query.order_by(VerifiedAnswer.created_at, VerifiedAnswer.id).limit(limit).offset(offset)
    )
    return await _outs(session, current, list(rows.scalars()))


@router.post("", status_code=status.HTTP_201_CREATED, response_model=VerifiedAnswerDetailOut)
async def propose(
    body: ProposeIn, current: StaffDep, session: SessionDep, embedder: EmbedderDep
) -> VerifiedAnswerDetailOut:
    """Propose a verified answer (needs another staff member's approval), or record a
    knowledge gap."""
    question = _public_question(current, _clean(body.question, QUESTION_MAX, "question"))
    if body.knowledge_gap:
        if body.document_ids:
            raise AppError(422, "validation_error", "A knowledge gap has no source documents.")
        answer_text = _clean(body.answer, ANSWER_MAX, "note", required=False)
        docs: list[Document] = []
    else:
        answer_text = _clean(body.answer, ANSWER_MAX, "answer")
        _no_relative_date(question)
        docs = await _published_docs(session, current, body.document_ids)
    if body.escalation_id is not None:
        found = await session.scalar(
            select(Escalation.id).where(
                Escalation.id == body.escalation_id,
                Escalation.workspace_id == current.workspace_id,
            )
        )
        if found is None:
            raise AppError(404, "not_found", "Escalation not found.")
        if not body.knowledge_gap:
            # 9C2 TR4: one escalation, one verified answer (edit it to change it); several
            # approved answers to one question could contradict each other.
            existing = await session.scalar(
                select(VerifiedAnswer.id).where(
                    VerifiedAnswer.workspace_id == current.workspace_id,
                    VerifiedAnswer.escalation_id == body.escalation_id,
                    VerifiedAnswer.is_knowledge_gap.is_(False),
                    VerifiedAnswer.status.in_(("proposed", "approved", "needs_review")),
                )
            )
            if existing is not None:
                raise AppError(
                    409,
                    "already_proposed",
                    "This escalation already has a verified answer. Edit that one instead.",
                )
    vector = await _embed(embedder, question)
    answer = VerifiedAnswer(
        workspace_id=current.workspace_id,
        question=question,
        question_embedding=vector,
        answer=answer_text,
        status="proposed",
        is_knowledge_gap=body.knowledge_gap,
        escalation_id=body.escalation_id,
        proposed_by=current.user.id,
        created_at=utcnow(),
    )
    session.add(answer)
    await session.flush()
    _link_sources(session, answer, docs)
    _audit(
        session,
        current,
        "knowledge_gap" if body.knowledge_gap else "propose",
        answer,
        question_len=len(question),  # SPEC I4 (9C P3): never the text, it is kept 365 days
        sources=[str(d.id) for d in docs],
    )
    await _commit(session)
    return await _detail(session, current, answer)


@router.get("/{answer_id}", response_model=VerifiedAnswerDetailOut)
async def get_verified_answer(
    answer_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> VerifiedAnswerDetailOut:
    return await _detail(session, current, await _get(session, current, answer_id))


@router.post(
    "/{answer_id}/revisions",
    status_code=status.HTTP_201_CREATED,
    response_model=VerifiedAnswerDetailOut,
)
async def edit(
    answer_id: uuid.UUID,
    body: EditIn,
    current: StaffDep,
    session: SessionDep,
    embedder: EmbedderDep,
) -> VerifiedAnswerDetailOut:
    """Edit = a new revision that needs approval again. Answering a knowledge gap is an
    edit of the gap. A pending proposal of the same answer is replaced by this one."""
    await _get(session, current, answer_id)  # 404 first, before any other check
    question = _public_question(current, _clean(body.question, QUESTION_MAX, "question"))
    answer_text = _clean(body.answer, ANSWER_MAX, "answer")
    _no_relative_date(question)
    docs = await _published_docs(session, current, body.document_ids)
    vector = await _embed(embedder, question)  # before the locks: it is a network call
    base, group = await _get_locked(session, current, answer_id)
    if base.status == "archived":
        raise AppError(409, "archived", "This revision is archived. Edit the newest one.")
    superseded = [
        a for a in group if a.status == "proposed" and not a.is_knowledge_gap and a.id != base.id
    ]
    if base.status == "proposed" and not base.is_knowledge_gap:
        superseded.append(base)
    for old in superseded:
        old.status = "archived"
        old.review_reason = "Replaced by a newer edit before approval."
    await session.flush()
    new = VerifiedAnswer(
        workspace_id=current.workspace_id,
        group_id=base.group_id,
        revision=max(a.revision for a in group) + 1,
        question=question,
        question_embedding=vector,
        answer=answer_text,
        status="proposed",
        escalation_id=base.escalation_id,
        proposed_by=current.user.id,
        created_at=utcnow(),
    )
    session.add(new)
    await session.flush()
    _link_sources(session, new, docs)
    _audit(
        session,
        current,
        "edit",
        new,
        from_revision=base.revision,
        superseded=[str(a.id) for a in superseded],
        sources=[str(d.id) for d in docs],
    )
    await _commit(session)
    return await _detail(session, current, new)


async def _sources_for_approval(
    session: AsyncSession, current: CurrentUser, answer: VerifiedAnswer, body: ApproveIn
) -> list[Document]:
    """The approver's choice, or each current source moved to its published version (F4)."""
    if body.document_ids is not None:
        return await _published_docs(session, current, body.document_ids)
    rows = await session.execute(
        select(Document)
        .join(VerifiedAnswerSource, VerifiedAnswerSource.document_id == Document.id)
        .where(VerifiedAnswerSource.verified_answer_id == answer.id)
    )
    current_docs = list(rows.scalars())
    if not current_docs:
        raise AppError(
            409,
            "sources_required",
            "This answer has no source documents left. Edit it to pick new ones.",
        )
    chosen: list[Document] = []
    for doc in current_docs:
        if doc.status != "published":
            newer = (
                await session.execute(
                    select(Document).where(
                        Document.workspace_id == current.workspace_id,
                        Document.version_group_id == doc.version_group_id,
                        Document.status == "published",
                    )
                )
            ).scalar_one_or_none()
            if newer is None:
                raise AppError(
                    409,
                    "source_not_published",
                    f'"{doc.title}" has no published version any more. Edit the answer to '
                    "pick new sources.",
                )
            doc = newer
        if doc not in chosen:
            chosen.append(doc)
    return chosen


@router.post("/{answer_id}/approve", response_model=VerifiedAnswerDetailOut)
async def approve(
    answer_id: uuid.UUID,
    current: StaffDep,
    session: SessionDep,
    embedder: EmbedderDep,
    body: ApproveIn | None = None,
) -> VerifiedAnswerDetailOut:
    """Approve (or re-approve after needs_review). Never your own proposal: 403."""
    body = body or ApproveIn()
    answer, group = await _get_locked(session, current, answer_id)
    if answer.is_knowledge_gap:
        raise AppError(409, "knowledge_gap", "A knowledge gap has no answer to approve.")
    if answer.status not in APPROVABLE:
        raise AppError(409, "not_approvable", f"A {answer.status} answer can't be approved.")
    if answer.proposed_by == current.user.id:
        raise AppError(
            403,
            "self_approval",
            "You proposed this answer, so a different staff member must approve it.",
        )
    _no_relative_date(answer.question)
    newer = [
        a
        for a in group
        if a.revision > answer.revision and a.status != "archived" and not a.is_knowledge_gap
    ]
    if newer:
        # 9C2 TR8: approving an old revision silently archived a newer edit
        raise AppError(
            409,
            "newer_revision",
            f"Revision {max(a.revision for a in newer)} is newer. Approve or edit that one.",
        )
    docs = await _sources_for_approval(session, current, answer, body)
    if answer.question_embedding is None:
        answer.question_embedding = await _embed(embedder, answer.question)
    re_approval = answer.status == "needs_review"
    archived = []
    for other in group:
        if other.id != answer.id and (
            other.status in ("approved", "needs_review")
            or (other.is_knowledge_gap and other.status == "proposed")
        ):
            other.status = "archived"
            archived.append(str(other.id))
    await session.flush()  # free the group's one "approved" slot first
    await session.execute(
        delete(VerifiedAnswerSource).where(VerifiedAnswerSource.verified_answer_id == answer.id)
    )
    _link_sources(session, answer, docs)
    answer.status = "approved"
    answer.approved_by = current.user.id
    answer.approved_at = utcnow()
    answer.review_reason = None
    if answer.escalation_id is not None:
        # 9C2 TR3: a knowledge gap recorded for this escalation is answered now
        gaps = await session.scalars(
            select(VerifiedAnswer).where(
                VerifiedAnswer.workspace_id == current.workspace_id,
                VerifiedAnswer.escalation_id == answer.escalation_id,
                VerifiedAnswer.is_knowledge_gap.is_(True),
                VerifiedAnswer.status == "proposed",
                VerifiedAnswer.group_id != answer.group_id,
            )
        )
        for gap in gaps:
            gap.status = "archived"
            gap.review_reason = "Answered by an approved verified answer."
            archived.append(str(gap.id))
    _audit(
        session,
        current,
        "approve",
        answer,
        re_approval=re_approval,
        archived=archived,
        sources=[str(d.id) for d in docs],
    )
    await _commit(session)
    return await _detail(session, current, answer)


@router.post("/{answer_id}/reject", response_model=VerifiedAnswerDetailOut)
async def reject(
    answer_id: uuid.UUID, current: StaffDep, session: SessionDep, body: RejectIn | None = None
) -> VerifiedAnswerDetailOut:
    """Reject a proposal (or a needs_review answer that should not come back)."""
    reason = _clean(body.reason if body else None, REASON_MAX, "reason", required=False)
    answer, _ = await _get_locked(session, current, answer_id)
    if answer.is_knowledge_gap:
        raise AppError(409, "knowledge_gap", "Close a knowledge gap instead of rejecting it.")
    if answer.status not in APPROVABLE:
        raise AppError(409, "not_rejectable", f"A {answer.status} answer can't be rejected.")
    answer.status = "rejected"
    answer.rejected_by = current.user.id
    answer.rejected_at = utcnow()
    answer.reject_reason = reason or None
    _audit(session, current, "reject", answer, reason=reason or None)
    await _commit(session)
    return await _detail(session, current, answer)


@router.post("/{answer_id}/archive", response_model=VerifiedAnswerDetailOut)
async def archive(
    answer_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> VerifiedAnswerDetailOut:
    """Stop serving an answer, or close a knowledge gap."""
    answer, _ = await _get_locked(session, current, answer_id)
    if answer.status == "archived":
        raise AppError(409, "archived", "This is already archived.")
    old = answer.status
    answer.status = "archived"
    _audit(session, current, "archive", answer, previous_status=old)
    await _commit(session)
    return await _detail(session, current, answer)
