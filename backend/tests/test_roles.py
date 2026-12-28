"""SPEC A7: roles; admins change roles; the last admin is protected."""

import pytest
from sqlalchemy import select

from app.core.security import utcnow
from app.models import AuditLog
from app.services.authentication import twofactor
from tests.auth_helpers import TOTP_SECRET, csrf, log_in, make_active_user, make_guest
from tests.factories import make_workspace


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", email_domain="college.edu")


@pytest.fixture
async def admin(db_session, ws):
    return await make_active_user(db_session, ws, role="admin", email="head@college.edu")


@pytest.fixture
async def as_admin(db_client, db_session, settings, admin):
    return await log_in(db_client, db_session, settings, admin)


async def set_role(client, user_id, role):
    return await client.patch(f"/admin/users/{user_id}", json={"role": role}, headers=csrf(client))


async def test_admin_promotes_a_member_and_it_is_audited(as_admin, db_session, ws, admin):
    member = await make_active_user(db_session, ws)
    response = await set_role(as_admin, member.id, "staff")
    assert response.status_code == 200
    assert response.json()["role"] == "staff"
    await db_session.refresh(member)
    assert member.role == "staff"

    [entry] = (await db_session.execute(select(AuditLog))).scalars().all()
    assert entry.action == "role_change" and entry.target_type == "user"
    assert entry.target_id == member.id and entry.actor_user_id == admin.id
    assert entry.workspace_id == ws.id
    assert entry.details == {"from": "member", "to": "staff"}


async def test_same_role_is_a_no_op_without_audit(as_admin, db_session, ws):
    member = await make_active_user(db_session, ws)
    assert (await set_role(as_admin, member.id, "member")).status_code == 200
    assert (await db_session.execute(select(AuditLog))).first() is None


async def test_last_admin_cannot_be_demoted(as_admin, db_session, admin):
    response = await set_role(as_admin, admin.id, "staff")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "last_admin"
    await db_session.refresh(admin)
    assert admin.role == "admin"
    assert (await db_session.execute(select(AuditLog))).first() is None


async def test_an_admin_can_step_down_when_another_admin_exists(
    as_admin, make_client, db_session, settings, ws, admin
):
    second = await make_active_user(db_session, ws, role="admin")
    assert (await set_role(as_admin, admin.id, "member")).status_code == 200
    # Now `second` is the last admin and is protected.
    other = await log_in(make_client(), db_session, settings, second)
    assert (await set_role(other, second.id, "staff")).status_code == 409


async def test_inactive_admins_do_not_count(as_admin, db_session, ws, admin):
    await make_active_user(db_session, ws, role="admin", is_active=False)
    assert (await set_role(as_admin, admin.id, "staff")).status_code == 409


async def test_role_change_applies_at_once(db_client, make_client, db_session, settings, ws, admin):
    member = await make_active_user(db_session, ws)
    member_client = await log_in(make_client(), db_session, settings, member)
    assert (await member_client.get("/admin/users")).status_code == 403

    await log_in(db_client, db_session, settings, admin)
    await set_role(db_client, member.id, "admin")
    # Same access token as before: the role is read from the database on each request.
    # A new admin must first set up 2FA (SPEC A10) ...
    response = await member_client.get("/admin/users")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "two_factor_setup_required"
    # ... and then the admin pages work with the same token.
    member.totp_secret_enc = twofactor.encrypt_secret(settings, TOTP_SECRET)
    member.totp_enabled_at = utcnow()
    await db_session.flush()
    assert (await member_client.get("/admin/users")).status_code == 200


@pytest.mark.parametrize("role", ["member", "staff"])
async def test_non_admins_cannot_change_roles(db_client, db_session, settings, ws, admin, role):
    actor = await make_active_user(db_session, ws, role=role)
    await log_in(db_client, db_session, settings, actor)
    response = await set_role(db_client, actor.id, "admin")
    assert response.status_code == 403
    await db_session.refresh(actor)
    assert actor.role == role


async def test_invalid_role_is_422(as_admin, db_session, ws):
    member = await make_active_user(db_session, ws)
    assert (await set_role(as_admin, member.id, "superuser")).status_code == 422
    assert (await set_role(as_admin, member.id, "guest")).status_code == 422


async def test_unknown_user_is_404(as_admin):
    response = await set_role(as_admin, "6f1b0c56-0000-4000-8000-000000000000", "staff")
    assert response.status_code == 404


async def test_guests_have_no_role_to_change(as_admin, db_session):
    demo = await make_workspace(db_session, is_demo=True)
    guest = await make_guest(db_session, demo)
    assert (await set_role(as_admin, guest.id, "admin")).status_code == 404


async def test_admin_lists_users_of_the_workspace(as_admin, db_session, ws, admin):
    member = await make_active_user(db_session, ws, role="member")
    response = await as_admin.get("/admin/users")
    assert response.status_code == 200
    rows = {u["id"]: u for u in response.json()}
    assert set(rows) == {str(admin.id), str(member.id)}
    assert rows[str(member.id)]["role"] == "member"
    assert "password_hash" not in rows[str(member.id)]


async def test_an_inactive_admin_can_be_demoted_by_the_only_active_one(as_admin, db_session, ws):
    # 9C2 AC7: the last-ACTIVE-admin rule blocked removing an inactive admin
    sleeping = await make_active_user(
        db_session, ws, role="admin", is_active=False, email="old-admin@college.edu"
    )
    response = await set_role(as_admin, sleeping.id, "member")
    assert response.status_code == 200, response.text


async def test_a_demoted_admin_cannot_finish_a_role_change(as_admin, db_session, ws, admin):
    # 9C2 AC6: the role is checked again after the workspace lock (the other admin's
    # request that demoted this one held it)
    from sqlalchemy import update

    from app.models import User

    member = await make_active_user(db_session, ws)
    await make_active_user(db_session, ws, role="admin", email="other-admin@college.edu")
    await db_session.execute(
        update(User).where(User.id == admin.id).values(role="staff")
        .execution_options(synchronize_session=False)
    )  # fmt: skip
    response = await set_role(as_admin, member.id, "staff")
    assert response.status_code == 403


async def test_the_role_is_read_again_after_the_lock(db_session, admin):
    # 9C2 AC6, directly: the request started as admin; the row says staff now
    import pytest as _pytest
    from sqlalchemy import update

    from app.api.admin import _still_admin
    from app.core.errors import AppError
    from app.models import User

    class Current:
        user = admin

    await _still_admin(db_session, Current)  # still admin: fine
    await db_session.execute(
        update(User).where(User.id == admin.id).values(role="staff")
        .execution_options(synchronize_session=False)
    )  # fmt: skip
    with _pytest.raises(AppError) as info:
        await _still_admin(db_session, Current)
    assert info.value.status_code == 403


async def test_a_demotion_that_lands_while_the_request_waits_for_the_lock_is_seen(
    as_admin, db_session, ws, admin, monkeypatch
):
    # 9G AC6, the real race: the request passed its first role check (admin), then waited for
    # the workspace lock while another admin's request demoted it and committed.
    from sqlalchemy import update

    from app.models import User

    member = await make_active_user(db_session, ws)
    await make_active_user(db_session, ws, role="admin", email="other-admin@college.edu")
    original = db_session.execute

    async def execute(statement, *args, **kwargs):
        result = await original(statement, *args, **kwargs)
        if getattr(statement, "_for_update_arg", None) is not None and "workspaces" in str(
            statement
        ):
            await original(
                update(User).where(User.id == admin.id).values(role="staff")
                .execution_options(synchronize_session=False)
            )  # fmt: skip
        return result

    monkeypatch.setattr(db_session, "execute", execute)
    response = await set_role(as_admin, member.id, "staff")
    assert response.status_code == 403, response.text
    assert response.json()["error"]["message"] == "You are no longer an admin."
