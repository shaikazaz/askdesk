"""Your own 2FA and re-auth (SPEC A10, A14).

- Setup: POST /me/2fa/setup gives a new secret (text + a QR code made on this server);
  POST /me/2fa/enable with the first code turns it on and returns 10 backup codes, once.
- Members may turn it off (re-auth); staff and admins can't (it is required for them).
- POST /me/2fa/backup-codes makes 10 new codes (re-auth); the old ones stop working.
- POST /me/reauth: the password (and a 2FA code if 2FA is on) unlocks dangerous actions
  on this device for REAUTH_MINUTES.

Codes, secrets and backup codes are never logged or put in the audit log.
"""

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import AccountDep, ReauthDep, RedisDep, SessionDep, SettingsDep
from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import utcnow, verify_password_async
from app.services import audit
from app.services.authentication import twofactor

router = APIRouter(prefix="/me", tags=["account"])

WRONG_CODE = "The code is not correct. Check the time on your phone and try again."
WRONG_REAUTH = "The password or code is not correct."


class TwoFactorStatusOut(BaseModel):
    enabled: bool
    required: bool = Field(description="Staff and admins must have 2FA.")
    backup_codes_left: int


class SetupOut(BaseModel):
    secret: str = Field(description="For typing into the app by hand.")
    otpauth_uri: str
    qr_svg: str = Field(description="The QR code as an SVG data: URI (made on this server).")


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class BackupCodesOut(BaseModel):
    backup_codes: list[str] = Field(description="Shown once. Each works one time.")


class ReauthIn(BaseModel):
    password: str = Field(max_length=1024)
    code: str | None = Field(default=None, max_length=20)


async def _limit(redis, settings, request: Request, name: str, user_id) -> None:
    await ratelimit.hit(
        redis,
        name,
        f"{ratelimit.client_ip(request)}|{user_id}",
        settings.TWOFA_LIMIT_PER_MINUTE,
        60,
    )


@router.get("/2fa", response_model=TwoFactorStatusOut)
async def two_factor_status(current: AccountDep, session: SessionDep) -> TwoFactorStatusOut:
    user = current.user
    return TwoFactorStatusOut(
        enabled=twofactor.is_enabled(user),
        required=twofactor.is_required(user),
        backup_codes_left=await twofactor.backup_codes_left(session, user.id),
    )


@router.post("/2fa/setup", response_model=SetupOut)
async def start_setup(
    current: AccountDep, _fresh: ReauthDep, session: SessionDep, settings: SettingsDep
) -> SetupOut:
    """A new secret to scan (re-auth: 9C2 AC1). Nothing changes until /2fa/enable gets a
    matching code; asking again replaces the pending secret."""
    user = current.user
    if twofactor.is_enabled(user):
        raise AppError(409, "two_factor_on", "Two-factor authentication is already on.")
    secret = twofactor.new_secret()
    user.totp_pending_enc = twofactor.encrypt_secret(settings, secret)
    await session.commit()
    uri = twofactor.provisioning_uri(settings, secret, user.email)
    return SetupOut(secret=secret, otpauth_uri=uri, qr_svg=twofactor.qr_svg_data_uri(uri))


@router.post("/2fa/enable", response_model=BackupCodesOut)
async def enable(
    body: CodeIn,
    request: Request,
    current: AccountDep,
    _fresh: ReauthDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> BackupCodesOut:
    """Turn 2FA on with the first code from the app (re-auth); returns the 10 backup codes
    once."""
    await _limit(redis, settings, request, "2fa_setup", current.user.id)
    user = await twofactor.lock_user(session, current.user)
    if twofactor.is_enabled(user):
        raise AppError(409, "two_factor_on", "Two-factor authentication is already on.")
    if not user.totp_pending_enc:
        raise AppError(409, "no_setup", "Start the setup first.")
    secret = twofactor.decrypt_secret(settings, user.totp_pending_enc)
    step = twofactor.match_totp(secret, body.code, None)
    if step is None:
        raise AppError(400, "invalid_code", WRONG_CODE)
    user.totp_secret_enc = user.totp_pending_enc
    user.totp_pending_enc = None
    user.totp_enabled_at = utcnow()
    user.totp_last_step = step  # this code can't be used again at login
    codes = await twofactor.replace_backup_codes(session, user)
    # 9C2 AC1: enabling 2FA does NOT count as re-auth: on a session left open on a lab PC,
    # someone could add THEIR phone and then delete the account without the password.
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=user.id,
        action="2fa_enabled",
        target_type="user",
        target_id=user.id,
    )
    await session.commit()
    return BackupCodesOut(backup_codes=codes)


@router.post("/2fa/disable", status_code=status.HTTP_204_NO_CONTENT)
async def disable(current: AccountDep, _fresh: ReauthDep, session: SessionDep) -> Response:
    """Members only (re-auth): staff and admins must keep 2FA."""
    user = await twofactor.lock_user(session, current.user)  # 9C2 AC3
    if twofactor.is_required(user):
        raise AppError(
            403, "two_factor_required", "Two-factor authentication is required for your role."
        )
    if not twofactor.is_enabled(user):
        raise AppError(409, "two_factor_off", "Two-factor authentication is not on.")
    await twofactor.turn_off(session, user)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=user.id,
        action="2fa_disabled",
        target_type="user",
        target_id=user.id,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/2fa/backup-codes", response_model=BackupCodesOut)
async def regenerate_backup_codes(
    current: AccountDep, _fresh: ReauthDep, session: SessionDep
) -> BackupCodesOut:
    """10 new backup codes (re-auth); every old code stops working."""
    # 9C2 AC3: one at a time per user (two at once left 20 valid codes)
    user = await twofactor.lock_user(session, current.user)
    if not twofactor.is_enabled(user):
        raise AppError(409, "two_factor_off", "Two-factor authentication is not on.")
    codes = await twofactor.replace_backup_codes(session, user)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=user.id,
        action="backup_codes_regenerated",
        target_type="user",
        target_id=user.id,
    )
    await session.commit()
    return BackupCodesOut(backup_codes=codes)


@router.post("/reauth", status_code=status.HTTP_204_NO_CONTENT)
async def reauthenticate(
    body: ReauthIn,
    request: Request,
    current: AccountDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> Response:
    """Confirm it's you: the password, plus a 2FA code when 2FA is on. Unlocks dangerous
    actions on this device for REAUTH_MINUTES. Wrong attempts count toward the login lockout.
    Errors are 403, not 401 (a 401 would make the web app refresh the session)."""
    user, ws_key, email = current.user, str(current.workspace_id), current.user.email
    await _limit(redis, settings, request, "reauth", user.id)
    ip = ratelimit.client_ip(request)
    await ratelimit.ensure_not_locked(redis, ws_key, email, ip)
    ok = await verify_password_async(user.password_hash, body.password)
    method = None
    if ok and twofactor.is_enabled(user):
        # No code = a failed attempt with the same generic message: never confirm that the
        # password alone was right.
        user = await twofactor.lock_user(session, user)
        method = await twofactor.check_second_factor(session, settings, user, body.code or "")
        ok = method is not None
    if not ok:
        await session.rollback()  # expires `user`: use the email read above
        await ratelimit.login_failed(redis, settings, ws_key, email, ip)
        raise AppError(403, "invalid_credentials", WRONG_REAUTH)
    if current.device is not None:
        current.device.reauth_at = utcnow()
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=user.id,
        action="reauth",
        target_type="session",
        target_id=current.device.id if current.device else None,
        details={"with": method or "password"},
    )
    await session.commit()
    await ratelimit.clear_login_failures(redis, ws_key, email, ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
