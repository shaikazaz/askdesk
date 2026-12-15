"""Small helpers that insert valid rows for tests."""

import hashlib
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, User, Workspace


async def make_workspace(session: AsyncSession, **kw) -> Workspace:
    slug = kw.pop("slug", f"ws-{uuid.uuid4().hex[:8]}")
    ws = Workspace(slug=slug, name=kw.pop("name", slug.upper()), **kw)
    session.add(ws)
    await session.flush()
    return ws


async def make_user(session: AsyncSession, workspace: Workspace, **kw) -> User:
    user = User(
        workspace_id=workspace.id,
        email=kw.pop("email", f"u{uuid.uuid4().hex[:8]}@example.edu"),
        role=kw.pop("role", "member"),
        **kw,
    )
    session.add(user)
    await session.flush()
    return user


async def make_document(session: AsyncSession, workspace: Workspace, **kw) -> Document:
    content_id = uuid.uuid4().hex
    doc = Document(
        workspace_id=workspace.id,
        version_group_id=kw.pop("version_group_id", uuid.uuid4()),
        title=kw.pop("title", "Exam timetable"),
        original_filename=kw.pop("original_filename", "timetable.pdf"),
        storage_key=kw.pop("storage_key", content_id),
        mime_type=kw.pop("mime_type", "application/pdf"),
        size_bytes=kw.pop("size_bytes", 1234),
        sha256=kw.pop("sha256", hashlib.sha256(content_id.encode()).hexdigest()),
        **kw,
    )
    session.add(doc)
    await session.flush()
    return doc
