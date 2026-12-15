"""Login sessions (SPEC A3, A5, A8).

A session is an access JWT (15 min) plus a refresh token (7 days). Every refresh token
belongs to a family (one login). Refreshing replaces the token with a new one in the same
family. If an old, already-replaced token is used again, someone copied it: the whole
family is revoked, so both the thief and the user must log in again.
"""

import datetime as dt
import secrets
import uuid
from dataclasses import dataclass

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE
from app.core.security import create_access_token, hash_token, new_token, utcnow
from app.models import RefreshToken, User

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"


def guest_expires_at(settings: Settings, user: User) -> dt.datetime:
    return user.created_at + dt.timedelta(minutes=settings.GUEST_SESSION_MINUTES)


def session_end(settings: Settings, user: User) -> dt.datetime:
    """Latest moment a refresh token for this user may live."""
    end = utcnow() + dt.timedelta(days=settings.REFRESH_TOKEN_DAYS)
    return min(end, guest_expires_at(settings, user)) if user.is_guest else end


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    access_expires_at: dt.datetime
    refresh_token: str
    refresh_expires_at: dt.datetime
    csrf_token: str


def _access(
    settings: Settings, user: User, refresh_expires_at: dt.datetime
) -> tuple[str, dt.datetime]:
    expires = min(
        utcnow() + dt.timedelta(minutes=settings.ACCESS_TOKEN_MINUTES), refresh_expires_at
    )
    token = create_access_token(
        settings,
        user_id=user.id,
        workspace_id=user.workspace_id,
        session_version=user.session_version,
        expires_at=expires,
    )
    return token, expires


async def start_session(session: AsyncSession, settings: Settings, user: User) -> IssuedSession:
    """New login: a new refresh-token family."""
    refresh = new_token()
    expires = session_end(settings, user)
    session.add(
        RefreshToken(
            workspace_id=user.workspace_id,
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_token(refresh),
            expires_at=expires,
        )
    )
    access, access_exp = _access(settings, user, expires)
    return IssuedSession(access, access_exp, refresh, expires, secrets.token_urlsafe(32))


class RefreshRejected(Exception):
    """The refresh token is unknown, expired, revoked or reused."""


async def rotate_session(
    session: AsyncSession, settings: Settings, refresh: str
) -> tuple[User, IssuedSession]:
    """Swap a refresh token for a new one. Reuse of an old token revokes its family."""
    now = utcnow()
    old = (
        await session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(refresh))
            .with_for_update()  # two refreshes with the same token: the second sees it used
        )
    ).scalar_one_or_none()
    if old is None:
        raise RefreshRejected
    if old.revoked_at is not None:
        # Reuse: this token was already swapped (or its family was revoked).
        await revoke_family(session, old.family_id)
        await session.commit()
        raise RefreshRejected
    user = await session.get(User, old.user_id)
    if (
        old.expires_at <= now
        or user is None
        or not user.is_active
        or user.workspace_id != old.workspace_id
        or (user.is_guest and guest_expires_at(settings, user) <= now)
    ):
        raise RefreshRejected

    refresh_new = new_token()
    expires = session_end(settings, user)  # a fresh 7 days; guests keep their fixed end
    new_row = RefreshToken(
        workspace_id=old.workspace_id,
        user_id=old.user_id,
        family_id=old.family_id,
        token_hash=hash_token(refresh_new),
        expires_at=expires,
    )
    session.add(new_row)
    await session.flush()
    old.revoked_at = now
    old.replaced_by_id = new_row.id
    access, access_exp = _access(settings, user, expires)
    return user, IssuedSession(access, access_exp, refresh_new, expires, secrets.token_urlsafe(32))


async def revoke_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def revoke_by_token(session: AsyncSession, refresh: str) -> None:
    """Logout: revoke the family of this refresh token (if it exists)."""
    row = (
        await session.execute(
            select(RefreshToken.family_id).where(RefreshToken.token_hash == hash_token(refresh))
        )
    ).scalar_one_or_none()
    if row is not None:
        await revoke_family(session, row)


async def end_all_sessions(session: AsyncSession, user: User) -> None:
    """Log out everywhere: old access tokens stop matching, every refresh token is revoked."""
    user.session_version += 1
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def _refresh_path(settings: Settings) -> str:
    return f"{settings.API_PATH_PREFIX.rstrip('/')}/auth"


def set_session_cookies(response: Response, settings: Settings, issued: IssuedSession) -> None:
    now = utcnow()
    common = {"secure": settings.COOKIE_SECURE, "samesite": "lax"}
    response.set_cookie(
        ACCESS_COOKIE,
        issued.access_token,
        max_age=round((issued.access_expires_at - now).total_seconds()),
        httponly=True,
        path="/",
        **common,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=round((issued.refresh_expires_at - now).total_seconds()),
        httponly=True,
        path=_refresh_path(settings),
        **common,
    )
    # Readable by JavaScript on purpose: the web app copies it into X-CSRF-Token (SPEC A4).
    response.set_cookie(
        CSRF_COOKIE,
        issued.csrf_token,
        max_age=round((issued.refresh_expires_at - now).total_seconds()),
        httponly=False,
        path="/",
        **common,
    )


def clear_session_cookies(response: Response, settings: Settings) -> None:
    common = {"secure": settings.COOKIE_SECURE, "samesite": "lax"}
    response.delete_cookie(ACCESS_COOKIE, path="/", httponly=True, **common)
    response.delete_cookie(REFRESH_COOKIE, path=_refresh_path(settings), httponly=True, **common)
    response.delete_cookie(CSRF_COOKIE, path="/", **common)
