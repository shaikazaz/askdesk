"""Redis rate limits and login lockout (SPEC A6, A8, E5).

- Fixed-window counters: INCR a key named after the window; the key expires with it.
- Lockout counts failed logins per workspace + email + IP, whether or not the account
  exists, so a lockout never reveals which emails are registered. A stranger who types the
  admin's email wrong 10 times locks only THEIR IP out (9C Q8). Many IPs together lock the
  email itself after EMAIL_LOCKOUT_FAILURES failures in an hour (a password-spraying botnet);
  the owner can still recover with a password reset or reset_2fa.
- IPv6 addresses are counted by their /64 network (9C Q11): one home connection gets a whole
  /64, so counting single addresses would let one attacker look like millions of users.
Keys hold hashes, not raw emails, so Redis never stores personal data in clear text.
"""

import datetime as dt
import hashlib
import ipaddress
import math
import time
from zoneinfo import ZoneInfo

from fastapi import Request
from redis.asyncio import Redis

from app.core.errors import AppError

TOO_MANY = "Too many requests. Please wait a moment and try again."
LOCKED = "Too many failed attempts. Please try again later."
KOLKATA = ZoneInfo("Asia/Kolkata")


def wait_message(seconds: int) -> str:
    """Says how long the wait is when it is more than a minute."""
    if seconds <= 60:
        return TOO_MANY
    return f"Too many requests. Please try again in about {math.ceil(seconds / 60)} minutes."


def client_ip(request: Request) -> str:
    """The caller's IP for rate limits: an IPv6 address becomes its /64 network (9C Q11).
    Behind Caddy this will come from a trusted proxy header (SPEC J1)."""
    return limit_ip(request.client.host if request.client else "unknown")


def limit_ip(host: str) -> str:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _clock() -> float:
    """Seconds since the epoch. Tests pin it so a fixed one-minute window can't roll over
    in the middle of a test."""
    return time.time()


def _key_part(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


async def hit(redis: Redis, name: str, ident: str, limit: int, window_seconds: int) -> None:
    """Count one request; raise 429 with Retry-After once `limit` is passed in the window."""
    now = _clock()
    window = int(now // window_seconds)
    key = f"rl:{name}:{_key_part(ident)}:{window}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        count, _ = await pipe.execute()
    if count > limit:
        retry_after = window_seconds - int(now) % window_seconds
        raise RateLimited(retry_after, wait_message(retry_after))


class RateLimited(AppError):
    def __init__(self, retry_after: int, message: str = TOO_MANY) -> None:
        self.retry_after = max(1, retry_after)
        super().__init__(
            429, "rate_limited", message, headers={"Retry-After": str(self.retry_after)}
        )


def _fail_key(workspace_id: str, email: str, ip: str) -> str:
    return f"lock:fails:{_key_part(workspace_id, email, ip)}"


def _lock_key(workspace_id: str, email: str, ip: str) -> str:
    return f"lock:until:{_key_part(workspace_id, email, ip)}"


def _email_fail_key(workspace_id: str, email: str) -> str:
    return f"lock:email-fails:{_key_part(workspace_id, email)}"


def _email_lock_key(workspace_id: str, email: str) -> str:
    return f"lock:email-until:{_key_part(workspace_id, email)}"


EMAIL_FAIL_WINDOW = 3600  # the per-email count is kept for an hour


async def ensure_not_locked(redis: Redis, workspace_id: str, email: str, ip: str) -> None:
    for key in (_lock_key(workspace_id, email, ip), _email_lock_key(workspace_id, email)):
        ttl = await redis.ttl(key)
        if ttl and ttl > 0:
            raise RateLimited(ttl, LOCKED)


async def record_login_failure(
    redis: Redis,
    workspace_id: str,
    email: str,
    max_failures: int,
    lock_seconds: int,
    *,
    ip: str,
    email_max_failures: int = 50,
) -> None:
    """Count a failed login for this email + IP (forgotten after `lock_seconds` without
    failures) and for the email alone (an hour)."""
    fail_key = _fail_key(workspace_id, email, ip)
    email_key = _email_fail_key(workspace_id, email)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(fail_key)
        pipe.expire(fail_key, lock_seconds)
        pipe.incr(email_key)
        pipe.expire(email_key, EMAIL_FAIL_WINDOW, nx=True)
        count, _, email_count, _ = await pipe.execute()
    if count >= max_failures:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.set(_lock_key(workspace_id, email, ip), "1", ex=lock_seconds)
            pipe.delete(fail_key)
            await pipe.execute()
    if email_count >= email_max_failures:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.set(_email_lock_key(workspace_id, email), "1", ex=lock_seconds)
            pipe.delete(email_key)
            await pipe.execute()


async def login_failed(redis: Redis, settings, ws_key: str, email: str, ip: str) -> None:
    """record_login_failure with the configured limits."""
    await record_login_failure(
        redis,
        ws_key,
        email,
        settings.LOCKOUT_FAILURES,
        settings.LOCKOUT_MINUTES * 60,
        ip=ip,
        email_max_failures=settings.EMAIL_LOCKOUT_FAILURES,
    )


async def clear_login_failures(
    redis: Redis, workspace_id: str, email: str, ip: str, *, everywhere: bool = False
) -> None:
    """After a success from this IP. everywhere=True (password reset, the owner's recovery)
    also lifts the email-wide lock."""
    keys = [_fail_key(workspace_id, email, ip), _lock_key(workspace_id, email, ip)]
    if everywhere:
        keys += [_email_fail_key(workspace_id, email), _email_lock_key(workspace_id, email)]
    await redis.delete(*keys)


# --- daily limits (SPEC E5): days start at midnight Asia/Kolkata -----------------------------

DAILY_LIMIT_REACHED = "You have reached today's question limit. Please come back tomorrow."


def kolkata_day(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.UTC)
    return now.astimezone(KOLKATA).date().isoformat()


def seconds_until_kolkata_midnight(now: dt.datetime | None = None) -> int:
    now = (now or dt.datetime.now(dt.UTC)).astimezone(KOLKATA)
    midnight = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), KOLKATA)
    return max(1, int((midnight - now).total_seconds()))


def _daily_key(name: str, ident: str, now: dt.datetime | None) -> str:
    return f"rl:{name}:{_key_part(ident)}:{kolkata_day(now)}"


async def add_daily(redis: Redis, name: str, ident: str, *, now: dt.datetime | None = None) -> int:
    """Add one to today's counter and return the new count."""
    key = _daily_key(name, ident, now)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, 2 * 86400)
        count, _ = await pipe.execute()
    return count


async def undo_daily(
    redis: Redis, name: str, ident: str, *, now: dt.datetime | None = None
) -> None:
    """Take back one add_daily (a call that was refused after counting)."""
    await redis.decr(_daily_key(name, ident, now))


async def daily_count(
    redis: Redis, name: str, ident: str, *, now: dt.datetime | None = None
) -> int:
    return int(await redis.get(_daily_key(name, ident, now)) or 0)


async def hit_daily(
    redis: Redis, name: str, ident: str, limit: int, *, now: dt.datetime | None = None
) -> None:
    """Count one request today; raise 429 (Retry-After = until midnight IST) past `limit`."""
    if await add_daily(redis, name, ident, now=now) > limit:
        raise RateLimited(seconds_until_kolkata_midnight(now), DAILY_LIMIT_REACHED)


# --- emails anyone can trigger (9C Q4) -------------------------------------------------------


async def may_send_email(redis: Redis, settings, workspace_id: str, email: str) -> bool:
    """1 email per address per EMAIL_PER_ADDRESS_MINUTES (sign-up, resend, reset) and
    EMAIL_DAILY_CAP a day in total (Gmail allows ~500). False = don't send; the caller still
    answers 202, so the limit reveals nothing."""
    from app.core.logging import get_logger

    if settings.EMAIL_PER_ADDRESS_MINUTES > 0:
        key = f"mail:addr:{_key_part(workspace_id, email)}"
        if not await redis.set(key, "1", ex=settings.EMAIL_PER_ADDRESS_MINUTES * 60, nx=True):
            get_logger("app.mail").info("email_skipped", reason="per_address")
            return False
    if await add_daily(redis, "email-all", "all") > settings.EMAIL_DAILY_CAP:
        get_logger("app.mail").warning("email_skipped", reason="daily_cap")
        return False
    return True
