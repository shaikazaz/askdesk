"""SPEC A10: TOTP 2FA (required for staff and admins), the 2FA login step, backup codes,
admin reset and the reset_2fa command line tool.

Codes come from the same fixed test secret an authenticator app would hold (pyotp).
"""

import datetime as dt
import logging
import re

import pyotp
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import DEV_TOTP_ENCRYPTION_KEY, Settings
from app.core.security import create_pending_token, utcnow
from app.models import AuditLog, BackupCode, User, UserSession
from app.reset_2fa import ResetError, reset_two_factor
from app.services.authentication import twofactor
from app.services.authentication.sessions import ACCESS_COOKIE
from tests.auth_helpers import (
    PASSWORD,
    TOTP_SECRET,
    csrf,
    log_in,
    make_active_user,
    totp_code,
)
from tests.factories import make_document, make_workspace

PENDING = "twofa_pending"
BACKUP_FORMAT = re.compile(r"^[a-z2-9]{5}-[a-z2-9]{5}$")


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", name="CSE Dept", email_domain="college.edu")


@pytest.fixture
async def staff(db_session, ws):
    return await make_active_user(db_session, ws, email="sita@college.edu", role="staff")


async def password_step(client, email="sita@college.edu", password=PASSWORD):
    return await client.post("/w/cse/auth/login", json={"email": email, "password": password})


async def code_step(client, code):
    return await client.post("/auth/2fa/verify", json={"code": code})


async def actions(db_session, name):
    rows = await db_session.execute(select(AuditLog).where(AuditLog.action == name))
    return rows.scalars().all()


# --- settings: the encryption key ------------------------------------------------------------

PROD = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@db/x",
    "REDIS_URL": "redis://r:6379/0",
    "JWT_SECRET": "p" * 40,
    "ENV": "production",
    "LLM_PROVIDERS": "groq",
    "SEARCH_REWRITE_PROVIDERS": "groq",
    "EMBED_PROVIDER": "ollama",
    "EMAIL_PROVIDER": "smtp",
    # Real-looking mail and URL settings (test data): production refuses dev defaults.
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_USER": "sender@example.org",
    "SMTP_PASSWORD": "test-only-smtp-password",
    "EMAIL_FROM": "AskDesk <sender@example.org>",
    "APP_BASE_URL": "https://askdesk.example.org",
    # 9C Q10: a developer's .env may hold bigger caps (environment variables win over
    # _env_file=None); production needs the free-budget caps.
    "COOKIE_SECURE": "true",
    "TRUSTED_PROXY_IPS": "172.30.0.10",  # Caddy (SPEC J1)
    # 9C2 QA9: a login needs STARTTLS; a provider in the list needs its key (test data)
    "SMTP_STARTTLS": "true",
    "GROQ_API_KEY": "test-only-groq-key-not-real",
    "DAILY_REQUEST_CAP": "35",
    "LLM_GLOBAL_DAILY_CAP": "80",
    "DEMO_DAILY_CAP": "10",
}


def test_production_refuses_the_dev_key_without_showing_it():
    with pytest.raises(ValidationError, match="dev key") as error:
        Settings(_env_file=None, **PROD)  # type: ignore[arg-type]
    assert DEV_TOTP_ENCRYPTION_KEY not in str(error.value)
    with pytest.raises(ValidationError, match="dev key"):
        Settings(_env_file=None, **PROD, TOTP_ENCRYPTION_KEY=DEV_TOTP_ENCRYPTION_KEY)  # type: ignore[arg-type]


def test_production_starts_with_a_real_key():
    key = "cmVhbC1sb29raW5nLWtleS1mb3ItdGhlLXRlc3QtMDE="
    assert Settings(_env_file=None, **PROD, TOTP_ENCRYPTION_KEY=key).ENV == "production"  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["too-short", "not base64 at all!!", "YWJj"])
def test_a_key_that_is_not_a_fernet_key_is_refused(bad):
    with pytest.raises(ValidationError, match="Fernet key") as error:
        Settings(_env_file=None, TOTP_ENCRYPTION_KEY=bad)  # type: ignore[call-arg]
    assert bad not in str(error.value)


def test_secrets_are_encrypted_and_a_wrong_key_cannot_read_them(settings):
    stored = twofactor.encrypt_secret(settings, TOTP_SECRET)
    assert TOTP_SECRET not in stored
    assert twofactor.decrypt_secret(settings, stored) == TOTP_SECRET
    other = settings.model_copy(
        update={
            "TOTP_ENCRYPTION_KEY": Settings(
                _env_file=None, TOTP_ENCRYPTION_KEY="b" * 43 + "="
            ).TOTP_ENCRYPTION_KEY
        }  # type: ignore[call-arg]
    )
    with pytest.raises(twofactor.TwoFactorError):
        twofactor.decrypt_secret(other, stored)


# --- codes -----------------------------------------------------------------------------------


def test_codes_match_now_and_one_step_either_side_only():
    now = utcnow()
    step = twofactor.current_step(now)
    totp = pyotp.TOTP(TOTP_SECRET)
    for offset, ok in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
        code = totp.generate_otp(step + offset)
        assert (twofactor.match_totp(TOTP_SECRET, code, None, now) == step + offset) is ok


def test_a_used_step_and_older_ones_never_match_again():
    now = utcnow()
    step = twofactor.current_step(now)
    code = totp_code()
    assert twofactor.match_totp(TOTP_SECRET, code, step, now) is None
    assert twofactor.match_totp(TOTP_SECRET, totp_code(steps_ahead=-1), step, now) is None
    assert twofactor.match_totp(TOTP_SECRET, totp_code(steps_ahead=1), step, now) == step + 1


@pytest.mark.parametrize("junk", ["", "12345", "1234567", "abcdef", "12 34 5x"])
def test_malformed_codes_never_match(junk):
    assert twofactor.match_totp(TOTP_SECRET, junk, None) is None


def test_backup_codes_are_ten_unique_easy_to_copy_codes():
    codes = twofactor.new_backup_codes()
    assert len(codes) == len(set(codes)) == 10
    assert all(BACKUP_FORMAT.fullmatch(c) for c in codes)


def test_the_qr_code_is_made_locally_as_svg():
    uri = "otpauth://totp/AskDesk:sita%40college.edu?secret=ABC&issuer=AskDesk"
    image = twofactor.qr_svg_data_uri(uri)
    assert image.startswith("data:image/svg+xml")
    assert "https://" not in image  # no online QR service anywhere


# --- the login with 2FA ----------------------------------------------------------------------


async def test_password_step_gives_only_a_short_pending_cookie(
    db_client, db_session, staff, outbox
):
    response = await password_step(db_client)
    assert response.status_code == 200
    assert response.json() == {"two_factor_required": True}
    headers = {h.split("=", 1)[0]: h.lower() for h in response.headers.get_list("set-cookie")}
    assert set(headers) == {PENDING}  # no access, refresh, CSRF or device cookie yet
    assert "httponly" in headers[PENDING] and "max-age=300" in headers[PENDING]
    assert "path=/auth/2fa" in headers[PENDING] and "samesite=lax" in headers[PENDING]
    assert (await db_session.execute(select(UserSession))).scalars().all() == []
    assert outbox == []  # the new-login email comes only after the code


async def test_the_pending_token_is_not_a_session(db_client, settings, staff):
    await password_step(db_client)
    assert (await db_client.get("/me")).status_code == 401  # the cookie isn't even sent
    pending = create_pending_token(
        settings,
        user_id=staff.id,
        workspace_id=staff.workspace_id,
        session_version=staff.session_version,
        expires_at=utcnow() + dt.timedelta(minutes=5),
    )
    db_client.cookies.set(ACCESS_COOKIE, pending, domain="test.local")
    for path in ("/me", "/documents", "/me/sessions"):
        assert (await db_client.get(path)).status_code == 401, path


async def test_the_right_code_starts_the_session(db_client, db_session, staff, outbox):
    await password_step(db_client)
    response = await code_step(db_client, totp_code())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["email"] == "sita@college.edu"
    assert body["two_factor_enabled"] is True and body["two_factor_setup_required"] is False
    assert (await db_client.get("/documents")).status_code == 200
    assert [m.subject for m in outbox] == ["New sign-in to your AskDesk account"]
    [cleared] = [h for h in response.headers.get_list("set-cookie") if h.startswith(PENDING)]
    assert "max-age=0" in cleared.lower()  # the pending cookie is removed


async def test_a_wrong_code_is_refused_with_a_generic_message(db_client, staff):
    await password_step(db_client)
    wrong = f"{(int(totp_code()) + 1) % 1_000_000:06d}"
    response = await code_step(db_client, wrong)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_code"
    assert (await db_client.get("/me")).status_code == 401


async def test_a_code_cannot_be_used_twice(db_client, make_client, staff):
    code = totp_code()
    await password_step(db_client)
    assert (await code_step(db_client, code)).status_code == 200
    thief = make_client()
    await password_step(thief)
    assert (await code_step(thief, code)).status_code == 401  # same code, second time


async def test_a_pending_token_works_once(db_client, staff):
    await password_step(db_client)
    pending = db_client.cookies.get(PENDING)
    assert (await code_step(db_client, totp_code())).status_code == 200
    db_client.cookies.set(PENDING, pending, domain="test.local", path="/auth/2fa")
    replay = await code_step(db_client, totp_code(steps_ahead=1))
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "two_factor_expired"


async def test_an_expired_pending_token_is_refused(db_client, settings, staff):
    expired = create_pending_token(
        settings,
        user_id=staff.id,
        workspace_id=staff.workspace_id,
        session_version=staff.session_version,
        expires_at=utcnow() - dt.timedelta(seconds=1),
    )
    db_client.cookies.set(PENDING, expired, domain="test.local", path="/auth/2fa")
    response = await code_step(db_client, totp_code())
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "two_factor_expired"


async def test_no_pending_token_is_refused(db_client, staff):
    assert (await code_step(db_client, totp_code())).status_code == 401


async def test_a_password_reset_ends_waiting_pending_tokens(db_client, db_session, staff):
    await password_step(db_client)
    staff.session_version += 1  # what a password reset does
    await db_session.flush()
    assert (await code_step(db_client, totp_code())).status_code == 401


async def test_code_attempts_are_rate_limited(db_client, staff):
    await password_step(db_client)
    statuses = [(await code_step(db_client, "000000")).status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]


async def test_wrong_codes_lead_to_the_login_lockout(app, db_client, staff):
    app.state.settings.TWOFA_LIMIT_PER_MINUTE = 100
    app.state.settings.LOGIN_LIMIT_PER_MINUTE = 100
    await password_step(db_client)
    for _ in range(10):
        await code_step(db_client, "000000")
    assert (await code_step(db_client, totp_code())).status_code == 429  # locked, even right
    assert (await password_step(db_client)).status_code == 429


async def test_a_correct_password_does_not_reset_the_failure_count(app, db_client, staff):
    # Otherwise "right password, wrong code" could be repeated without ever locking.
    app.state.settings.TWOFA_LIMIT_PER_MINUTE = 100
    app.state.settings.LOGIN_LIMIT_PER_MINUTE = 100
    for _ in range(10):
        assert (await password_step(db_client)).status_code == 200
        await code_step(db_client, "000000")
    assert (await password_step(db_client)).status_code == 429


async def test_codes_never_reach_the_logs(db_client, staff, caplog):
    caplog.set_level(logging.DEBUG)
    code = totp_code()
    await password_step(db_client)
    await code_step(db_client, code)
    assert code not in caplog.text and TOTP_SECRET not in caplog.text


# --- backup codes ----------------------------------------------------------------------------


async def _staff_with_backup_codes(db_session, staff) -> list[str]:
    codes = await twofactor.replace_backup_codes(db_session, staff)
    await db_session.flush()
    return codes


async def test_a_backup_code_logs_in_once(db_client, db_session, make_client, staff):
    codes = await _staff_with_backup_codes(db_session, staff)
    await password_step(db_client)
    assert (await code_step(db_client, codes[3].upper())).status_code == 200  # any case
    again = make_client()
    await password_step(again)
    assert (await code_step(again, codes[3])).status_code == 401  # used up
    [entry] = await actions(db_session, "backup_code_used")
    assert entry.details == {"left": 9}


async def test_backup_codes_are_stored_hashed(db_session, staff):
    codes = await _staff_with_backup_codes(db_session, staff)
    stored = [r.code_hash for r in (await db_session.execute(select(BackupCode))).scalars()]
    assert len(stored) == 10
    assert all(h.startswith("$argon2id$") for h in stored)
    assert not any(c.replace("-", "") in h or c in h for c in codes for h in stored)


# --- setup (enrolment) and the staff gate ----------------------------------------------------


async def test_staff_without_2fa_must_set_it_up_first(db_client, db_session, settings, ws):
    new_staff = await make_active_user(db_session, ws, role="staff", two_factor=False)
    await log_in(db_client, db_session, settings, new_staff)
    me = (await db_client.get("/me")).json()
    assert me["two_factor_setup_required"] is True
    for method, path in (("GET", "/documents"), ("GET", "/escalations"), ("POST", "/ask")):
        response = await db_client.request(
            method,
            path,
            json={"question": "x?"} if method == "POST" else None,
            headers=csrf(db_client),
        )
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "two_factor_setup_required"
    # The account pages still work.
    assert (await db_client.get("/me/sessions")).status_code == 200
    assert (await db_client.get("/me/2fa")).json() == {
        "enabled": False,
        "required": True,
        "backup_codes_left": 0,
    }


async def test_setup_then_enable_turns_2fa_on(db_client, db_session, settings, ws, caplog):
    caplog.set_level(logging.DEBUG)
    new_staff = await make_active_user(db_session, ws, role="staff", two_factor=False)
    await log_in(db_client, db_session, settings, new_staff)
    setup = await db_client.post("/me/2fa/setup", headers=csrf(db_client))
    assert setup.status_code == 200
    data = setup.json()
    secret = data["secret"]
    assert re.fullmatch(r"[A-Z2-7]{32}", secret)
    assert data["otpauth_uri"].startswith("otpauth://totp/AskDesk:")
    assert f"secret={secret}" in data["otpauth_uri"]
    assert data["qr_svg"].startswith("data:image/svg+xml")
    await db_session.refresh(new_staff)
    assert new_staff.totp_pending_enc and secret not in new_staff.totp_pending_enc
    assert not twofactor.is_enabled(new_staff)  # nothing changes before the first code

    wrong = await db_client.post("/me/2fa/enable", json={"code": "000000"}, headers=csrf(db_client))
    assert wrong.status_code == 400
    ok = await db_client.post(
        "/me/2fa/enable", json={"code": totp_code(secret)}, headers=csrf(db_client)
    )
    assert ok.status_code == 200, ok.text
    codes = ok.json()["backup_codes"]
    assert len(codes) == 10 and all(BACKUP_FORMAT.fullmatch(c) for c in codes)
    assert (await db_client.get("/documents")).status_code == 200  # the gate is open
    assert len(await actions(db_session, "2fa_enabled")) == 1
    assert secret not in caplog.text and not any(c in caplog.text for c in codes)
    # The code used to turn it on can't log in later.
    await db_session.refresh(new_staff)
    assert new_staff.totp_last_step is not None


async def test_setup_twice_or_enable_without_setup_is_409(db_client, db_session, settings, ws):
    member = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, member)
    no_setup = await db_client.post(
        "/me/2fa/enable", json={"code": "123456"}, headers=csrf(db_client)
    )
    assert no_setup.status_code == 409
    staff = await make_active_user(db_session, ws, role="staff")
    await log_in(db_client, db_session, settings, staff)
    assert (await db_client.post("/me/2fa/setup", headers=csrf(db_client))).status_code == 409


async def test_members_may_turn_2fa_on_and_off_with_reauth(db_client, db_session, settings, ws):
    member = await make_active_user(db_session, ws, two_factor=True)
    await log_in(db_client, db_session, settings, member)
    device = (await db_session.execute(select(UserSession))).scalars().one()
    device.reauth_at = utcnow() - dt.timedelta(minutes=6)  # the login was 6 minutes ago
    await db_session.flush()
    stale = await db_client.post("/me/2fa/disable", headers=csrf(db_client))
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"
    await db_client.post(
        "/me/reauth", json={"password": PASSWORD, "code": totp_code()}, headers=csrf(db_client)
    )
    assert (await db_client.post("/me/2fa/disable", headers=csrf(db_client))).status_code == 204
    await db_session.refresh(member)
    assert not twofactor.is_enabled(member) and member.totp_secret_enc is None
    assert len(await actions(db_session, "2fa_disabled")) == 1


async def test_staff_cannot_turn_2fa_off(db_client, db_session, settings, staff):
    await log_in(db_client, db_session, settings, staff)
    response = await db_client.post("/me/2fa/disable", headers=csrf(db_client))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "two_factor_required"


async def test_new_backup_codes_need_reauth_and_replace_the_old(
    db_client, db_session, settings, staff
):
    old = await _staff_with_backup_codes(db_session, staff)
    await log_in(db_client, db_session, settings, staff)
    device = (await db_session.execute(select(UserSession))).scalars().one()
    device.reauth_at = None
    await db_session.flush()
    stale = await db_client.post("/me/2fa/backup-codes", headers=csrf(db_client))
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"
    await db_client.post(
        "/me/reauth", json={"password": PASSWORD, "code": totp_code()}, headers=csrf(db_client)
    )
    fresh = await db_client.post("/me/2fa/backup-codes", headers=csrf(db_client))
    assert fresh.status_code == 200
    new = fresh.json()["backup_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    assert len(await actions(db_session, "backup_codes_regenerated")) == 1
    assert not await twofactor._use_backup_code(db_session, staff, old[0])  # old ones are gone


# --- admin reset and the command line tool ---------------------------------------------------


async def test_admin_resets_another_users_2fa(
    db_client, db_session, make_client, settings, ws, staff
):
    admin = await make_active_user(db_session, ws, role="admin")
    staff_browser = make_client()
    await log_in(staff_browser, db_session, settings, staff)
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.delete(f"/admin/users/{staff.id}/2fa", headers=csrf(db_client))
    assert response.status_code == 204
    await db_session.refresh(staff)
    assert not twofactor.is_enabled(staff)
    assert (await staff_browser.get("/me")).status_code == 401  # their sessions ended
    [entry] = await actions(db_session, "2fa_reset")
    assert entry.actor_user_id == admin.id and entry.target_id == staff.id
    assert entry.details == {"email": "sita@college.edu", "sessions_ended": 1}


async def test_admin_reset_needs_reauth(db_client, db_session, settings, ws, staff):
    admin = await make_active_user(db_session, ws, role="admin")
    await log_in(db_client, db_session, settings, admin)
    for device in (await db_session.execute(select(UserSession))).scalars():
        device.reauth_at = utcnow() - dt.timedelta(minutes=10)
    await db_session.flush()
    response = await db_client.delete(f"/admin/users/{staff.id}/2fa", headers=csrf(db_client))
    assert response.status_code == 403 and response.json()["error"]["code"] == "reauth_required"
    await db_session.refresh(staff)
    assert twofactor.is_enabled(staff)


async def test_admin_cannot_reset_own_or_another_workspaces_2fa(
    db_client, db_session, settings, ws
):
    admin = await make_active_user(db_session, ws, role="admin")
    other_ws = await make_workspace(db_session, slug="ece", email_domain="ece.edu")
    stranger = await make_active_user(db_session, other_ws, role="staff")
    await log_in(db_client, db_session, settings, admin)
    own = await db_client.delete(f"/admin/users/{admin.id}/2fa", headers=csrf(db_client))
    other = await db_client.delete(f"/admin/users/{stranger.id}/2fa", headers=csrf(db_client))
    assert (own.status_code, other.status_code) == (409, 404)


async def test_the_command_line_reset(db_session, settings, ws, staff, capsys):
    await log_in_session(db_session, settings, staff)
    ended = await reset_two_factor(db_session, "cse", "SITA@college.edu")
    assert ended == 1
    await db_session.refresh(staff)
    assert not twofactor.is_enabled(staff)
    [entry] = await actions(db_session, "2fa_reset")
    assert entry.actor_user_id is None and entry.details["by"] == "command line"
    with pytest.raises(ResetError):
        await reset_two_factor(db_session, "cse", "nobody@college.edu")
    with pytest.raises(ResetError):
        await reset_two_factor(db_session, "nope", "sita@college.edu")


async def log_in_session(db_session, settings, user: User) -> None:
    from app.services.authentication.sessions import start_session

    await start_session(db_session, settings, user)
    await db_session.flush()


# --- re-auth (SPEC A14) ----------------------------------------------------------------------


async def _stale(db_session) -> None:
    for device in (await db_session.execute(select(UserSession))).scalars():
        device.reauth_at = utcnow() - dt.timedelta(minutes=5, seconds=1)
    await db_session.flush()


async def test_delete_document_needs_a_recent_password(db_client, db_session, settings, ws, staff):
    doc = await make_document(db_session, ws, status="draft")
    await log_in(db_client, db_session, settings, staff)
    await _stale(db_session)
    stale = await db_client.delete(f"/documents/{doc.id}", headers=csrf(db_client))
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"
    reauth = await db_client.post(
        "/me/reauth", json={"password": PASSWORD, "code": totp_code()}, headers=csrf(db_client)
    )
    assert reauth.status_code == 204
    assert (
        await db_client.delete(f"/documents/{doc.id}", headers=csrf(db_client))
    ).status_code == 204
    [entry] = await actions(db_session, "reauth")
    assert entry.details == {"with": "totp"}


async def test_role_change_needs_a_recent_password(db_client, db_session, settings, ws):
    admin = await make_active_user(db_session, ws, role="admin")
    member = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, admin)
    await _stale(db_session)
    response = await db_client.patch(
        f"/admin/users/{member.id}", json={"role": "staff"}, headers=csrf(db_client)
    )
    assert response.status_code == 403 and response.json()["error"]["code"] == "reauth_required"


@pytest.mark.parametrize(
    "body",
    [
        {"password": "wrong-password-123", "code": "CODE"},  # wrong password
        {"password": PASSWORD},  # staff: the code is required too
        {"password": PASSWORD, "code": "000000"},  # wrong code
    ],
)
async def test_reauth_refusals_are_generic(db_client, db_session, settings, staff, body):
    await log_in(db_client, db_session, settings, staff)
    body = {**body, "code": totp_code()} if body.get("code") == "CODE" else body
    response = await db_client.post("/me/reauth", json=body, headers=csrf(db_client))
    assert response.status_code == 403
    assert response.json()["error"] == {
        "code": "invalid_credentials",
        "message": "The password or code is not correct.",
        "request_id": response.json()["error"]["request_id"],
    }


async def test_reauth_cannot_reuse_the_login_code(db_client, db_session, staff):
    code = totp_code()
    await password_step(db_client)
    await code_step(db_client, code)
    reuse = await db_client.post(
        "/me/reauth", json={"password": PASSWORD, "code": code}, headers=csrf(db_client)
    )
    assert reuse.status_code == 403


async def test_member_reauth_needs_only_the_password(db_client, db_session, settings, ws):
    member = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, member)
    response = await db_client.post(
        "/me/reauth", json={"password": PASSWORD}, headers=csrf(db_client)
    )
    assert response.status_code == 204


async def test_reauth_on_one_device_does_not_unlock_another(
    db_client, db_session, make_client, settings, ws, staff
):
    doc = await make_document(db_session, ws, status="draft")
    other = make_client()
    await log_in(db_client, db_session, settings, staff)
    await log_in(other, db_session, settings, staff)
    await _stale(db_session)
    await db_client.post(
        "/me/reauth", json={"password": PASSWORD, "code": totp_code()}, headers=csrf(db_client)
    )
    response = await other.delete(f"/documents/{doc.id}", headers=csrf(other))
    assert response.status_code == 403 and response.json()["error"]["code"] == "reauth_required"


async def test_turning_2fa_on_needs_reauth_and_does_not_grant_it(
    db_client, db_session, settings, ws
):
    # 9C2 AC1: on a session left open (re-auth expired), someone could add THEIR phone, get
    # "fresh" re-auth from the code and then DELETE /me without the password.
    member = await make_active_user(db_session, ws, two_factor=False)
    await log_in(db_client, db_session, settings, member)
    device = (await db_session.execute(select(UserSession))).scalars().one()
    device.reauth_at = utcnow() - dt.timedelta(minutes=30)
    await db_session.flush()
    for path in ("/me/2fa/setup", "/me/2fa/enable"):
        body = {"code": "123456"} if path.endswith("enable") else None
        stale = await db_client.post(path, json=body, headers=csrf(db_client))
        assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"

    await db_client.post("/me/reauth", json={"password": PASSWORD}, headers=csrf(db_client))
    setup = (await db_client.post("/me/2fa/setup", headers=csrf(db_client))).json()
    import pyotp

    code = pyotp.TOTP(setup["secret"]).now()
    device.reauth_at = utcnow() - dt.timedelta(minutes=4)  # still fresh, but old
    await db_session.flush()
    assert (
        await db_client.post("/me/2fa/enable", json={"code": code}, headers=csrf(db_client))
    ).status_code == 200
    await db_session.refresh(device)
    assert utcnow() - device.reauth_at > dt.timedelta(minutes=3)  # not renewed by enabling


async def test_one_pending_token_cannot_start_two_sessions_even_in_a_race(
    db_client, redis, staff, monkeypatch
):
    # 9C2 AC4: both requests passed the exists() check before either marked the token used
    await password_step(db_client)
    pending = db_client.cookies.get(PENDING)

    async def never_seen(*keys):
        return 0

    monkeypatch.setattr(redis, "exists", never_seen)
    assert (await code_step(db_client, totp_code())).status_code == 200
    db_client.cookies.set(PENDING, pending, domain="test.local", path="/auth/2fa")
    second = await code_step(db_client, totp_code(steps_ahead=1))
    assert (second.status_code, second.json()["error"]["code"]) == (401, "two_factor_expired")


async def test_new_backup_codes_lock_the_user_row(
    db_client, db_session, settings, staff, monkeypatch
):
    # 9C2 AC3: two "new backup codes" at once left 20 valid codes
    from app.services.authentication import twofactor as tf

    locked = []
    real = tf.lock_user

    async def spy(session, user):
        locked.append(user.id)
        return await real(session, user)

    monkeypatch.setattr(tf, "lock_user", spy)
    await log_in(db_client, db_session, settings, staff)
    response = await db_client.post("/me/2fa/backup-codes", headers=csrf(db_client))
    assert response.status_code == 200 and locked == [staff.id]


async def test_turning_2fa_off_locks_the_user_row_too(
    db_client, db_session, settings, ws, monkeypatch
):
    # 9G AC3, the disable path (only "new backup codes" was tested)
    from app.services.authentication import twofactor as tf

    member = await make_active_user(db_session, ws, two_factor=True)
    locked = []
    real = tf.lock_user

    async def spy(session, user):
        locked.append(user.id)
        return await real(session, user)

    monkeypatch.setattr(tf, "lock_user", spy)
    await log_in(db_client, db_session, settings, member)
    response = await db_client.post("/me/2fa/disable", headers=csrf(db_client))
    assert response.status_code == 204, response.text
    assert locked == [member.id]


async def test_a_password_reset_that_lands_during_the_code_check_wins(
    db_client, db_session, staff, monkeypatch
):
    # 9G AC2, the race in 2FA verify: the pending login passed the first version check, then
    # a password reset (new session_version) committed while verify waited for the row lock
    from sqlalchemy import update

    from app.services.authentication import twofactor as tf

    assert (await password_step(db_client)).status_code == 200
    real = tf.lock_user

    async def reset_meanwhile(session, user):
        await session.execute(
            update(User).where(User.id == user.id)
            .values(session_version=User.session_version + 1)
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        return await real(session, user)

    monkeypatch.setattr(tf, "lock_user", reset_meanwhile)
    response = await code_step(db_client, totp_code())
    assert (response.status_code, response.json()["error"]["code"]) == (401, "two_factor_expired")


async def test_backup_code_hashing_runs_off_the_event_loop(db_session, staff, monkeypatch):
    # 9G Q5 gap: Argon2 for backup codes ran inside async routes and blocked every request;
    # it now goes through the same thread + semaphore as passwords
    from app.services.authentication import twofactor as tf

    def blocking(*_a, **_kw):
        raise AssertionError("Argon2 called on the event loop")

    calls = {"hash": 0, "verify": 0}
    real_hash, real_verify = tf.hash_password_async, tf.verify_password_async

    async def hash_async(password):
        calls["hash"] += 1
        return await real_hash(password)

    async def verify_async(password_hash, password):
        calls["verify"] += 1
        return await real_verify(password_hash, password)

    monkeypatch.setattr(tf, "hash_password", blocking, raising=False)
    monkeypatch.setattr(tf, "verify_password", blocking, raising=False)
    monkeypatch.setattr(tf, "hash_password_async", hash_async)
    monkeypatch.setattr(tf, "verify_password_async", verify_async)
    codes = await tf.replace_backup_codes(db_session, staff)
    await db_session.flush()
    assert calls["hash"] == 10
    assert await tf._use_backup_code(db_session, staff, codes[0])
    assert calls["verify"] >= 1
