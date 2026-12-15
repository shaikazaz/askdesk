import datetime as dt
import uuid

import jwt
import pytest

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    is_valid_email,
    needs_rehash,
    new_token,
    normalize_email,
    password_problem,
    utcnow,
    verify_password,
)

IDS = {"user_id": uuid.uuid4(), "workspace_id": uuid.uuid4(), "session_version": 3}


def test_password_hash_is_argon2id_and_verifies():
    hashed = hash_password("a-long-password")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "a-long-password")
    assert not verify_password(hashed, "a-long-passworD")
    assert not needs_rehash(hashed)


def test_missing_or_broken_hash_never_verifies():
    assert not verify_password(None, "anything-at-all")
    assert not verify_password("not-a-hash", "anything-at-all")


@pytest.mark.parametrize(
    ("password", "ok"), [("short", False), ("x" * 10, True), ("x" * 128, True), ("x" * 129, False)]
)
def test_password_length_rule(password, ok):
    assert (password_problem(password) is None) is ok


@pytest.mark.parametrize(
    ("email", "ok"),
    [
        ("a.b@college.edu", True),
        ("a+tag@cs.college.edu", True),
        ("no-at-sign", False),
        ("a@b", False),
        ("a b@college.edu", False),
        ("a@college.edu\n", False),
    ],
)
def test_email_format(email, ok):
    assert is_valid_email(email) is ok


def test_emails_are_normalized():
    assert normalize_email("  Ravi.K@College.EDU ") == "ravi.k@college.edu"


def test_tokens_are_random_and_hashed():
    a, b = new_token(), new_token()
    assert a != b and len(a) >= 43
    assert hash_token(a) == hash_token(a)
    assert len(hash_token(a)) == 64 and a not in hash_token(a)


def test_access_token_round_trip(settings):
    token = create_access_token(settings, expires_at=utcnow() + dt.timedelta(minutes=5), **IDS)
    claims = decode_access_token(settings, token)
    assert claims is not None
    assert claims.user_id == IDS["user_id"]
    assert claims.workspace_id == IDS["workspace_id"]
    assert claims.session_version == 3


def test_expired_access_token_is_rejected(settings):
    token = create_access_token(settings, expires_at=utcnow() - dt.timedelta(seconds=1), **IDS)
    assert decode_access_token(settings, token) is None


def test_token_signed_with_another_secret_is_rejected(settings):
    payload = {
        "sub": str(IDS["user_id"]),
        "ws": str(IDS["workspace_id"]),
        "sv": 3,
        "typ": "access",
        "aud": "askdesk",
        "iat": utcnow(),
        "exp": utcnow() + dt.timedelta(minutes=5),
    }
    forged = jwt.encode(payload, "another-secret-that-is-long-enough-xx", algorithm="HS256")
    assert decode_access_token(settings, forged) is None


def test_unsigned_alg_none_token_is_rejected(settings):
    payload = {
        "sub": str(IDS["user_id"]),
        "ws": str(IDS["workspace_id"]),
        "sv": 3,
        "typ": "access",
        "aud": "askdesk",
        "iat": 0,
        "exp": 9999999999,
    }
    unsigned = jwt.encode(payload, None, algorithm="none")
    assert decode_access_token(settings, unsigned) is None


def test_wrong_token_type_or_garbage_is_rejected(settings):
    secret = settings.JWT_SECRET.get_secret_value()
    payload = {
        "sub": str(IDS["user_id"]),
        "ws": str(IDS["workspace_id"]),
        "sv": 0,
        "typ": "refresh",
        "aud": "askdesk",
        "iat": utcnow(),
        "exp": utcnow() + dt.timedelta(minutes=5),
    }
    assert decode_access_token(settings, jwt.encode(payload, secret, algorithm="HS256")) is None
    assert decode_access_token(settings, "not.a.jwt") is None
