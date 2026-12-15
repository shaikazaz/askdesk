"""Admin endpoints: users, role changes and the audit log (SPEC A7, A9).

Every query is filtered by the admin's own workspace. A user or log row from another
workspace is answered with 404, exactly like one that does not exist (SPEC A1).
"""

import datetime as dt
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import AdminDep, SessionDep
from app.core.errors import AppError
from app.models import AuditLog, User, Workspace
from app.models.user import ROLES
from app.services import audit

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


class RoleIn(BaseModel):
    role: Role


class AuditOut(BaseModel):
    id: uuid.UUID
    action: str
    target_type: str
    target_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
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


@router.patch("/users/{user_id}", response_model=UserOut)
async def change_role(
    user_id: uuid.UUID, body: RoleIn, current: AdminDep, session: SessionDep
) -> UserOut:
    """Change a user's role. The last admin of a workspace cannot lose the admin role."""
    # Lock the workspace row: role changes in one workspace run one at a time, so two
    # admins demoting each other at once cannot leave the workspace with no admin.
    await session.execute(
        select(Workspace.id).where(Workspace.id == current.workspace_id).with_for_update()
    )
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
    if target.role == "admin":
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


@router.get("/audit-logs", response_model=list[AuditOut])
async def list_audit_logs(
    current: AdminDep,
    session: SessionDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[AuditOut]:
    """Newest first, only this workspace."""
    rows = await session.execute(
        select(AuditLog)
        .where(AuditLog.workspace_id == current.workspace_id)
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
            details=a.details,
            created_at=a.created_at,
        )
        for a in rows.scalars()
    ]
