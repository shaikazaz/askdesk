"""TOTP two-factor authentication (SPEC A10).

- RFC 6238 codes (pyotp): 6 digits, 30-second steps, one step of clock drift either side.
- Each accepted code moves users.totp_last_step forward, so the same code (or an older
  one) never works twice.
- The secret is encrypted with Fernet (TOTP_ENCRYPTION_KEY) before it is stored.
- 10 single-use backup codes, shown once, stored as Argon2id hashes.
- The QR code is drawn here (segno, SVG); no online QR service ever sees the secret.

Never log a code, a secret or a backup code.
"""

import datetime as dt
import hmac
import re
import secrets
import uuid

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import hash_password_async, utcnow, verify_password_async
from app.models import BackupCode, User

REQUIRED_ROLES = ("staff", "admin")  # members and guests: optional (off)
STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
BACKUP_CODE_COUNT = 10
# No 0/o, 1/l/i: easy to copy from paper. 10 characters = about 49 bits each.
_BACKUP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_BACKUP_LENGTH = 10
_TOTP_CODE = re.compile(r"^\d{6}$")

TOTP = "totp"
BACKUP = "backup"


class TwoFactorError(Exception):
    pass


def _fernet(settings: Settings) -> Fernet:
    return Fernet(settings.TOTP_ENCRYPTION_KEY.get_secret_value().encode())


def encrypt_secret(settings: Settings, secret: str) -> str:
    return _fernet(settings).encrypt(secret.encode()).decode()


def decrypt_secret(settings: Settings, token: str) -> str:
    try:
        return _fernet(settings).decrypt(token.encode()).decode()
    except InvalidToken as exc:  # wrong key in .env, or a damaged value
        raise TwoFactorError("the 2FA secret can't be decrypted with TOTP_ENCRYPTION_KEY") from exc


def is_enabled(user: User) -> bool:
    return user.totp_enabled_at is not None and user.totp_secret_enc is not None


def is_required(user: User) -> bool:
    return not user.is_guest and user.role in REQUIRED_ROLES


def setup_required(user: User) -> bool:
    """Staff and admins can't use staff features until 2FA is on."""
    return is_required(user) and not is_enabled(user)


def new_secret() -> str:
    return pyotp.random_base32()  # 32 base32 characters = 160 bits (RFC 4226)


def provisioning_uri(settings: Settings, secret: str, email: str) -> str:
    return pyotp.TOTP(secret, digits=DIGITS, interval=STEP_SECONDS).provisioning_uri(
        name=email, issuer_name=settings.TOTP_ISSUER
    )


def qr_svg_data_uri(uri: str) -> str:
    """The otpauth:// link as a QR code image (an SVG data: URI), made on this server."""
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=4)


def current_step(now: dt.datetime | None = None) -> int:
    return int((now or utcnow()).timestamp()) // STEP_SECONDS


def normalize_code(code: str) -> str:
    return re.sub(r"[\s-]", "", code or "").lower()


def match_totp(
    secret: str, code: str, last_step: int | None, now: dt.datetime | None = None
) -> int | None:
    """The time step the code belongs to (now, or one step either side), or None. Steps at
    or before `last_step` were used already and never match again."""
    code = normalize_code(code)
    if not _TOTP_CODE.fullmatch(code):
        return None
    totp = pyotp.TOTP(secret, digits=DIGITS, interval=STEP_SECONDS)
    step_now = current_step(now)
    for step in (step_now - DRIFT_STEPS, step_now, step_now + DRIFT_STEPS):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp.generate_otp(step), code):
            return step
    return None


def new_backup_codes() -> list[str]:
    """10 codes like "k7m2q-x9rtp" (shown once; only their hashes are kept)."""
    codes = []
    for _ in range(BACKUP_CODE_COUNT):
        raw = "".join(secrets.choice(_BACKUP_ALPHABET) for _ in range(_BACKUP_LENGTH))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


async def replace_backup_codes(session: AsyncSession, user: User) -> list[str]:
    """Delete the old codes and store 10 new hashed ones. Returns the codes in clear text,
    once, for the user to write down."""
    await session.execute(delete(BackupCode).where(BackupCode.user_id == user.id))
    codes = new_backup_codes()
    for code in codes:
        # 9G (Q5 gap): Argon2 off the event loop, through the same 2 slots as passwords
        code_hash = await hash_password_async(normalize_code(code))
        session.add(
            BackupCode(workspace_id=user.workspace_id, user_id=user.id, code_hash=code_hash)
        )
    return codes


async def backup_codes_left(session: AsyncSession, user_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(BackupCode)
            .where(BackupCode.user_id == user_id, BackupCode.used_at.is_(None))
        )
        or 0
    )


async def _use_backup_code(session: AsyncSession, user: User, code: str) -> bool:
    code = normalize_code(code)
    if len(code) != _BACKUP_LENGTH:
        return False
    unused = (
        await session.execute(
            select(BackupCode)
            .where(BackupCode.user_id == user.id, BackupCode.used_at.is_(None))
            .with_for_update()  # two requests with one code: only the first can use it
        )
    ).scalars()
    for row in unused:
        if await verify_password_async(row.code_hash, code):  # 9G: off the event loop
            row.used_at = utcnow()
            return True
    return False


async def lock_user(session: AsyncSession, user: User) -> User:
    """Re-read the user with a row lock: two requests with the same code are checked one
    after the other, so the second sees the step already used."""
    locked = (
        await session.execute(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return locked


async def check_second_factor(
    session: AsyncSession, settings: Settings, user: User, code: str
) -> str | None:
    """Accept a TOTP code or an unused backup code. Returns TOTP, BACKUP or None.
    The caller must hold the user row lock (lock_user) and commit afterwards."""
    if not is_enabled(user) or not code:
        return None
    assert user.totp_secret_enc is not None  # noqa: S101  # is_enabled checked it
    step = match_totp(decrypt_secret(settings, user.totp_secret_enc), code, user.totp_last_step)
    if step is not None:
        user.totp_last_step = step
        return TOTP
    if await _use_backup_code(session, user, code):
        return BACKUP
    return None


async def turn_off(session: AsyncSession, user: User) -> None:
    """Remove the secret (current and pending) and every backup code."""
    user.totp_secret_enc = None
    user.totp_pending_enc = None
    user.totp_enabled_at = None
    user.totp_last_step = None
    await session.execute(delete(BackupCode).where(BackupCode.user_id == user.id))
