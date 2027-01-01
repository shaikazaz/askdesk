"""Admin endpoints: users, role changes, the audit log and feature flags (SPEC A7, A9, F3).

Every query is filtered by the admin's own workspace. A user or log row from another
workspace is answered with 404, exactly like one that does not exist (SPEC A1).
"""

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminDep, ReauthDep, SessionDep, SettingsDep
from app.core.errors import AppError
from app.models import AuditLog, FeatureFlag, User, Workspace
from app.models.user import ROLES
from app.services import audit, data_deletion, flags, mail
from app.services.authentication import twofactor
from app.services.authentication.sessions import TWOFA_RESET, end_all_sessions
from app.services.documents import profiles

router = APIRouter(prefix="/admin", tags=["admin"])

Role = Literal["member", "staff", "admin"]
assert set(ROLES) == {"member", "staff", "admin"}  # noqa: S101  # keep Role in step with the DB


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    is_active: bool
    created_at: dt.datetime
    last_login_at: dt.datetime | None
    two_factor_enabled: bool = False


class RoleIn(BaseModel):
    role: Role


class AuditOut(BaseModel):
    id: uuid.UUID
    action: str
    target_type: str
    target_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    actor_email: str | None = None  # D84: None = the system, or an account deleted since
    details: dict[str, Any]
    created_at: dt.datetime


def _user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        role=u.role,  # type: ignore[arg-type]
        is_active=u.is_active,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
        two_factor_enabled=twofactor.is_enabled(u),
    )


@router.get("/users", response_model=list[UserOut])
async def list_users(
    current: AdminDep,
    session: SessionDep,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[UserOut]:
    """Accounts in the admin's workspace (guests are not listed)."""
    rows = await session.execute(
        select(User)
        .where(User.workspace_id == current.workspace_id, User.is_guest.is_(False))
        .order_by(User.created_at, User.id)
        .limit(limit)
        .offset(offset)
    )
    return [_user_out(u) for u in rows.scalars()]


async def _still_admin(session: AsyncSession, current) -> None:
    """9C2 AC6: re-read the caller's role AFTER the workspace lock. An admin demoted by
    another admin a moment ago (whose request held the lock) must not finish this one."""
    role = await session.scalar(
        select(User.role)
        .where(User.id == current.user.id)
        .execution_options(populate_existing=True)
    )
    if role != "admin":
        raise AppError(403, "forbidden", "You are no longer an admin.")


@router.patch("/users/{user_id}", response_model=UserOut)
async def change_role(
    user_id: uuid.UUID, body: RoleIn, current: AdminDep, _fresh: ReauthDep, session: SessionDep
) -> UserOut:
    """Change a user's role (re-auth, SPEC A14). The last admin of a workspace cannot lose
    the admin role. A new staff member or admin must set up 2FA at their next request."""
    # Lock the workspace row: role changes in one workspace run one at a time, so two
    # admins demoting each other at once cannot leave the workspace with no admin.
    await session.execute(
        select(Workspace.id).where(Workspace.id == current.workspace_id).with_for_update()
    )
    await _still_admin(session, current)
    target = (
        await session.execute(
            select(User)
            .where(
                User.id == user_id,
                User.workspace_id == current.workspace_id,
                User.is_guest.is_(False),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if target is None:
        raise AppError(404, "not_found", "User not found.")
    if target.role == body.role:
        return _user_out(target)
    # 9C2 AC7: only removing an ACTIVE admin can leave the workspace without one
    if target.role == "admin" and target.is_active:
        admins = await session.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.workspace_id == current.workspace_id,
                User.role == "admin",
                User.is_active.is_(True),
                User.is_guest.is_(False),
            )
        )
        if (admins or 0) <= 1:
            raise AppError(409, "last_admin", "A workspace needs at least one admin.")

    old_role = target.role
    target.role = body.role
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="role_change",
        target_type="user",
        target_id=target.id,
        details={"from": old_role, "to": body.role},
    )
    await session.commit()
    return _user_out(target)


@router.delete("/users/{user_id}/2fa", status_code=status.HTTP_204_NO_CONTENT)
async def reset_two_factor(
    user_id: uuid.UUID, current: AdminDep, _fresh: ReauthDep, session: SessionDep
) -> Response:
    """Reset another user's 2FA (lost phone; SPEC A10, re-auth A14): the secret and backup
    codes are deleted and every session of that user ends. Staff and admins set it up again
    at their next login. Your own 2FA: ask another admin, or `python -m app.reset_2fa`."""
    target = (
        await session.execute(
            select(User)
            .where(
                User.id == user_id,
                User.workspace_id == current.workspace_id,
                User.is_guest.is_(False),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if target is None:
        raise AppError(404, "not_found", "User not found.")
    if target.id == current.user.id:
        raise AppError(
            409,
            "own_two_factor",
            "You can't reset your own 2FA here. Ask another admin, or use the command line tool.",
        )
    if not twofactor.is_enabled(target) and not target.totp_pending_enc:
        raise AppError(409, "two_factor_off", "This user has no two-factor authentication.")
    await twofactor.turn_off(session, target)
    ended = await end_all_sessions(session, target, TWOFA_RESET)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="2fa_reset",
        target_type="user",
        target_id=target.id,
        details={"email": target.email, "sessions_ended": ended},
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class WorkspaceSettingsOut(BaseModel):
    """9E E1: the college's display name and the programme / year / level lists."""

    name: str
    programmes: list[str]
    years: list[int]
    levels: list[str]


class WorkspaceSettingsIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    programmes: list[Any] | None = None
    years: list[Any] | None = None
    levels: list[Any] | None = None


def _settings_out(ws: Workspace) -> WorkspaceSettingsOut:
    opts = profiles.options_of(ws.settings)
    return WorkspaceSettingsOut(
        name=ws.name, programmes=opts.programmes, years=opts.years, levels=opts.levels
    )


@router.get("/workspace", response_model=WorkspaceSettingsOut)
async def get_workspace_settings(current: AdminDep, session: SessionDep) -> WorkspaceSettingsOut:
    ws = await session.get(Workspace, current.workspace_id)
    if ws is None:
        raise AppError(404, "not_found", "Workspace not found.")
    return _settings_out(ws)


@router.patch("/workspace", response_model=WorkspaceSettingsOut)
async def update_workspace_settings(
    body: WorkspaceSettingsIn, current: AdminDep, session: SessionDep
) -> WorkspaceSettingsOut:
    """Change the display name (the slug in links never changes) and the profile lists."""
    fields = body.model_fields_set
    if "name" in fields and not (body.name or "").strip():
        raise AppError(422, "validation_error", "name: can't be empty.")
    try:
        checked = profiles.check_options(
            body.programmes if "programmes" in fields else None,
            body.years if "years" in fields else None,
            body.levels if "levels" in fields else None,
        )
    except ValueError as exc:
        raise AppError(422, "validation_error", str(exc)) from None
    ws = await session.get(Workspace, current.workspace_id, with_for_update=True)
    if ws is None:
        raise AppError(404, "not_found", "Workspace not found.")
    old = profiles.options_of(ws.settings)
    new = {
        "programmes": checked.programmes if "programmes" in fields else old.programmes,
        "years": checked.years if "years" in fields else old.years,
        "levels": checked.levels if "levels" in fields else old.levels,
    }
    ws.settings = {**(ws.settings or {}), "profile_options": new}
    if "name" in fields and body.name:
        ws.name = body.name.strip()
    audit.record(
        session,
        workspace_id=ws.id,
        actor_user_id=current.user.id,
        action="workspace_settings_changed",
        target_type="workspace",
        target_id=ws.id,
        details={"fields": sorted(fields)},
    )
    await session.commit()
    return _settings_out(ws)


@router.get("/audit-logs", response_model=list[AuditOut])
async def list_audit_logs(
    current: AdminDep,
    session: SessionDep,
    action: Annotated[str | None, Query(max_length=50, pattern=r"^[a-z0-9_]+$")] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[AuditOut]:
    """Newest first, only this workspace."""
    query = select(AuditLog, User.email).outerjoin(
        User, (User.id == AuditLog.actor_user_id) & (User.workspace_id == AuditLog.workspace_id)
    )
    if action:
        query = query.where(AuditLog.action == action)
    rows = await session.execute(
        query.where(AuditLog.workspace_id == current.workspace_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(limit)
        .offset(offset)
    )
    return [
        AuditOut(
            id=a.id,
            action=a.action,
            target_type=a.target_type,
            target_id=a.target_id,
            actor_user_id=a.actor_user_id,
            actor_email=email,
            details=a.details,
            created_at=a.created_at,
        )
        for a, email in rows.all()
    ]


class FlagOut(BaseModel):
    key: str
    enabled: bool
    default: bool
    description: str


class FlagIn(BaseModel):
    enabled: bool


@router.get("/feature-flags", response_model=list[FlagOut])
async def list_flags(current: AdminDep, session: SessionDep) -> list[FlagOut]:
    """This workspace's feature flags (a flag never set has its default)."""
    values = await flags.all_flags(session, current.workspace_id)
    return [
        FlagOut(key=key, enabled=values[key], default=default, description=text)
        for key, (default, text) in flags.FLAGS.items()
    ]


@router.put("/feature-flags/{key}", response_model=FlagOut)
async def set_flag(key: str, body: FlagIn, current: AdminDep, session: SessionDep) -> FlagOut:
    """Turn a feature on or off for this workspace only (e.g. verified_matching, F3)."""
    if key not in flags.FLAGS:
        raise AppError(404, "not_found", "Unknown feature flag.")
    row = (
        await session.execute(
            select(FeatureFlag)
            .where(FeatureFlag.workspace_id == current.workspace_id, FeatureFlag.key == key)
            .with_for_update()
        )
    ).scalar_one_or_none()
    old = await flags.is_enabled(session, current.workspace_id, key)
    if row is None:
        row = FeatureFlag(workspace_id=current.workspace_id, key=key, enabled=body.enabled)
        session.add(row)
    else:
        row.enabled = body.enabled
    if old != body.enabled:
        audit.record(
            session,
            workspace_id=current.workspace_id,
            actor_user_id=current.user.id,
            action="feature_flag",
            target_type="workspace",
            target_id=current.workspace_id,
            details={"key": key, "from": old, "to": body.enabled},
        )
    await session.commit()
    default, text = flags.FLAGS[key]
    return FlagOut(key=key, enabled=body.enabled, default=default, description=text)


@router.delete(
    "/users/{user_id}/data",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a user's data and account (SPEC I4; re-auth, audited)",
)
async def delete_user_data(
    user_id: uuid.UUID,
    current: AdminDep,
    _fresh: ReauthDep,
    session: SessionDep,
    settings: SettingsDep,
    mailer: Annotated[mail.Mailer, Depends(mail.get_mailer)],
) -> Response:
    """The same deletion as DELETE /me, for a user of the admin's own workspace (audited
    "data_deletion" with the admin as actor). Not the last admin (409)."""
    target = await data_deletion.lock_target(session, current.workspace_id, user_id)
    await _still_admin(session, current)  # 9C2 AC6
    if target is None:
        raise AppError(404, "not_found", "User not found.")
    await data_deletion.delete_user_data(
        session, settings, mailer, target=target, actor=current.user, by="admin"
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
