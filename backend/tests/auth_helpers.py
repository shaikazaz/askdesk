"""Helpers for tests that need logged-in users."""

import datetime as dt
import uuid

import httpx
import pyotp
from fastapi import Response
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE, CSRF_HEADER
from app.core.security import hash_password, utcnow
from app.models import User, Workspace
from app.services.authentication import twofactor
from app.services.authentication.sessions import set_session_cookies, start_session

PASSWORD = "correct-horse-battery"
# Hashed once: Argon2 is slow on purpose, and most tests only need any valid hash.
PASSWORD_HASH = hash_password(PASSWORD)
# The TOTP secret of every test user with 2FA on (test data only).
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
_TEST_SETTINGS = Settings(_env_file=None)  # type: ignore[call-arg]  # the dev TOTP key


def totp_code(secret: str = TOTP_SECRET, *, steps_ahead: int = 0) -> str:
    """The code an authenticator app would show now (or `steps_ahead` 30-second steps on)."""
    return pyotp.TOTP(secret).generate_otp(twofactor.current_step() + steps_ahead)


async def make_active_user(
    session: AsyncSession,
    workspace: Workspace,
    *,
    role: str = "member",
    email: str | None = None,
    password_hash: str = PASSWORD_HASH,
    two_factor: bool | None = None,
    **kw,
) -> User:
    """An active, verified user. Staff and admins have 2FA on by default (SPEC A10: they
    can't use staff features without it); pass two_factor=False to test the setup gate."""
    domain = workspace.email_domain or "example.edu"
    kw.setdefault("is_active", True)
    kw.setdefault("email_verified_at", utcnow())
    if two_factor is None:
        two_factor = role in twofactor.REQUIRED_ROLES
    if two_factor:
        kw.setdefault("totp_secret_enc", twofactor.encrypt_secret(_TEST_SETTINGS, TOTP_SECRET))
        kw.setdefault("totp_enabled_at", utcnow())
    user = User(
        workspace_id=workspace.id,
        email=email or f"u{uuid.uuid4().hex[:8]}@{domain}",
        password_hash=password_hash,
        role=role,
        **kw,
    )
    session.add(user)
    await session.flush()
    return user


async def make_guest(session: AsyncSession, demo: Workspace, *, age_minutes: int = 0) -> User:
    guest = User(
        workspace_id=demo.id,
        email=f"guest-{uuid.uuid4().hex}@guest.invalid",
        role="member",
        is_active=True,
        is_guest=True,
        created_at=utcnow() - dt.timedelta(minutes=age_minutes),
    )
    session.add(guest)
    await session.flush()
    return guest


async def log_in(
    client: AsyncClient, session: AsyncSession, settings: Settings, user: User
) -> AsyncClient:
    """Give the client a real session for `user` without the (slow) password check.

    The cookies go through the client's cookie jar exactly as if the server had sent them.
    """
    issued = await start_session(session, settings, user)
    await session.flush()
    response = Response()
    set_session_cookies(response, settings, issued)
    fake = httpx.Response(
        200,
        headers=[(k, v) for k, v in response.raw_headers if k == b"set-cookie"],
        request=httpx.Request("POST", "https://test/auth/login"),
    )
    client.cookies.extract_cookies(fake)
    return client


def csrf(client: AsyncClient) -> dict[str, str]:
    """The X-CSRF-Token header the web app would send (copied from the cookie)."""
    return {CSRF_HEADER: client.cookies.get(CSRF_COOKIE) or ""}


def set_cookie_headers(response) -> dict[str, str]:
    """Set-Cookie headers by cookie name."""
    found = {}
    for header in response.headers.get_list("set-cookie"):
        found[header.split("=", 1)[0]] = header
    return found
