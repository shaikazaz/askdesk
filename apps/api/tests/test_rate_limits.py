"""SPEC A6: login 5/min per IP+email; signup and reset 3/min per IP; 15-minute lockout
after 10 failures; generic errors."""

import pytest

from app.core import ratelimit
from tests.auth_helpers import PASSWORD, make_active_user
from tests.factories import make_workspace


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", email_domain="college.edu")


@pytest.fixture
async def user(db_session, ws):
    return await make_active_user(db_session, ws, email="ravi@college.edu")


async def login(client, email="ravi@college.edu", password="wrong-password-0"):
    return await client.post("/w/cse/auth/login", json={"email": email, "password": password})


def assert_429(response):
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) >= 1


async def test_login_limit_is_5_per_minute_per_ip_and_email(db_client, user):
    for _ in range(5):
        assert (await login(db_client)).status_code == 401
    assert_429(await login(db_client))
    assert_429(await login(db_client, password=PASSWORD))  # even the right password waits
    # Another email from the same IP is counted separately.
    assert (await login(db_client, email="other@college.edu")).status_code == 401


async def test_signup_limit_is_3_per_minute_per_ip(db_client, ws, outbox):
    for i in range(3):
        response = await db_client.post(
            "/w/cse/auth/signup", json={"email": f"s{i}@college.edu", "password": "x" * 12}
        )
        assert response.status_code == 202
    blocked = await db_client.post(
        "/w/cse/auth/signup", json={"email": "s9@college.edu", "password": "x" * 12}
    )
    assert_429(blocked)
    assert len(outbox) == 3


async def test_reset_limit_is_3_per_minute_per_ip(app, db_client, user, outbox):
    app.state.settings.EMAIL_PER_ADDRESS_MINUTES = 0  # 9C Q4 would skip the 2nd and 3rd email
    for _ in range(3):
        response = await db_client.post(
            "/w/cse/auth/password-reset", json={"email": "ravi@college.edu"}
        )
        assert response.status_code == 202
    blocked = await db_client.post("/w/cse/auth/password-reset", json={"email": "x@college.edu"})
    assert_429(blocked)
    assert len(outbox) == 3


@pytest.fixture
def no_minute_limit(app):
    # Lockout needs 10 failures; lift the per-minute limit so the test needn't wait.
    app.state.settings.LOGIN_LIMIT_PER_MINUTE = 1000
    app.state.settings.LOGIN_IP_LIMIT_PER_MINUTE = 1000


async def test_ten_failures_lock_the_account_for_15_minutes(
    db_client, redis, ws, user, no_minute_limit
):
    for _ in range(10):
        assert (await login(db_client)).status_code == 401
    locked = await login(db_client, password=PASSWORD)  # the right password is refused too
    assert_429(locked)
    assert locked.json()["error"]["message"] == ratelimit.LOCKED
    assert 14 * 60 < int(locked.headers["Retry-After"]) <= 15 * 60

    # When the lock expires (simulated), the right password works again.
    await ratelimit.clear_login_failures(redis, str(ws.id), "ravi@college.edu", "127.0.0.1")
    assert (await login(db_client, password=PASSWORD)).status_code == 200


async def test_unknown_emails_lock_the_same_way(db_client, ws, user, no_minute_limit):
    # Same answers as for a real account: a lockout reveals nothing about who exists.
    for _ in range(10):
        assert (await login(db_client, email="ghost@college.edu")).status_code == 401
    locked = await login(db_client, email="ghost@college.edu")
    assert_429(locked)
    assert locked.json()["error"]["message"] == ratelimit.LOCKED


async def test_a_success_resets_the_failure_count(db_client, user, no_minute_limit):
    for _ in range(9):
        await login(db_client)
    assert (await login(db_client, password=PASSWORD)).status_code == 200
    for _ in range(9):
        assert (await login(db_client)).status_code == 401
    assert (await login(db_client, password=PASSWORD)).status_code == 200


async def test_lockout_is_per_account(db_client, db_session, ws, user, no_minute_limit):
    other = await make_active_user(db_session, ws, email="other@college.edu")
    for _ in range(10):
        await login(db_client)
    assert (await login(db_client, email=other.email, password=PASSWORD)).status_code == 200


async def test_password_reset_clears_the_lockout(db_client, ws, user, outbox, no_minute_limit):
    import re

    for _ in range(10):
        await login(db_client)
    await db_client.post("/w/cse/auth/password-reset", json={"email": "ravi@college.edu"})
    token = re.search(r"#token=([A-Za-z0-9_-]+)", outbox[0].text).group(1)
    await db_client.post(
        "/auth/password-reset/confirm", json={"token": token, "password": "a-fresh-password-1"}
    )
    assert (await login(db_client, password="a-fresh-password-1")).status_code == 200


async def test_redis_keys_hold_no_raw_email(db_client, redis, user):
    await login(db_client)
    keys = [k async for k in redis.scan_iter("*")]
    assert keys and not any("ravi" in k for k in keys)


async def test_limit_counter_expires_with_its_window(redis):
    for _ in range(2):
        await ratelimit.hit(redis, "unit", "ip-1", limit=2, window_seconds=60)
    with pytest.raises(ratelimit.RateLimited):
        await ratelimit.hit(redis, "unit", "ip-1", limit=2, window_seconds=60)
    keys = [k async for k in redis.scan_iter("rl:unit:*")]
    assert len(keys) == 1 and 0 < await redis.ttl(keys[0]) <= 60


async def test_window_boundary_starts_a_new_count(redis, monkeypatch):
    """Why the clock is pinned in tests: a new minute window starts a new count."""
    from app.core import ratelimit

    monkeypatch.setattr(ratelimit, "_clock", lambda: 1_800_000_059.9)
    await ratelimit.hit(redis, "edge", "ip", 1, 60)
    with pytest.raises(ratelimit.RateLimited) as info:
        await ratelimit.hit(redis, "edge", "ip", 1, 60)
    assert info.value.retry_after == 1
    monkeypatch.setattr(ratelimit, "_clock", lambda: 1_800_000_060.1)  # next minute
    await ratelimit.hit(redis, "edge", "ip", 1, 60)  # allowed again


# --- 9C Q5, Q8, Q11 ------------------------------------------------------------------------


def client_from(app, db_client, ip: str):
    from httpx import ASGITransport, AsyncClient

    return AsyncClient(transport=ASGITransport(app=app, client=(ip, 1234)), base_url="https://test")


async def test_a_stranger_locks_out_only_their_own_ip(app, db_client, ws, user, no_minute_limit):
    # 9C Q8: anyone could lock the admin out by typing their email wrong 10 times.
    async with client_from(app, db_client, "198.51.100.7") as attacker:
        for _ in range(10):
            await login(attacker)
        assert_429(await login(attacker, password=PASSWORD))
    async with client_from(app, db_client, "203.0.113.5") as owner:
        assert (await login(owner, password=PASSWORD)).status_code == 200


async def test_many_ips_together_lock_the_email(
    app, db_client, redis, ws, user, outbox, no_minute_limit
):
    for i in range(50):  # a botnet: 5 tries from each of 10 addresses
        async with client_from(app, db_client, f"198.51.100.{i // 5 + 1}") as bot:
            await login(bot)
    async with client_from(app, db_client, "203.0.113.5") as owner:
        locked = await login(owner, password=PASSWORD)
        assert_429(locked)
        # The owner's recovery: a password reset lifts the email-wide lock.
        await owner.post("/w/cse/auth/password-reset", json={"email": "ravi@college.edu"})
        from tests.test_password_reset import token_from

        token = token_from(outbox[-1])
        done = await owner.post(
            "/auth/password-reset/confirm",
            json={"token": token, "password": "a-new-strong-pass-77"},
        )
        assert done.status_code == 204
        assert (await login(owner, password="a-new-strong-pass-77")).status_code == 200


async def test_changing_the_email_no_longer_skips_the_login_limit(app, db_client, ws, user):
    # 9C Q5: 20 logins a minute per IP, whatever the email
    statuses = [(await login(db_client, email=f"x{i}@college.edu")).status_code for i in range(21)]
    assert statuses[:20] == [401] * 20
    assert statuses[20] == 429


def test_ipv6_addresses_count_by_their_64_network():
    # 9C Q11: one home connection has a whole /64
    a = ratelimit.limit_ip("2001:db8:1:2:aaaa::1")
    b = ratelimit.limit_ip("2001:db8:1:2:bbbb::9")
    assert a == b == "2001:db8:1:2::/64"
    assert ratelimit.limit_ip("2001:db8:1:3::1") != a
    assert ratelimit.limit_ip("203.0.113.5") == "203.0.113.5"
    assert ratelimit.limit_ip("::ffff:203.0.113.5") == "203.0.113.5"
    assert ratelimit.limit_ip("unknown") == "unknown"


async def test_argon2_runs_off_the_event_loop():
    # 9C Q5: hashing (64 MiB, ~50 ms) must not block other requests
    import asyncio
    import time

    from app.core.security import hash_password_async, verify_password_async

    ticks = 0

    async def ticker():
        nonlocal ticks
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            ticks += 1
            await asyncio.sleep(0.005)

    hashed, _ = await asyncio.gather(hash_password_async("a-long-password-1"), ticker())
    assert await verify_password_async(hashed, "a-long-password-1")
    assert not await verify_password_async(hashed, "wrong")
    assert ticks > 20  # the loop kept running while Argon2 worked
