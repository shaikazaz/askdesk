"""Account helpers: workspace lookup and single-use email tokens (SPEC A2, A5)."""

import datetime as dt

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import hash_token, new_token, utcnow
from app.models import EmailToken, User, Workspace

VERIFY_EMAIL = "verify_email"
RESET_PASSWORD = "reset_password"  # noqa: S105  # a token purpose, not a password
BAD_LINK = "This link is invalid or has expired."


async def workspace_by_slug(session: AsyncSession, slug: str) -> Workspace:
    ws = (
        await session.execute(select(Workspace).where(Workspace.slug == slug))
    ).scalar_one_or_none()
    if ws is None:
        raise AppError(404, "not_found", "Workspace not found.")
    return ws


async def user_by_email(
    session: AsyncSession, workspace: Workspace, email: str, *, for_update: bool = False
) -> User | None:
    query = select(User).where(User.workspace_id == workspace.id, User.email == email)
    if for_update:
        query = query.with_for_update()
    return (await session.execute(query)).scalar_one_or_none()


async def issue_email_token(
    session: AsyncSession, user: User, purpose: str, lifetime: dt.timedelta
) -> str:
    """A new single-use token. Older unused tokens for the same purpose stop working, so
    only the newest link in the inbox is valid."""
    now = utcnow()
    await session.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    token = new_token()
    session.add(
        EmailToken(
            workspace_id=user.workspace_id,
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_token(token),
            expires_at=now + lifetime,
        )
    )
    return token


async def void_email_tokens(session: AsyncSession, user: User, purpose: str) -> None:
    """Mark every unused token of this purpose used (old links stop working)."""
    await session.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=utcnow())
    )


async def consume_email_token(session: AsyncSession, token: str, purpose: str) -> User:
    """Mark a valid token used and return its user; 400 if unknown, used or expired."""
    now = utcnow()
    row = (
        await session.execute(
            select(EmailToken)
            .where(EmailToken.token_hash == hash_token(token), EmailToken.purpose == purpose)
            .with_for_update()  # two clicks at once: only one can use it
        )
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise AppError(400, "invalid_token", BAD_LINK)
    user = await session.get(User, row.user_id, populate_existing=True)
    if user is None or user.workspace_id != row.workspace_id or user.is_guest:
        raise AppError(400, "invalid_token", BAD_LINK)
    row.used_at = now
    return user
