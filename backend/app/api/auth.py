"""Accounts: signup, email verification, login, refresh, logout, password reset, guest
sessions and GET /me (SPEC A2, A3, A5, A6, A8).

Error messages are generic on purpose: no answer tells a caller whether an email has an
account (no user enumeration).
"""

import asyncio
import datetime as dt
import time
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUserDep, RedisDep, SessionDep, SettingsDep
from app.core import ratelimit
from app.core.config import Settings, get_settings
from app.core.errors import AppError, current_request_id, error_response
from app.core.security import (
    create_pending_token,
    decode_pending_token,
    email_domain,
    hash_password_async,
    is_valid_email,
    needs_rehash,
    normalize_email,
    password_problem,
    pending_void_key,
    utcnow,
    verify_password_async,
)
from app.models import User, Workspace
from app.services import audit, mail
from app.services.authentication import twofactor
from app.services.authentication.accounts import (
    RESET_PASSWORD,
    VERIFY_EMAIL,
    consume_email_token,
    issue_email_token,
    user_by_email,
    workspace_by_slug,
)
from app.services.authentication.sessions import (
    REFRESH_COOKIE,
    LoginRaced,
    RefreshRejected,
    clear_session_cookies,
    end_all_sessions,
    ensure_device_id,
    guest_expires_at,
    revoke_by_token,
    rotate_session,
    set_session_cookies,
    start_session,
)
from app.services.authentication.useragent import describe, device_label
from app.services.documents import profiles
from app.services.rag.preprocessing.pii import compile_roll_pattern

router = APIRouter(tags=["auth"])

SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{1,39}$"
Slug = Annotated[str, Path(pattern=SLUG_PATTERN)]
MailerDep = Annotated[mail.Mailer, Depends(mail.get_mailer)]

BAD_LOGIN = "Email or password is incorrect."
NOT_VERIFIED = "Please confirm your email first. Check your inbox for the link."
CHECK_EMAIL = "If this email can be used, we have sent a link to it. Check your inbox."


class SignupIn(BaseModel):
    """9C Q6: only the email. The password is chosen on the verify-email page, by whoever
    can read that inbox (a stranger can no longer pre-set it)."""

    email: str = Field(max_length=320)


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class TokenIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class VerifyEmailIn(TokenIn):
    password: str = Field(max_length=1024, description="The new account's password (SPEC A15).")


class ResetRequestIn(BaseModel):
    email: str = Field(max_length=320)


class ResetConfirmIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    password: str = Field(max_length=1024)


class AcceptedOut(BaseModel):
    status: Literal["accepted"] = "accepted"
    message: str


class VerifiedOut(BaseModel):
    status: Literal["verified"] = "verified"


class ProfileOptionsOut(BaseModel):
    """9E E1: the programmes, years and levels this college uses (set by an admin)."""

    programmes: list[str]
    years: list[int]
    levels: list[Literal["UG", "PG"]]


class WorkspaceOut(BaseModel):
    slug: str
    name: str
    is_demo: bool
    example_questions: list[str] = Field(
        default_factory=list, description="Shown as tappable examples on the chat page (K1)."
    )
    roll_number_pattern: str | None = Field(
        default=None,
        description="The workspace's roll-number regex (SPEC B7), so the chat can warn before "
        "a question with personal information is sent (SPEC I4). Only valid patterns.",
    )
    profile_options: ProfileOptionsOut | None = None
    demo_today: dt.date | None = Field(
        default=None, description="9F: the demo's fixed date (shown in its banner); None elsewhere"
    )


MAX_EXAMPLE_QUESTIONS = 8  # 9E E4: one Try-these button per feature


def example_questions(workspace: Workspace) -> list[str]:
    """From workspaces.settings["example_questions"] (set by the demo seed); bad values
    are skipped, so a hand-edited setting can never break /me."""
    raw = (workspace.settings or {}).get("example_questions")
    if not isinstance(raw, list):
        return []
    found = [q.strip() for q in raw if isinstance(q, str) and q.strip()]
    return [q[:200] for q in found][:MAX_EXAMPLE_QUESTIONS]


class ProfileOut(BaseModel):
    """9E E1: the student's branch, year and level (all optional); asked = the chat asked once."""

    programme: str | None = None
    year: int | None = None
    level: Literal["UG", "PG"] | None = None
    asked: bool = False


class ProfileIn(BaseModel):
    """Only the fields sent change; null clears one. Sending {} just records "asked" (Skip)."""

    programme: str | None = Field(default=None, max_length=30)
    year: StrictInt | None = None
    level: str | None = Field(default=None, max_length=5)


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Literal["member", "staff", "admin"]
    is_guest: bool
    workspace: WorkspaceOut
    guest_expires_at: dt.datetime | None = None
    two_factor_enabled: bool = False
    two_factor_setup_required: bool = Field(
        default=False,
        description="Staff or admin without 2FA: only the account pages work until it is set up.",
    )
    profile: ProfileOut = Field(default_factory=ProfileOut)


class TwoFactorRequiredOut(BaseModel):
    """The password was right; now the 2FA code (POST /auth/2fa/verify) within 5 minutes."""

    two_factor_required: Literal[True] = True


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=20, description="6-digit code or a backup code.")


def roll_number_pattern(workspace: Workspace) -> str | None:
    raw = (workspace.settings or {}).get("roll_number_pattern")
    return raw if compile_roll_pattern(raw) is not None else None


def me_out(user: User, workspace: Workspace, guest_expires_at: dt.datetime | None) -> MeOut:
    return MeOut(
        id=user.id,
        email=user.email,
        role=user.role,  # type: ignore[arg-type]
        is_guest=user.is_guest,
        workspace=WorkspaceOut(
            slug=workspace.slug,
            name=workspace.name,
            is_demo=workspace.is_demo,
            example_questions=example_questions(workspace),
            roll_number_pattern=roll_number_pattern(workspace),
            profile_options=_options_out(workspace),
            demo_today=get_settings().DEMO_TODAY if workspace.is_demo else None,
        ),
        guest_expires_at=guest_expires_at,
        two_factor_enabled=twofactor.is_enabled(user),
        two_factor_setup_required=twofactor.setup_required(user),
        profile=_profile_out(user),
    )


def _options_out(workspace: Workspace) -> ProfileOptionsOut:
    opts = profiles.options_of(workspace.settings)
    return ProfileOptionsOut(programmes=opts.programmes, years=opts.years, levels=opts.levels)  # type: ignore[arg-type]


def _profile_out(user: User) -> ProfileOut:
    p = profiles.profile_of(user.profile)
    return ProfileOut(programme=p.programme, year=p.year, level=p.level, asked=p.asked)  # type: ignore[arg-type]


def _guest_end(settings: Settings, user: User) -> dt.datetime | None:
    return guest_expires_at(settings, user) if user.is_guest else None


def _check_password(
    password: str, *, email: str | None = None, workspace_slug: str | None = None
) -> None:
    problem = password_problem(password, email=email, workspace_slug=workspace_slug)
    if problem:
        raise AppError(422, "validation_error", problem)


class PublicWorkspaceOut(BaseModel):
    """What the sign-up page may show before login (ST12): the sign-up error already names
    the email domain, so nothing here is secret."""

    slug: str
    name: str
    email_domain: str | None
    signup_open: bool


@router.get("/w/{slug}/public", response_model=PublicWorkspaceOut)
async def public_workspace(slug: Slug, session: SessionDep) -> PublicWorkspaceOut:
    """Name and sign-up email domain of a workspace (no login)."""
    ws = await workspace_by_slug(session, slug)
    return PublicWorkspaceOut(
        slug=ws.slug,
        name=ws.name,
        email_domain=ws.email_domain,
        signup_open=bool(ws.email_domain) and not ws.is_demo,
    )


@router.post(
    "/w/{slug}/auth/signup", status_code=status.HTTP_202_ACCEPTED, response_model=AcceptedOut
)
async def signup(
    slug: Slug,
    body: SignupIn,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    mailer: MailerDep,
) -> AcceptedOut:
    """Create an inactive account (no password yet) and email a verification link; the
    password is set on the verify page (9C Q6). Sending again = "Resend the link". Always
    202 for a valid request, whether or not the email already has an account."""
    started = time.perf_counter()
    await ratelimit.hit(
        redis, "signup", ratelimit.client_ip(request), settings.SIGNUP_LIMIT_PER_MINUTE, 60
    )
    ws = await workspace_by_slug(session, slug)
    if not ws.email_domain or ws.is_demo:
        raise AppError(403, "signup_closed", "Sign-up is not open for this workspace.")
    email = normalize_email(body.email)
    if not is_valid_email(email):
        raise AppError(422, "validation_error", "Enter a valid email address.")
    if email_domain(email) != ws.email_domain.lower():
        raise AppError(
            422, "validation_error", f"Use your @{ws.email_domain} email address to sign up."
        )
    user = await user_by_email(session, ws, email, for_update=True)
    lifetime = dt.timedelta(hours=settings.VERIFY_TOKEN_HOURS)
    if user is None:
        user = User(workspace_id=ws.id, email=email, password_hash=None, role="member")
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:  # the same email signed up at the same moment
            await session.rollback()
            await _same_time(started, settings)
            return AcceptedOut(message=CHECK_EMAIL)
        token = await issue_email_token(session, user, VERIFY_EMAIL, lifetime)
        message = mail.verify_email_message(settings, email, ws.name, token)
    elif not user.is_active and not user.is_guest and user.email_verified_at is None:
        # Not verified yet: a new link (older links stop working). The password is NOT
        # touched: only the person who opens the link chooses it (9C Q6).
        token = await issue_email_token(session, user, VERIFY_EMAIL, lifetime)
        message = mail.verify_email_message(settings, email, ws.name, token)
    else:
        message = mail.already_registered_message(settings, email, ws.name)
    await session.commit()
    if await ratelimit.may_send_email(redis, settings, str(ws.id), email):  # 9C Q4
        await mailer.send(message)
    await _same_time(started, settings)
    return AcceptedOut(message=CHECK_EMAIL)


@router.post("/auth/verify-email", response_model=VerifiedOut)
async def verify_email(body: VerifyEmailIn, session: SessionDep) -> VerifiedOut:
    """Choose the password and activate the account behind a verification link (single
    use, 24 hours; 9C Q6). A refused password leaves the link usable."""
    _check_password(body.password)  # length and the common list, before the token is read
    user = await consume_email_token(session, body.token, VERIFY_EMAIL)
    ws = await session.get(Workspace, user.workspace_id)
    problem = password_problem(
        body.password, email=user.email, workspace_slug=ws.slug if ws else None
    )
    if problem:
        await session.rollback()  # the link is not used up: try again with a better password
        raise AppError(422, "validation_error", problem)
    user.password_hash = await hash_password_async(body.password)
    user.is_active = True
    user.email_verified_at = user.email_verified_at or utcnow()
    await session.commit()
    return VerifiedOut()


@router.post("/w/{slug}/auth/login", response_model=MeOut | TwoFactorRequiredOut)
async def login(
    slug: Slug,
    body: LoginIn,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    mailer: MailerDep,
) -> MeOut | TwoFactorRequiredOut:
    """Check the password and start a session (access + refresh + CSRF cookies).
    With 2FA on, a correct password gives only a 5-minute "2FA pending" cookie (not a
    session): the code goes to POST /auth/2fa/verify (SPEC A10)."""
    email = normalize_email(body.email)
    ip = ratelimit.client_ip(request)
    # 9C Q5: per IP whatever the email (changing the email no longer skips the limit) ...
    await ratelimit.hit(redis, "login-ip", ip, settings.LOGIN_IP_LIMIT_PER_MINUTE, 60)
    # ... and per IP + email, as before.
    await ratelimit.hit(redis, "login", f"{ip}|{slug}|{email}", settings.LOGIN_LIMIT_PER_MINUTE, 60)
    ws = await workspace_by_slug(session, slug)
    ws_key = str(ws.id)
    await ratelimit.ensure_not_locked(redis, ws_key, email, ip)

    user = await user_by_email(session, ws, email)
    ok = await verify_password_async(user.password_hash if user else None, body.password)
    if not ok or user is None or user.is_guest:
        await ratelimit.login_failed(redis, settings, ws_key, email, ip)
        raise AppError(401, "invalid_credentials", BAD_LOGIN)
    if not user.is_active:
        # Only shown with the right password, so it reveals nothing to a stranger.
        raise AppError(403, "email_not_verified", NOT_VERIFIED)

    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = await hash_password_async(body.password)
    if twofactor.is_enabled(user):
        # The failure count is NOT cleared yet: wrong codes count toward the same lockout,
        # so a known password does not open unlimited code guessing.
        await session.commit()
        expires = utcnow() + dt.timedelta(minutes=settings.TWOFA_PENDING_MINUTES)
        pending = create_pending_token(
            settings,
            user_id=user.id,
            workspace_id=ws.id,
            session_version=user.session_version,
            expires_at=expires,
        )
        response.set_cookie(
            PENDING_COOKIE,
            pending,
            max_age=settings.TWOFA_PENDING_MINUTES * 60,
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite="lax",
            path=_pending_path(settings),
        )
        return TwoFactorRequiredOut()
    await ratelimit.clear_login_failures(redis, ws_key, email, ip)
    return await finish_login(request, response, session, settings, mailer, user, ws)


async def _same_time(started: float, settings: Settings) -> None:
    """9C2 AC5: pad the answer to EMAIL_RESPONSE_FLOOR_MS."""
    wait = settings.EMAIL_RESPONSE_FLOOR_MS / 1000 - (time.perf_counter() - started)
    if wait > 0:
        await asyncio.sleep(wait)


PENDING_COOKIE = "twofa_pending"

BAD_CODE = "The code is not correct. Try again, or use a backup code."
PENDING_EXPIRED = "Your sign-in took too long. Please log in again."


def _pending_path(settings: Settings) -> str:
    return f"{settings.API_PATH_PREFIX.rstrip('/')}/auth/2fa"


@router.post("/auth/2fa/verify", response_model=MeOut)
async def verify_two_factor(
    body: CodeIn,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    mailer: MailerDep,
) -> MeOut:
    """Second login step: the 2FA pending cookie + a TOTP code or an unused backup code.
    Rate-limited; failures count toward the login lockout (SPEC A6, A10). Generic errors."""
    claims = decode_pending_token(settings, request.cookies.get(PENDING_COOKIE) or "")
    if claims is None:
        raise AppError(401, "two_factor_expired", PENDING_EXPIRED)
    ip = ratelimit.client_ip(request)
    await ratelimit.hit(redis, "2fa", f"{ip}|{claims.user_id}", settings.TWOFA_LIMIT_PER_MINUTE, 60)
    user = await session.get(User, claims.user_id, populate_existing=True)
    ws = await session.get(Workspace, claims.workspace_id)
    if (
        user is None
        or ws is None
        or user.workspace_id != ws.id
        or not user.is_active
        or user.session_version != claims.session_version
        or not twofactor.is_enabled(user)
        or await redis.exists(f"2fa:used:{claims.jti}")
        or claims.issued_at < float(await redis.get(pending_void_key(user.id)) or 0)
    ):
        raise AppError(401, "two_factor_expired", PENDING_EXPIRED)
    ws_key, email = str(ws.id), user.email
    await ratelimit.ensure_not_locked(redis, ws_key, email, ip)
    user = await twofactor.lock_user(session, user)
    if user.session_version != claims.session_version:  # 9C2 AC2: a reset won the race
        await session.rollback()
        raise AppError(401, "two_factor_expired", PENDING_EXPIRED)
    method = await twofactor.check_second_factor(session, settings, user, body.code)
    if method is None:
        await session.rollback()  # expires `user`: use the email read above
        await ratelimit.login_failed(redis, settings, ws_key, email, ip)
        raise AppError(401, "invalid_code", BAD_CODE)
    # The pending token works once: a second verify with it is refused. 9C2 AC4: SET NX
    # after the code check, so two requests with one token can't both pass the exists()
    # check above and start two sessions.
    first_use = await redis.set(
        f"2fa:used:{claims.jti}", "1", ex=settings.TWOFA_PENDING_MINUTES * 60 + 60, nx=True
    )
    if not first_use:
        await session.rollback()
        raise AppError(401, "two_factor_expired", PENDING_EXPIRED)
    if method == twofactor.BACKUP:
        audit.record(
            session,
            workspace_id=ws.id,
            actor_user_id=user.id,
            action="backup_code_used",
            target_type="user",
            target_id=user.id,
            details={"left": await twofactor.backup_codes_left(session, user.id)},
        )
    await ratelimit.clear_login_failures(redis, ws_key, user.email, ip)
    response.delete_cookie(
        PENDING_COOKIE,
        path=_pending_path(settings),
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
    )
    return await finish_login(request, response, session, settings, mailer, user, ws)


async def finish_login(
    request: Request,
    response: Response,
    session: AsyncSession,
    settings: Settings,
    mailer: mail.Mailer,
    user: User,
    ws: Workspace,
) -> MeOut:
    """Start the session once every check passed (password, and the 2FA code if on):
    device cookie, session cookies, and the new-login email (SPEC A11, A13)."""
    device_id = ensure_device_id(request, response, settings)
    try:
        issued = await start_session(
            session,
            settings,
            user,
            device_id=device_id,
            user_agent=request.headers.get("user-agent"),
        )
    except LoginRaced:  # 9C2 AC2: the password was reset in the meantime
        await session.rollback()
        raise AppError(401, "invalid_credentials", BAD_LOGIN) from None
    user.last_login_at = utcnow()
    await session.commit()
    set_session_cookies(response, settings, issued)
    if issued.new_device or issued.ended:
        browser, system = describe(request.headers.get("user-agent"))
        await mailer.send(
            mail.new_login_message(
                settings,
                user.email,
                workspace_name=ws.name,
                workspace_slug=ws.slug,
                when=user.last_login_at,
                device=device_label(browser, system),
                new_device=issued.new_device,
                ended=[(device_label(e.browser, e.os), e.created_at) for e in issued.ended],
            )
        )
    return me_out(user, ws, None)


@router.post("/auth/refresh", response_model=MeOut)
async def refresh(
    request: Request, response: Response, session: SessionDep, settings: SettingsDep
) -> MeOut | JSONResponse:
    """Swap the refresh cookie for new cookies. A reused refresh token revokes its family."""
    token = request.cookies.get(REFRESH_COOKIE)
    try:
        if not token:
            raise RefreshRejected
        user, issued = await rotate_session(session, settings, token)
    except RefreshRejected:
        failed = error_response(
            401, "unauthorized", "Please log in again.", current_request_id(request)
        )
        clear_session_cookies(failed, settings)
        return failed
    ws = await session.get(Workspace, user.workspace_id)
    await session.commit()
    set_session_cookies(response, settings, issued)
    assert ws is not None  # noqa: S101  # users.workspace_id is a NOT NULL foreign key
    return me_out(user, ws, _guest_end(settings, user))


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, session: SessionDep, settings: SettingsDep) -> Response:
    """End this session (its refresh-token family) and clear the cookies. Safe to repeat."""
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        await revoke_by_token(session, token)
        await session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response


@router.post(
    "/w/{slug}/auth/password-reset",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedOut,
)
async def request_password_reset(
    slug: Slug,
    body: ResetRequestIn,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    mailer: MailerDep,
) -> AcceptedOut:
    """Email a reset link (single use, 30 minutes) if the account exists. Always 202."""
    started = time.perf_counter()
    await ratelimit.hit(
        redis, "reset", ratelimit.client_ip(request), settings.RESET_LIMIT_PER_MINUTE, 60
    )
    ws = await workspace_by_slug(session, slug)
    email = normalize_email(body.email)
    user = await user_by_email(session, ws, email) if is_valid_email(email) else None
    if user is not None and user.is_active and not user.is_guest:
        lifetime = dt.timedelta(minutes=settings.RESET_TOKEN_MINUTES)
        if await ratelimit.may_send_email(redis, settings, str(ws.id), email):  # 9C Q4
            token = await issue_email_token(session, user, RESET_PASSWORD, lifetime)
            await session.commit()
            await mailer.send(mail.reset_password_message(settings, email, token))
    await _same_time(started, settings)
    return AcceptedOut(message=CHECK_EMAIL)


@router.post("/auth/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_password_reset(
    body: ResetConfirmIn,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> Response:
    """Set a new password and log out every session of this account."""
    _check_password(body.password)  # length and the common list, before the token is read
    user = await consume_email_token(session, body.token, RESET_PASSWORD)
    ws = await session.get(Workspace, user.workspace_id)
    problem = password_problem(
        body.password, email=user.email, workspace_slug=ws.slug if ws else None
    )
    if problem:
        await session.rollback()  # the link is not used up: try again with a better password
        raise AppError(422, "validation_error", problem)
    user.password_hash = await hash_password_async(body.password)
    await end_all_sessions(session, user)
    await session.commit()
    # The owner's recovery: also lifts the email-wide lock (9C Q8).
    await ratelimit.clear_login_failures(
        redis, str(user.workspace_id), user.email, ratelimit.client_ip(request), everywhere=True
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response, settings)
    return response


@router.post("/auth/guest", status_code=status.HTTP_201_CREATED, response_model=MeOut)
async def start_guest_session(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> MeOut:
    """One click: a 2-hour guest session in the public demo workspace (ask only)."""
    await ratelimit.hit(
        redis, "guest", ratelimit.client_ip(request), settings.GUEST_SESSIONS_PER_IP_PER_HOUR, 3600
    )
    ws = (
        await session.execute(
            select(Workspace).where(
                Workspace.slug == settings.DEMO_WORKSPACE_SLUG, Workspace.is_demo.is_(True)
            )
        )
    ).scalar_one_or_none()
    if ws is None:
        raise AppError(404, "not_found", "The demo is not available right now.")
    now = utcnow()
    guest = User(
        workspace_id=ws.id,
        email=f"guest-{uuid.uuid4().hex}@guest.invalid",  # .invalid can never be a real address
        password_hash=None,  # guests can never log in with a password
        role="member",
        is_active=True,
        is_guest=True,
        created_at=now,  # set here: the guest session length is counted from it
    )
    session.add(guest)
    await session.flush()
    issued = await start_session(session, settings, guest)
    await session.commit()
    set_session_cookies(response, settings, issued)
    return me_out(guest, ws, _guest_end(settings, guest))


@router.get("/me", response_model=MeOut)
async def me(current: CurrentUserDep) -> MeOut:
    """The logged-in user (or guest) and their workspace."""
    return me_out(current.user, current.workspace, current.guest_expires_at)


@router.patch("/me/profile", response_model=MeOut)
async def update_profile(body: ProfileIn, current: CurrentUserDep, session: SessionDep) -> MeOut:
    """9E E1: set the branch, year and level (two taps in the chat, or the account page).
    Guests may set one for their demo session. Values must be in the college's lists."""
    options = profiles.options_of(current.workspace.settings)
    sent = {k: getattr(body, k) for k in body.model_fields_set}
    try:
        changes = profiles.check_profile(sent, options)
    except ValueError as exc:
        raise AppError(422, "validation_error", str(exc)) from None
    user = await session.get(User, current.user.id, with_for_update=True, populate_existing=True)
    if user is None:
        raise AppError(401, "unauthorized", "Please log in.")
    user.profile = {**(user.profile or {}), **changes, "asked": True}
    await session.commit()
    return me_out(user, current.workspace, current.guest_expires_at)
