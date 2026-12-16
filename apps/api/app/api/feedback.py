"""Feedback on answers (SPEC G1): thumbs up / down, with a reason for a thumbs-down.

- One feedback per user and answer; sending again changes it (PUT is idempotent).
- Only on your OWN answers: anybody else's answer, or another workspace's, is 404 like a
  missing id (SPEC A1, I1). Guests may rate the answers they got in their demo session.
- A thumbs-down offers "Ask a coordinator" (SPEC F1): the reply says whether that offer
  applies (accounts only, and only if this answer was not escalated already).
"""

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import CurrentUser, RedisDep, SessionDep, SettingsDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Conversation, Escalation, Feedback, Message

router = APIRouter(tags=["feedback"])
log = get_logger("app.api.feedback")

RaterDep = Annotated[
    CurrentUser, Depends(require_roles("member", "staff", "admin", allow_guests=True))
]
Rating = Literal["up", "down"]
Reason = Literal["wrong", "outdated", "not_my_question", "incomplete", "other"]
COMMENT_MAX_CHARS = 500
NOT_FOUND = "Answer not found."


class FeedbackIn(BaseModel):
    rating: Rating
    reason: Reason | None = Field(
        default=None, description="Required with a thumbs-down; not allowed with a thumbs-up."
    )
    comment: str | None = Field(
        default=None, max_length=COMMENT_MAX_CHARS, description="Optional words (thumbs-down)."
    )

    @model_validator(mode="after")
    def _reason_matches_rating(self) -> "FeedbackIn":
        self.comment = (self.comment or "").strip() or None
        if self.rating == "down" and self.reason is None:
            raise ValueError("A thumbs-down needs a reason.")
        if self.rating == "up" and (self.reason is not None or self.comment is not None):
            raise ValueError("A thumbs-up has no reason or comment.")
        return self


class FeedbackOut(BaseModel):
    message_id: uuid.UUID
    rating: Rating
    reason: Reason | None
    comment: str | None
    updated_at: dt.datetime
    offer_escalation: bool = Field(
        description='True after a thumbs-down that "Ask a coordinator" can follow (SPEC G1).'
    )


async def own_answer(session, current: CurrentUser, message_id: uuid.UUID) -> Message:
    """One of the caller's own answers in their workspace, else 404 (never 403: no hint
    that the id exists)."""
    message = (
        await session.execute(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Message.role == "assistant",
                Message.workspace_id == current.workspace_id,
                Conversation.user_id == current.user.id,
            )
        )
    ).scalar_one_or_none()
    if message is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return message


@router.put("/messages/{message_id}/feedback", response_model=FeedbackOut)
async def put_feedback(
    message_id: uuid.UUID,
    body: FeedbackIn,
    current: RaterDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> FeedbackOut:
    """Thumbs up or down on one of your answers. Sending again changes your vote."""
    message = await own_answer(session, current, message_id)
    await ratelimit.hit_daily(redis, "feedback", str(current.user.id), settings.FEEDBACK_PER_DAY)
    now = utcnow()
    values = {
        "workspace_id": current.workspace_id,
        "message_id": message.id,
        "user_id": current.user.id,
        "rating": body.rating,
        "reason": body.reason,
        "comment": body.comment,
        "created_at": now,
        "updated_at": now,
    }
    statement = (
        insert(Feedback)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["message_id", "user_id"],
            set_={k: values[k] for k in ("rating", "reason", "comment", "updated_at")},
        )
        .returning(Feedback.updated_at)
    )
    updated_at = (await session.execute(statement)).scalar_one()
    await session.commit()
    offer = False
    if body.rating == "down" and not current.user.is_guest:
        escalated = await session.scalar(
            select(Escalation.id).where(
                Escalation.message_id == message.id,
                Escalation.workspace_id == current.workspace_id,
            )
        )
        offer = escalated is None
    # No comment text in the log: it may hold personal data (SPEC I4).
    log.info("feedback_saved", rating=body.rating, reason=body.reason)
    return FeedbackOut(
        message_id=message.id,
        rating=body.rating,
        reason=body.reason,
        comment=body.comment,
        updated_at=updated_at,
        offer_escalation=offer,
    )
