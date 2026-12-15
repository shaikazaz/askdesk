"""Redis rate limits and login lockout (SPEC A6, A8).

- Fixed-window counters: INCR a key named after the window; the key expires with it.
- Lockout counts failed logins per workspace + email, whether or not the account exists,
  so a lockout never reveals which emails are registered.
Keys hold hashes, not raw emails, so Redis never stores personal data in clear text.
"""

import hashlib
import time

from fastapi import Request
from redis.asyncio import Redis

from app.core.errors import AppError

TOO_MANY = "Too many requests. Please wait a moment and try again."
LOCKED = "Too many failed attempts. Please try again later."


def client_ip(request: Request) -> str:
    """The caller's IP. Behind Caddy this will come from a trusted proxy header (SPEC J1)."""
    return request.client.host if request.client else "unknown"


def _key_part(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


async def hit(redis: Redis, name: str, ident: str, limit: int, window_seconds: int) -> None:
    """Count one request; raise 429 with Retry-After once `limit` is passed in the window."""
    window = int(time.time() // window_seconds)
    key = f"rl:{name}:{_key_part(ident)}:{window}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        count, _ = await pipe.execute()
    if count > limit:
        retry_after = window_seconds - int(time.time()) % window_seconds
        raise RateLimited(retry_after)


class RateLimited(AppError):
    def __init__(self, retry_after: int, message: str = TOO_MANY) -> None:
        self.retry_after = max(1, retry_after)
        super().__init__(
            429, "rate_limited", message, headers={"Retry-After": str(self.retry_after)}
        )


def _fail_key(workspace_id: str, email: str) -> str:
    return f"lock:fails:{_key_part(workspace_id, email)}"


def _lock_key(workspace_id: str, email: str) -> str:
    return f"lock:until:{_key_part(workspace_id, email)}"


async def ensure_not_locked(redis: Redis, workspace_id: str, email: str) -> None:
    ttl = await redis.ttl(_lock_key(workspace_id, email))
    if ttl and ttl > 0:
        raise RateLimited(ttl, LOCKED)


async def record_login_failure(
    redis: Redis, workspace_id: str, email: str, max_failures: int, lock_seconds: int
) -> None:
    """Count a failed login. The count is forgotten after `lock_seconds` with no failures."""
    fail_key = _fail_key(workspace_id, email)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(fail_key)
        pipe.expire(fail_key, lock_seconds)
        count, _ = await pipe.execute()
    if count >= max_failures:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.set(_lock_key(workspace_id, email), "1", ex=lock_seconds)
            pipe.delete(fail_key)
            await pipe.execute()


async def clear_login_failures(redis: Redis, workspace_id: str, email: str) -> None:
    await redis.delete(_fail_key(workspace_id, email), _lock_key(workspace_id, email))
