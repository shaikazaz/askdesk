"""Helpers for tests that need logged-in users."""

import datetime as dt
import uuid

import httpx
from fastapi import Response
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.csrf import CSRF_COOKIE, CSRF_HEADER
from app.core.security import hash_password, utcnow
from app.models import User, Workspace
from app.services.sessions import set_session_cookies, start_session

PASSWORD = "correct-horse-battery"
# Hashed once: Argon2 is slow on purpose, and most tests only need any valid hash.
PASSWORD_HASH = hash_password(PASSWORD)


async def make_active_user(
    session: AsyncSession,
    workspace: Workspace,
    *,
    role: str = "member",
    email: str | None = None,
    password_hash: str = PASSWORD_HASH,
    **kw,
) -> User:
    domain = workspace.email_domain or "example.edu"
    kw.setdefault("is_active", True)
    kw.setdefault("email_verified_at", utcnow())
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
