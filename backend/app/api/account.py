"""The signed-in user's own security pages: devices and password (SPEC A12, A13, A15).

These use AccountDep (any real account, no 2FA-setup gate), so a staff member who still has
to set up 2FA can see their devices or log out others. Someone else's session is 404.
"""

import datetime as dt
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import AccountDep, ReauthDep, RedisDep, SessionDep, SettingsDep
from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import (
    hash_password_async,
    password_problem,
    pending_void_key,
    utcnow,
    verify_password_async,
)
from app.services import audit, data_deletion, mail
from app.services.authentication.accounts import RESET_PASSWORD, void_email_tokens
from app.services.authentication.sessions import (
    LOGGED_OUT_HERE,
    OTHERS_LOGGED_OUT,
    PASSWORD_CHANGE,
    active_sessions,
    clear_session_cookies,
    end_all_sessions,
    revoke_family,
)

router = APIRouter(prefix="/me", tags=["account"])

WRONG_PASSWORD = "The password is incorrect."  # noqa: S105  # a message, not a password
NOT_FOUND = "Device not found."


class DeviceOut(BaseModel):
    id: uuid.UUID
    browser: str
    os: str
    first_seen: dt.datetime
    last_active: dt.datetime
    current: bool = Field(description="This browser.")


class RevokedOut(BaseModel):
    logged_out: int


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


@router.get("/sessions", response_model=list[DeviceOut])
async def list_devices(current: AccountDep, session: SessionDep) -> list[DeviceOut]:
    """The signed-in devices, most recently active first (SPEC A12)."""
    devices = await active_sessions(session, current.user.id)
    devices.sort(key=lambda d: d.last_active_at, reverse=True)
    here = current.device.id if current.device else None
    return [
        DeviceOut(
            id=d.id,
            browser=d.browser,
            os=d.os,
            first_seen=d.created_at,
            last_active=d.last_active_at,
            current=d.id == here,
        )
        for d in devices
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def log_out_device(
    session_id: uuid.UUID, current: AccountDep, session: SessionDep, settings: SettingsDep
) -> Response:
    """Log out one device. Its next request gets 401 at once (not after 15 minutes)."""
    device = next(
        (d for d in await active_sessions(session, current.user.id) if d.id == session_id), None
    )
    if device is None:  # unknown, already ended, or another user's: all look the same
        raise AppError(404, "not_found", NOT_FOUND)
    await revoke_family(session, device.id, LOGGED_OUT_HERE)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="session_revoked",
        target_type="session",
        target_id=device.id,
        details={"device": f"{device.browser} on {device.os}"},
    )
    await session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if current.device and device.id == current.device.id:
        clear_session_cookies(response, settings)
    return response


@router.post("/sessions/revoke-others", response_model=RevokedOut)
async def log_out_other_devices(current: AccountDep, session: SessionDep) -> RevokedOut:
    """ "Log out all other devices": every session except this browser's."""
    here = current.device.id if current.device else None
    ended = 0
    for device in await active_sessions(session, current.user.id):
        if device.id != here:
            await revoke_family(session, device.id, OTHERS_LOGGED_OUT)
            ended += 1
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="sessions_revoked_others",
        target_type="user",
        target_id=current.user.id,
        details={"logged_out": ended},
    )
    await session.commit()
    return RevokedOut(logged_out=ended)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeIn,
    request: Request,
    current: AccountDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> Response:
    """Change the password (SPEC A15 rules). Needs the current password; other devices are
    logged out, this one stays signed in. Wrong passwords count toward the login lockout."""
    user, ws = current.user, current.workspace
    ws_key = str(ws.id)
    await ratelimit.hit(
        redis,
        "password_change",
        f"{ratelimit.client_ip(request)}|{user.id}",
        settings.LOGIN_LIMIT_PER_MINUTE,
        60,
    )
    ip = ratelimit.client_ip(request)
    await ratelimit.ensure_not_locked(redis, ws_key, user.email, ip)
    if not await verify_password_async(user.password_hash, body.current_password):
        await ratelimit.login_failed(redis, settings, ws_key, user.email, ip)
        # 403, not 401: a 401 would make the web app try a token refresh.
        raise AppError(403, "invalid_credentials", WRONG_PASSWORD)
    problem = password_problem(body.new_password, email=user.email, workspace_slug=ws.slug)
    if problem:
        raise AppError(422, "validation_error", problem)
    user.password_hash = await hash_password_async(body.new_password)
    here = current.device.id if current.device else None
    ended = await end_all_sessions(session, user, PASSWORD_CHANGE, keep=here)
    # 9C Q9: old reset links and half-finished 2FA logins (made with the old password) die.
    await void_email_tokens(session, user, RESET_PASSWORD)
    await redis.set(
        pending_void_key(user.id),
        str(time.time()),
        ex=settings.TWOFA_PENDING_MINUTES * 60 + 60,
    )
    if current.device is not None:
        current.device.reauth_at = utcnow()
    audit.record(
        session,
        workspace_id=ws.id,
        actor_user_id=user.id,
        action="password_change",
        target_type="user",
        target_id=user.id,
        details={"other_devices_logged_out": ended},
    )
    await session.commit()
    await ratelimit.clear_login_failures(redis, ws_key, user.email, ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete my data and my account (SPEC I4; re-auth required)",
)
async def delete_my_data(
    current: AccountDep,
    _fresh: ReauthDep,
    session: SessionDep,
    settings: SettingsDep,
    mailer: Annotated[mail.Mailer, Depends(mail.get_mailer)],
) -> Response:
    """Deletes the caller's questions, answers, feedback, escalations, devices, 2FA and
    account; staff content stays as "Deleted user". The last admin gets 409. A confirmation
    email goes out first; every device is logged out at once (its session row is gone)."""
    target = await data_deletion.lock_target(session, current.workspace_id, current.user.id)
    if target is None:  # deleted by an admin a moment ago
        raise AppError(404, "not_found", "Account not found.")
    await data_deletion.delete_user_data(
        session, settings, mailer, target=target, actor=current.user, by="self"
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response
