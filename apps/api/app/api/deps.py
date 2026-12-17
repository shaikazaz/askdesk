"""Shared FastAPI dependencies: settings, Redis, the logged-in user and role checks."""

import datetime as dt
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import decode_access_token, utcnow
from app.db.session import get_session
from app.models import User, UserSession, Workspace
from app.services.sessions import ACCESS_COOKIE, guest_expires_at

LOGIN_REQUIRED = "Please log in."
NOT_ALLOWED = "You don't have permission to do this."


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
RedisDep = Annotated[Redis, Depends(get_redis)]


@dataclass(frozen=True)
class CurrentUser:
    user: User
    workspace: Workspace
    guest_expires_at: dt.datetime | None
    device: UserSession | None = None  # this browser's session (SPEC A12, A14)

    @property
    def role(self) -> str:
        return self.user.role

    @property
    def workspace_id(self):
        return self.workspace.id


async def get_current_user(
    request: Request, session: SessionDep, settings: SettingsDep
) -> CurrentUser:
    """The user behind a valid access cookie. The role is read from the database on every
    request, so a role change works at once; a password reset ends old tokens at once, and
    so does logging out a device (its session row is revoked)."""
    token = request.cookies.get(ACCESS_COOKIE)
    claims = decode_access_token(settings, token) if token else None
    if claims is None or claims.session_id is None:  # no "sid": a token from before 9A
        raise AppError(401, "unauthorized", LOGIN_REQUIRED)
    user = await session.get(User, claims.user_id, populate_existing=True)
    if (
        user is None
        or not user.is_active
        or user.workspace_id != claims.workspace_id
        or user.session_version != claims.session_version
    ):
        raise AppError(401, "unauthorized", LOGIN_REQUIRED)
    guest_end = guest_expires_at(settings, user) if user.is_guest else None
    if guest_end is not None and guest_end <= utcnow():
        raise AppError(401, "unauthorized", LOGIN_REQUIRED)
    device = await session.get(UserSession, claims.session_id, populate_existing=True)
    if device is None or device.revoked_at is not None or device.user_id != user.id:
        raise AppError(401, "unauthorized", LOGIN_REQUIRED)
    workspace = await session.get(Workspace, user.workspace_id, populate_existing=True)
    if workspace is None:
        raise AppError(401, "unauthorized", LOGIN_REQUIRED)
    return CurrentUser(user=user, workspace=workspace, guest_expires_at=guest_end, device=device)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_roles(
    *roles: str, allow_guests: bool = False
) -> Callable[..., Coroutine[Any, Any, CurrentUser]]:
    """Dependency: 401 if not logged in, 403 if the role is not allowed.
    Guests have the member role but may only ask questions (SPEC A8)."""

    async def _check(current: CurrentUserDep) -> CurrentUser:
        if current.user.is_guest and not allow_guests:
            raise AppError(403, "forbidden", NOT_ALLOWED)
        if current.role not in roles:
            raise AppError(403, "forbidden", NOT_ALLOWED)
        return current

    return _check


AdminDep = Annotated[CurrentUser, Depends(require_roles("admin"))]


async def require_account(current: CurrentUserDep) -> CurrentUser:
    """A real account (not a demo guest), any role. The account pages (devices, password,
    2FA setup) use this, so they work before a staff member has set up 2FA."""
    if current.user.is_guest:
        raise AppError(403, "forbidden", NOT_ALLOWED)
    return current


AccountDep = Annotated[CurrentUser, Depends(require_account)]
