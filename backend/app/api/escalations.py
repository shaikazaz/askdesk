"""Escalations: a student asks a coordinator (SPEC F1).

- A student escalates a not-found answer (or any answer) with "Ask a coordinator", or types
  a question directly. The original question and the sources search tried are attached.
- Staff see the queue (open -> in_progress -> answered), oldest first, and answer it. The
  student gets an email (the Celery mail task) and sees the reply in "My escalations".
- Response time = answered_at - created_at.

Students only ever see their own escalations: anybody else's is 404, like a missing id
(SPEC A1, I1). Guests can't escalate (no real email, SPEC A8).
"""

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.deps import CurrentUser, RedisDep, SessionDep, SettingsDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Conversation, Escalation, Message, User
from app.services.mail import escalation_answered_message, get_mailer

router = APIRouter(tags=["escalations"])
log = get_logger("app.api.escalations")

AskerDep = Annotated[CurrentUser, Depends(require_roles("member", "staff", "admin"))]
StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
EscalationStatus = Literal["open", "in_progress", "answered"]

NOT_FOUND = "Escalation not found."
MESSAGE_NOT_FOUND = "Answer not found."
NOTE_MAX_CHARS = 1000
ANSWER_MAX_CHARS = 5000


class TriedSource(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_date: str | None
    page: int | None
    section: str | None


class EscalationIn(BaseModel):
    message_id: uuid.UUID | None = Field(
        default=None, description="The answer being escalated (its question is attached)."
    )
    question: str | None = Field(
        default=None, max_length=10_000, description="Without message_id: the question to ask."
    )
    note: str | None = Field(default=None, max_length=10_000)


class AnswerIn(BaseModel):
    answer: str = Field(max_length=20_000)


class EscalationOut(BaseModel):
    """What the student sees: no staff names or emails."""

    id: uuid.UUID
    question: str
    note: str | None
    status: EscalationStatus
    answer: str | None
    created_at: dt.datetime
    answered_at: dt.datetime | None


class StaffEscalationOut(EscalationOut):
    asked_by_email: str | None = Field(
        description="Only for the staff member who took it (DECISIONS: 9C P9); else null."
    )
    message_id: uuid.UUID | None
    sources_tried: list[TriedSource]
    taken_by_email: str | None
    taken_at: dt.datetime | None
    answered_by_email: str | None
    response_seconds: int | None = Field(description="answered_at - created_at (SPEC F1).")
    email_sent_at: dt.datetime | None


def _student_out(e: Escalation) -> EscalationOut:
    return EscalationOut(
        id=e.id,
        question=e.question,
        note=e.note,
        status=e.status,  # type: ignore[arg-type]
        answer=e.answer,
        created_at=e.created_at,
        answered_at=e.answered_at,
    )


def _staff_out(
    e: Escalation, asker: str, taker: str | None, answerer: str | None, *, viewer: uuid.UUID
) -> StaffEscalationOut:
    seconds = (
        int((e.answered_at - e.created_at).total_seconds()) if e.answered_at is not None else None
    )
    return StaffEscalationOut(
        **_student_out(e).model_dump(),
        # 9C P9 (pending owner approval): only the staff member who took the escalation sees
        # who asked (to reply); the queue and everyone else see the question only.
        asked_by_email=asker if e.taken_by == viewer else None,
        message_id=e.message_id,
        sources_tried=[TriedSource(**s) for s in e.sources_tried],
        taken_by_email=taker,
        taken_at=e.taken_at,
        answered_by_email=answerer,
        response_seconds=seconds,
        email_sent_at=e.email_sent_at,
    )


def _text(raw: str | None, max_chars: int, what: str, *, required: bool) -> str | None:
    value = (raw or "").strip()
    if not value:
        if required:
            raise AppError(422, "validation_error", f"Please type the {what}.")
        return None
    if len(value) > max_chars:
        raise AppError(
            422, "validation_error", f"The {what} can be at most {max_chars} characters."
        )
    return value


async def _from_message(
    session: AsyncSession, current: CurrentUser, message_id: uuid.UUID
) -> tuple[str, list]:
    """The question behind one of the caller's own answers, and what search tried."""
    answer = (
        await session.execute(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Message.role == "assistant",
                Message.workspace_id == current.workspace_id,
                Conversation.user_id == current.user.id,  # only your own answers (SPEC I1)
            )
        )
    ).scalar_one_or_none()
    if answer is None:
        raise AppError(404, "not_found", MESSAGE_NOT_FOUND)
    asked = (
        await session.execute(
            select(Message)
            .where(
                Message.conversation_id == answer.conversation_id,
                Message.role == "user",
                Message.created_at <= answer.created_at,
            )
            .order_by(Message.created_at.desc(), Message.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if asked is None:  # an answer always follows its question; never seen
        raise AppError(404, "not_found", MESSAGE_NOT_FOUND)
    # A follow-up ("and the lab?") is useless alone: staff get the rewritten question.
    return asked.standalone_question or asked.content, list(answer.sources_tried)


@router.post("/escalations", status_code=status.HTTP_201_CREATED, response_model=EscalationOut)
async def create_escalation(
    body: EscalationIn,
    current: AskerDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> EscalationOut:
    """Ask a coordinator. With message_id, the answer's question and sources are attached."""
    note = _text(body.note, NOTE_MAX_CHARS, "note", required=False)
    if body.message_id is not None:
        question, tried = await _from_message(session, current, body.message_id)
    else:
        question = _text(body.question, settings.QUESTION_MAX_CHARS, "question", required=True)
        tried = []
    assert question is not None  # noqa: S101  # required above
    if body.message_id is not None and await session.scalar(
        select(Escalation.id).where(Escalation.message_id == body.message_id)
    ):
        # 9C2 TR10: refused before counting, so a duplicate doesn't use the daily quota
        raise AppError(409, "already_escalated", "This answer was already sent to a coordinator.")
    await ratelimit.hit_daily(redis, "escalate", str(current.user.id), settings.ESCALATIONS_PER_DAY)
    escalation = Escalation(
        workspace_id=current.workspace_id,
        user_id=current.user.id,
        message_id=body.message_id,
        question=question,
        note=note,
        sources_tried=tried,
        created_at=utcnow(),
    )
    session.add(escalation)
    try:
        await session.commit()
    except IntegrityError as exc:  # uq_escalations_message_id (two clicks at once)
        await session.rollback()
        await ratelimit.undo_daily(redis, "escalate", str(current.user.id))  # 9C2 TR10
        raise AppError(
            409, "already_escalated", "This answer was already sent to a coordinator."
        ) from exc
    log.info("escalation_created", escalation_id=str(escalation.id), from_answer=bool(tried))
    return _student_out(escalation)


@router.get("/me/escalations", response_model=list[EscalationOut])
async def my_escalations(
    current: AskerDep,
    session: SessionDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[EscalationOut]:
    """The caller's own escalations and replies, newest first."""
    rows = await session.execute(
        select(Escalation)
        .where(
            Escalation.workspace_id == current.workspace_id,
            Escalation.user_id == current.user.id,
        )
        .order_by(Escalation.created_at.desc(), Escalation.id)
        .limit(limit)
        .offset(offset)
    )
    return [_student_out(e) for e in rows.scalars()]


def _staff_query():
    asker, taker, answerer = aliased(User), aliased(User), aliased(User)
    return (
        select(Escalation, asker.email, taker.email, answerer.email)
        .join(asker, asker.id == Escalation.user_id)
        .outerjoin(taker, taker.id == Escalation.taken_by)
        .outerjoin(answerer, answerer.id == Escalation.answered_by)
    )


@router.get("/escalations", response_model=list[StaffEscalationOut])
async def escalation_queue(
    current: StaffDep,
    session: SessionDep,
    status_filter: Annotated[EscalationStatus | None, Query(alias="status")] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[StaffEscalationOut]:
    """The staff queue, oldest first; filter by status."""
    query = _staff_query().where(Escalation.workspace_id == current.workspace_id)
    if status_filter is not None:
        query = query.where(Escalation.status == status_filter)
    rows = await session.execute(
        query.order_by(Escalation.created_at, Escalation.id).limit(limit).offset(offset)
    )
    return [_staff_out(*row, viewer=current.user.id) for row in rows.all()]


async def _get(
    session: AsyncSession, current: CurrentUser, escalation_id: uuid.UUID, *, lock: bool = False
) -> Escalation:
    query = select(Escalation).where(
        Escalation.id == escalation_id, Escalation.workspace_id == current.workspace_id
    )
    if current.role not in ("staff", "admin"):
        query = query.where(Escalation.user_id == current.user.id)  # students: own only
    if lock:
        query = query.with_for_update()
    found = (
        await session.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if found is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return found


async def _staff_view(
    session: AsyncSession, escalation: Escalation, current: CurrentUser
) -> StaffEscalationOut:
    row = (await session.execute(_staff_query().where(Escalation.id == escalation.id))).one()
    return _staff_out(*row, viewer=current.user.id)


@router.get("/escalations/{escalation_id}", response_model=EscalationOut | StaffEscalationOut)
async def get_escalation(
    escalation_id: uuid.UUID, current: AskerDep, session: SessionDep
) -> EscalationOut | StaffEscalationOut:
    """Staff: any escalation of the workspace. Students: only their own (else 404)."""
    escalation = await _get(session, current, escalation_id)
    if current.role in ("staff", "admin"):
        return await _staff_view(session, escalation, current)
    return _student_out(escalation)


def _already_answered() -> AppError:
    return AppError(409, "already_answered", "This escalation was already answered.")


@router.post("/escalations/{escalation_id}/take", response_model=StaffEscalationOut)
async def take_escalation(
    escalation_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> StaffEscalationOut:
    """Mark it "in progress" by you, so other staff know someone is on it."""
    escalation = await _get(session, current, escalation_id, lock=True)
    if escalation.status == "answered":
        raise _already_answered()
    if escalation.taken_by is not None and escalation.taken_by != current.user.id:
        # 9C2 TR5: "Take" silently took it away from a colleague
        raise AppError(409, "already_taken", "Another staff member is already answering this.")
    escalation.status = "in_progress"
    escalation.taken_by = current.user.id
    escalation.taken_at = utcnow()
    await session.commit()
    return await _staff_view(session, escalation, current)


@router.post("/escalations/{escalation_id}/answer", response_model=StaffEscalationOut)
async def answer_escalation(
    escalation_id: uuid.UUID,
    body: AnswerIn,
    request: Request,
    current: StaffDep,
    session: SessionDep,
    settings: SettingsDep,
) -> StaffEscalationOut:
    """Answer the student. They get an email and see the reply in "My escalations"."""
    text = _text(body.answer, ANSWER_MAX_CHARS, "answer", required=True)
    escalation = await _get(session, current, escalation_id, lock=True)
    if escalation.status == "answered":
        raise _already_answered()
    escalation.status = "answered"
    escalation.answer = text
    escalation.answered_by = current.user.id
    escalation.answered_at = utcnow()
    if escalation.taken_by is None:
        escalation.taken_by, escalation.taken_at = current.user.id, escalation.answered_at
    student = await session.get(User, escalation.user_id)
    await session.commit()  # the answer is saved even if the email can't be queued

    if student is not None and not student.is_guest:
        message = escalation_answered_message(settings, student.email, escalation.question, text)
        try:
            sent = await get_mailer(request).send(message, escalation_id=str(escalation.id))
        except Exception:  # Redis/Celery down: the hourly job tries again (9C C9)
            log.exception("escalation_email_not_queued", escalation_id=str(escalation.id))
        else:
            if sent:  # 9C TR9: a queued email is recorded by the task once really sent
                escalation.email_sent_at = utcnow()
                await session.commit()
    seconds = int((escalation.answered_at - escalation.created_at).total_seconds())
    log.info("escalation_answered", escalation_id=str(escalation.id), response_seconds=seconds)
    return await _staff_view(session, escalation, current)
