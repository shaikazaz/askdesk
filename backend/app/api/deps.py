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
from app.database.session import get_session
from app.models import User, UserSession, Workspace
from app.services.authentication import twofactor
from app.services.authentication.sessions import ACCESS_COOKIE, guest_expires_at

LOGIN_REQUIRED = "Please log in."
NOT_ALLOWED = "You don't have permission to do this."
SETUP_2FA = "Set up two-factor authentication first (Account → Two-factor authentication)."
REAUTH = "Please confirm it's you: enter your password again."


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
    Guests have the member role but may only ask questions (SPEC A8).
    Staff and admins without 2FA get 403 "two_factor_setup_required" everywhere until they
    set it up (SPEC A10); the account pages use AccountDep, which has no such gate."""

    async def _check(current: CurrentUserDep) -> CurrentUser:
        if current.user.is_guest and not allow_guests:
            raise AppError(403, "forbidden", NOT_ALLOWED)
        if current.role not in roles:
            raise AppError(403, "forbidden", NOT_ALLOWED)
        if twofactor.setup_required(current.user):
            raise AppError(403, "two_factor_setup_required", SETUP_2FA)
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


def recently_authenticated(current: CurrentUser, settings: Settings) -> bool:
    """The password (and 2FA code) was entered on this device in the last REAUTH_MINUTES:
    at login, or in the re-auth dialog (SPEC A14)."""
    at = current.device.reauth_at if current.device else None
    return at is not None and utcnow() - at <= dt.timedelta(minutes=settings.REAUTH_MINUTES)


async def require_reauth(current: CurrentUserDep, settings: SettingsDep) -> CurrentUser:
    """Dependency for dangerous actions: 403 "reauth_required" unless this device entered
    the password recently. The web app then shows the re-auth dialog and retries."""
    if not recently_authenticated(current, settings):
        raise AppError(403, "reauth_required", REAUTH)
    return current


ReauthDep = Annotated[CurrentUser, Depends(require_reauth)]
