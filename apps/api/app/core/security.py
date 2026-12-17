"""Passwords (Argon2id), random tokens (stored only as SHA-256 hashes) and access JWTs."""

import datetime as dt
import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

PASSWORD_MIN = 10
PASSWORD_MAX = 128  # long inputs make hashing slow: a cheap denial-of-service otherwise
_EMAIL = re.compile(r"^[a-z0-9._%+-]+@([a-z0-9-]+\.)+[a-z]{2,}$")
_COMMON_PASSWORDS_FILE = Path(__file__).resolve().parents[1] / "data" / "common_passwords.txt"
_EDGE_JUNK = re.compile(r"^[\d\W_]+|[\d\W_]+$")  # digits and symbols at the start or end

_hasher = PasswordHasher()  # Argon2id with the library's recommended (RFC 9106) parameters
# Compared against when the email is unknown, so a wrong email costs the same time as a
# wrong password (no user enumeration through timing).
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

JWT_ALGORITHM = "HS256"
JWT_AUDIENCE = "askdesk"


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_valid_email(email: str) -> bool:
    return len(email) <= 320 and bool(_EMAIL.fullmatch(email))


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1]


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    """The 10,000 most common passwords (SecLists, MIT licence; see the LICENSE file next to
    the list). Read once from the bundled file: no online service (SPEC A15)."""
    with _COMMON_PASSWORDS_FILE.open(encoding="utf-8") as f:
        return frozenset(line.strip().lower() for line in f if line.strip())


def _is_common(password: str) -> bool:
    """On the list, or a listed password with digits or symbols added before or after
    ("password123", "!!sunshine2025"): only 51 listed passwords have 10+ characters, so the
    list alone would stop almost nothing at our minimum length."""
    low = password.lower()
    words = common_passwords()
    core = _EDGE_JUNK.sub("", low)
    return low in words or (bool(core) and core in words)


def _email_names(email: str) -> list[str]:
    """The email name and its letter runs of 4+ ("azaz_shaik2024" -> azaz_shaik2024, azaz,
    shaik). Shorter pieces would refuse too many unrelated passwords."""
    local = email.split("@", 1)[0].lower()
    names = [local] if len(local) >= 3 else []
    names += [part for part in re.split(r"[^a-z]+", local) if len(part) >= 4 and part != local]
    return names


def password_problem(
    password: str, *, email: str | None = None, workspace_slug: str | None = None
) -> str | None:
    """A message for the user if the password is not allowed, else None (SPEC A15).
    Only checked when a password is set (signup, reset, change); old passwords still work."""
    if len(password) < PASSWORD_MIN:
        return f"Password must have at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"Password must have at most {PASSWORD_MAX} characters."
    low = password.lower()
    if "askdesk" in low:
        return 'Password must not contain the word "askdesk".'
    if email and any(name in low for name in _email_names(email)):
        return "Password must not contain your email name."
    if workspace_slug and len(workspace_slug) >= 3 and workspace_slug.lower() in low:
        return f'Password must not contain the workspace name "{workspace_slug}".'
    if _is_common(password):
        return (
            "This password is too common (it is on a list of the 10,000 most used passwords, "
            "maybe with numbers or symbols added). Choose one that is harder to guess."
        )
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True if the password matches. A missing hash still spends the same time."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def new_token() -> str:
    """A random URL-safe token (256 bits). Only its hash is stored."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    # SHA-256 is enough here: the token is random, so there is nothing to brute-force.
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    session_version: int
    session_id: uuid.UUID | None = None  # the device session (SPEC A12); None = old token


def create_access_token(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    session_version: int,
    expires_at: dt.datetime,
    session_id: uuid.UUID | None = None,
) -> str:
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "ws": str(workspace_id),
        "sv": session_version,
        "typ": "access",
        "aud": JWT_AUDIENCE,
        "iat": now,
        "exp": expires_at,
        "jti": uuid.uuid4().hex,
    }
    if session_id is not None:
        payload["sid"] = str(session_id)
    return jwt.encode(payload, settings.JWT_SECRET.get_secret_value(), algorithm=JWT_ALGORITHM)


def decode_access_token(settings: Settings, token: str) -> AccessClaims | None:
    """The claims of a valid, unexpired access token, or None."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET.get_secret_value(),
            algorithms=[JWT_ALGORITHM],  # never trust the token's own "alg" header
            audience=JWT_AUDIENCE,
            options={"require": ["sub", "ws", "sv", "typ", "exp", "iat"]},
        )
        if payload["typ"] != "access":
            return None
        return AccessClaims(
            user_id=uuid.UUID(payload["sub"]),
            workspace_id=uuid.UUID(payload["ws"]),
            session_version=int(payload["sv"]),
            session_id=uuid.UUID(payload["sid"]) if "sid" in payload else None,
        )
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None


# --- 2FA pending token (SPEC A10) -----------------------------------------------------------
# After a correct password, a user with 2FA gets this short-lived token (5 minutes) instead of
# a session. Only POST /auth/2fa/verify accepts it; decode_access_token refuses it ("typ").

PENDING_TYP = "2fa_pending"


@dataclass(frozen=True)
class PendingClaims:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    session_version: int
    jti: str


def create_pending_token(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    session_version: int,
    expires_at: dt.datetime,
) -> str:
    payload = {
        "sub": str(user_id),
        "ws": str(workspace_id),
        "sv": session_version,
        "typ": PENDING_TYP,
        "aud": JWT_AUDIENCE,
        "iat": utcnow(),
        "exp": expires_at,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.JWT_SECRET.get_secret_value(), algorithm=JWT_ALGORITHM)


def decode_pending_token(settings: Settings, token: str) -> PendingClaims | None:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET.get_secret_value(),
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            options={"require": ["sub", "ws", "sv", "typ", "exp", "iat", "jti"]},
        )
        if payload["typ"] != PENDING_TYP:
            return None
        return PendingClaims(
            user_id=uuid.UUID(payload["sub"]),
            workspace_id=uuid.UUID(payload["ws"]),
            session_version=int(payload["sv"]),
            jti=str(payload["jti"]),
        )
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
