"""SPEC A4: double-submit CSRF header on every state-changing request, except the
pre-login endpoints (signup, login, verify, reset, guest)."""

import pytest

from app.core.csrf import is_exempt
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace


@pytest.fixture
async def logged_in(db_client, db_session, settings):
    ws = await make_workspace(db_session, email_domain="college.edu")
    user = await make_active_user(db_session, ws)
    return await log_in(db_client, db_session, settings, user)


async def test_missing_header_is_403(logged_in):
    response = await logged_in.post("/auth/logout")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert response.headers["X-Request-ID"]
    assert (await logged_in.get("/me")).status_code == 200  # the logout did not happen


async def test_wrong_header_is_403(logged_in):
    response = await logged_in.post("/auth/logout", headers={"X-CSRF-Token": "guessed"})
    assert response.status_code == 403


async def test_header_without_cookie_is_403(logged_in):
    token = logged_in.cookies.get("csrf_token")
    logged_in.cookies.delete("csrf_token")
    response = await logged_in.post("/auth/logout", headers={"X-CSRF-Token": token})
    assert response.status_code == 403


async def test_matching_header_passes(logged_in):
    response = await logged_in.post("/auth/logout", headers=csrf(logged_in))
    assert response.status_code == 204


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
async def test_other_unsafe_methods_are_checked(logged_in, method):
    response = await logged_in.request(method, "/admin/users/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


async def test_get_requests_are_not_checked(logged_in):
    assert (await logged_in.get("/me")).status_code == 200


async def test_exempt_endpoints_work_without_the_header(db_client):
    # They fail for other reasons (no such workspace or token), but not on CSRF.
    calls = [
        ("/w/nope/auth/signup", {"email": "a@b.edu", "password": "x" * 12}),
        ("/w/nope/auth/login", {"email": "a@b.edu", "password": "x" * 12}),
        ("/w/nope/auth/password-reset", {"email": "a@b.edu"}),
        ("/auth/verify-email", {"token": "t"}),
        ("/auth/password-reset/confirm", {"token": "t", "password": "x" * 12}),
        ("/auth/guest", None),
    ]
    for path, body in calls:
        response = await db_client.post(path, json=body)
        assert response.status_code != 403, path


@pytest.mark.parametrize(
    ("path", "exempt"),
    [
        ("/w/cse/auth/login", True),
        ("/w/cse/auth/signup", True),
        ("/auth/guest", True),
        ("/auth/refresh", False),
        ("/auth/logout", False),
        ("/w/cse/auth/login/extra", False),
        ("/w/CSE/auth/login", False),
        ("/admin/users/1", False),
    ],
)
def test_exempt_list_is_exact(path, exempt):
    assert is_exempt(path) is exempt
