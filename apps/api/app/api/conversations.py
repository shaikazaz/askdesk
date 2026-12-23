"""Past chats (D84): your own conversations only, for every role.

An old answer is shown again only while its sources may still be read: when a document it
used was withdrawn, made staff-only or replaced, the text is held back and the page offers
to ask again (rule 3: nobody but staff sees drafts, staff documents or replaced versions).
"""

import datetime as dt
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep, require_roles
from app.core.errors import AppError
from app.models import Conversation, Message
from app.services import history
from app.services.permissions import Viewer

router = APIRouter(prefix="/conversations", tags=["ask"])

ReaderDep = Annotated[
    CurrentUser, Depends(require_roles("member", "staff", "admin", allow_guests=True))
]
NOT_FOUND = "Conversation not found."


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    updated_at: dt.datetime
    questions: int


class PastMessage(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    created_at: dt.datetime
    answer_type: str | None = None
    standalone_question: str | None = None
    citations: list[dict[str, Any]] = []
    withheld: bool = False  # a source may not be read any more: ask again


class ConversationDetail(BaseModel):
    id: uuid.UUID
    title: str
    messages: list[PastMessage]


def _mine(current: CurrentUser):
    return (
        Conversation.user_id == current.user.id,
        Conversation.workspace_id == current.workspace_id,
    )


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    current: ReaderDep,
    session: SessionDep,
    q: Annotated[str, Query(max_length=100, description="Words of the first question")] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ConversationOut]:
    """Your chats, the latest first."""
    asked = (
        select(func.count())
        .where(
            Message.conversation_id == Conversation.id,
            Message.role == "user",
            Message.workspace_id == current.workspace_id,
        )
        .correlate(Conversation)
        .scalar_subquery()
    )
    query = select(Conversation, asked).where(*_mine(current), asked > 0)
    for word in q.split()[:8]:
        safe = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(Conversation.title.ilike(f"%{safe}%", escape="\\"))
    rows = await session.execute(
        query.order_by(Conversation.updated_at.desc(), Conversation.id).limit(limit).offset(offset)
    )
    return [
        ConversationOut(
            id=c.id, title=c.title or "Untitled chat", updated_at=c.updated_at, questions=n
        )
        for c, n in rows.all()
    ]


async def _get(session, current: CurrentUser, conversation_id: uuid.UUID) -> Conversation:
    found = await session.scalar(
        select(Conversation).where(Conversation.id == conversation_id, *_mine(current))
    )
    if found is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return found


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID, current: ReaderDep, session: SessionDep
) -> ConversationDetail:
    conversation = await _get(session, current, conversation_id)
    messages = await history.readable_messages(session, Viewer.of(current), conversation.id)
    return ConversationDetail(
        id=conversation.id,
        title=conversation.title or "Untitled chat",
        messages=[PastMessage(**m) for m in messages],
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID, current: ReaderDep, session: SessionDep
) -> Response:
    """Delete one of your chats: its questions, answers and feedback. A question you sent to
    a coordinator stays (you see it under "My questions to coordinators")."""
    await session.delete(await _get(session, current, conversation_id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
