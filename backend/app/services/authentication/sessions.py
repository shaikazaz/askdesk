"""Login sessions (SPEC A3, A5, A8, A11-A13).

A session is an access JWT (15 min) plus a refresh token (7 days). Every refresh token
belongs to a family (one login). Refreshing replaces the token with a new one in the same
family. If an old, already-replaced token is used again, someone copied it: the whole
family is revoked, so both the thief and the user must log in again.

Each family is also one row in user_sessions (a signed-in device: browser, OS, first seen,
last active). The access token carries its id ("sid"), and every request checks that the
row is not revoked, so logging out a device works at once. A user may have at most
MAX_SESSIONS_PER_USER active sessions; a new login ends the oldest ones.
"""

import datetime as dt
import re
import secrets
import uuid
from dataclasses import dataclass, field

from fastapi import Request, Response
from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE
from app.core.security import create_access_token, hash_token, new_token, utcnow
from app.models import RefreshToken, User, UserSession
from app.services.authentication.useragent import describe

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
DEVICE_COOKIE = "device_id"
_DEVICE_ID = re.compile(r"^[A-Za-z0-9_-]{43}$")  # new_token(): 32 random bytes, base64url

# Why a session ended (user_sessions.revoked_reason).
LOGOUT = "logout"
DEVICE_LIMIT = "device_limit"
SAME_DEVICE = "same_device"
REUSE = "reuse"
PASSWORD_RESET = "password_reset"  # noqa: S105  # a reason, not a password
PASSWORD_CHANGE = "password_change"  # noqa: S105
LOGGED_OUT_HERE = "logged_out_by_user"  # "Log out" on the Devices page
OTHERS_LOGGED_OUT = "logout_others"
TWOFA_RESET = "2fa_reset"


def guest_expires_at(settings: Settings, user: User) -> dt.datetime:
    return user.created_at + dt.timedelta(minutes=settings.GUEST_SESSION_MINUTES)


def session_end(settings: Settings, user: User) -> dt.datetime:
    """Latest moment a refresh token for this user may live."""
    end = utcnow() + dt.timedelta(days=settings.REFRESH_TOKEN_DAYS)
    return min(end, guest_expires_at(settings, user)) if user.is_guest else end


@dataclass(frozen=True)
class EndedDevice:
    """A session that a new login ended because of the device limit (for the email)."""

    browser: str
    os: str
    created_at: dt.datetime


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    access_expires_at: dt.datetime
    refresh_token: str
    refresh_expires_at: dt.datetime
    csrf_token: str
    session_id: uuid.UUID | None = None
    new_device: bool = False  # first login of this user from this device id (SPEC A11)
    ended: tuple[EndedDevice, ...] = field(default=())  # logged out by the limit (SPEC A13)


def _access(
    settings: Settings, user: User, refresh_expires_at: dt.datetime, session_id: uuid.UUID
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
        session_id=session_id,
    )
    return token, expires


async def active_sessions(
    session: AsyncSession, user_id: uuid.UUID, *, oldest_first: bool = True
) -> list[UserSession]:
    order = UserSession.created_at.asc() if oldest_first else UserSession.created_at.desc()
    return list(
        (
            await session.execute(
                select(UserSession)
                .where(
                    UserSession.user_id == user_id,
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > utcnow(),
                )
                .order_by(order, UserSession.id)
            )
        ).scalars()
    )


async def start_session(
    session: AsyncSession,
    settings: Settings,
    user: User,
    *,
    device_id: str | None = None,
    user_agent: str | None = None,
) -> IssuedSession:
    """New login: a new refresh-token family and a new device session.

    The password (and 2FA code) was just entered, so the session starts re-authenticated
    (SPEC A14). For accounts (not guests): the same browser logging in again replaces its
    old session, and past the device limit the oldest sessions are logged out.
    """
    now = utcnow()
    device_hash = hash_token(device_id) if device_id else None
    new_device = False
    ended: list[EndedDevice] = []
    if not user.is_guest:
        # One login at a time per user: two parallel logins can't both see room for one more.
        # 9C2 AC2: lock and RE-READ the whole row. If a password reset (or "log out
        # everywhere") committed after the caller checked the password, the login is refused:
        # it was made with the old password and would otherwise survive the reset.
        checked = (user.password_hash, user.session_version)
        await session.execute(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (user.password_hash, user.session_version) != checked:
            raise LoginRaced
        if device_hash:
            seen = await session.scalar(
                select(
                    exists().where(
                        UserSession.user_id == user.id, UserSession.device_hash == device_hash
                    )
                )
            )
            new_device = not seen
        else:
            new_device = True
        active = await active_sessions(session, user.id)
        for old in [s for s in active if device_hash and s.device_hash == device_hash]:
            await revoke_family(session, old.id, SAME_DEVICE)
            active.remove(old)
        extra = len(active) - (settings.MAX_SESSIONS_PER_USER - 1)
        for old in active[: max(extra, 0)]:
            await revoke_family(session, old.id, DEVICE_LIMIT)
            ended.append(EndedDevice(old.browser, old.os, old.created_at))

    family_id = uuid.uuid4()
    expires = session_end(settings, user)
    browser, system = describe(user_agent)
    session.add(
        UserSession(
            id=family_id,
            workspace_id=user.workspace_id,
            user_id=user.id,
            device_hash=device_hash,
            browser=browser,
            os=system,
            created_at=now,  # the real clock: several logins in one transaction keep order
            last_active_at=now,
            expires_at=expires,
            reauth_at=now,
        )
    )
    refresh = new_token()
    session.add(
        RefreshToken(
            workspace_id=user.workspace_id,
            user_id=user.id,
            family_id=family_id,
            token_hash=hash_token(refresh),
            expires_at=expires,
        )
    )
    access, access_exp = _access(settings, user, expires, family_id)
    return IssuedSession(
        access,
        access_exp,
        refresh,
        expires,
        secrets.token_urlsafe(32),
        session_id=family_id,
        new_device=new_device,
        ended=tuple(ended),
    )


class LoginRaced(Exception):
    """The password or the session version changed while this login was being checked."""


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
        await revoke_family(session, old.family_id, REUSE)
        await session.commit()
        raise RefreshRejected
    user = await session.get(User, old.user_id)
    device = await session.get(UserSession, old.family_id, populate_existing=True)
    if (
        old.expires_at <= now
        or user is None
        or not user.is_active
        or user.workspace_id != old.workspace_id
        or (user.is_guest and guest_expires_at(settings, user) <= now)
        or device is None
        or device.revoked_at is not None
        or device.user_id != user.id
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
    device.last_active_at = now  # "last active" moves with each refresh (every ~15 minutes)
    device.expires_at = expires
    access, access_exp = _access(settings, user, expires, device.id)
    return user, IssuedSession(
        access,
        access_exp,
        refresh_new,
        expires,
        secrets.token_urlsafe(32),
        session_id=device.id,
    )


async def revoke_family(session: AsyncSession, family_id: uuid.UUID, reason: str = LOGOUT) -> None:
    """End one session: its refresh tokens and its device row."""
    now = utcnow()
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await session.execute(
        update(UserSession)
        .where(UserSession.id == family_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason)
        .execution_options(synchronize_session="fetch")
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


async def end_all_sessions(
    session: AsyncSession,
    user: User,
    reason: str = PASSWORD_RESET,
    *,
    keep: uuid.UUID | None = None,
) -> int:
    """Log out everywhere (or everywhere except the `keep` session). Returns how many
    sessions ended. Without `keep`, old access tokens also stop matching at once."""
    if keep is None:
        user.session_version += 1
    ended = 0
    for device in await active_sessions(session, user.id):
        if device.id != keep:
            await revoke_family(session, device.id, reason)
            ended += 1
    # Families without a device row (none are expected after migration 0010): revoke too.
    stray = update(RefreshToken).where(
        RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
    )
    if keep is not None:
        stray = stray.where(RefreshToken.family_id != keep)
    await session.execute(stray.values(revoked_at=utcnow()))
    return ended


def _refresh_path(settings: Settings) -> str:
    return f"{settings.API_PATH_PREFIX.rstrip('/')}/auth"


def device_id_from(request: Request) -> str | None:
    value = request.cookies.get(DEVICE_COOKIE)
    return value if value and _DEVICE_ID.fullmatch(value) else None


def ensure_device_id(request: Request, response: Response, settings: Settings) -> str:
    """The browser's long-lived random device id (SPEC A11); a new one if it has none.
    httpOnly, so page scripts never see it; it is never logged."""
    device_id = device_id_from(request) or new_token()
    response.set_cookie(
        DEVICE_COOKIE,
        device_id,
        max_age=settings.DEVICE_COOKIE_DAYS * 86400,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path="/",
    )
    return device_id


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
