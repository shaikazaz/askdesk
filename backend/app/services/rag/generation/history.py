"""Old answers, checked against what the reader may see today (D84)."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, Message, VerifiedAnswer
from app.services.authentication.permissions import Viewer, document_filter, visible_chunks

MAX_MESSAGES = 200


def _ids(messages: list[Message], key: str) -> set[uuid.UUID]:
    out = set()
    for message in messages:
        for citation in message.citations or []:
            if isinstance(citation, dict) and citation.get(key):
                out.add(uuid.UUID(str(citation[key])))
    return out


def _without_replaced_failures(messages: list[Message]) -> list[Message]:
    """After "Try again" a question has a failed answer and a newer one: show the newer one."""
    return [
        m
        for m, following in zip(messages, [*messages[1:], None], strict=True)
        if not (m.answer_type == "error" and following and following.role == "assistant")
    ]


async def readable_messages(
    session: AsyncSession, viewer: Viewer, conversation_id: uuid.UUID
) -> list[dict]:
    """The latest messages of a conversation the caller already checked is their own."""
    rows = await session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.workspace_id == viewer.workspace_id,
        )
        .order_by(Message.created_at.desc(), Message.role)
        .limit(MAX_MESSAGES)
    )
    messages = _without_replaced_failures(list(reversed(rows.all())))
    # A staff member's draft preview shows drafts, so an old preview may show them again.
    preview = viewer.is_staff and any(m.origin == "preview" for m in messages)
    readable = set(
        await session.scalars(
            select(Document.id).where(
                Document.id.in_(_ids(messages, "document_id")),
                document_filter(viewer, preview_drafts=preview),
            )
        )
    )
    pieces = set(
        await session.scalars(
            visible_chunks(viewer, preview_drafts=preview)
            .where(Chunk.id.in_(_ids(messages, "chunk_id")))
            .with_only_columns(Chunk.id)
        )
    )
    verified = set(
        await session.scalars(
            select(VerifiedAnswer.id).where(
                VerifiedAnswer.id.in_(
                    {m.verified_answer_id for m in messages if m.verified_answer_id}
                ),
                VerifiedAnswer.workspace_id == viewer.workspace_id,
                VerifiedAnswer.status == "approved",
            )
        )
    )
    out = []
    for m in messages:
        citations = [dict(c) for c in m.citations or [] if isinstance(c, dict)]
        hidden = any(
            c.get("document_id") and uuid.UUID(str(c["document_id"])) not in readable
            for c in citations
        ) or (m.answer_type == "verified" and m.verified_answer_id not in verified)
        for c in citations:  # processed again since: the piece has a new id, the page is there
            if c.get("chunk_id") and uuid.UUID(str(c["chunk_id"])) not in pieces:
                c["moved"] = True
        out.append(
            {
                "id": m.id,
                "role": m.role,
                "content": "" if hidden else m.content,
                "created_at": m.created_at,
                "answer_type": m.answer_type,
                "standalone_question": m.standalone_question,
                "citations": [] if hidden else citations,
                "withheld": hidden,
            }
        )
    return out
