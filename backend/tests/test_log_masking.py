"""SPEC A10-A12 + I4: codes, secrets, passwords and the device id are never written to logs,
even if a log call passes them by mistake (a structlog safety net)."""

import json

import structlog

from app.core.logging import MASK, configure_logging, mask_personal_data, mask_sensitive


def test_sensitive_keys_are_masked():
    event = {
        "event": "login",
        "code": "492817",
        "backup_code": "abcde-fghjk",
        "device_id": "d" * 43,
        "password": "correct-horse-battery",
        "secret": "JBSWY3DPEHPK3PXP",
        "user_id": "u-1",
    }
    out = mask_sensitive(None, "info", dict(event))
    for key in ("code", "backup_code", "device_id", "password", "secret"):
        assert out[key] == MASK
    assert out["user_id"] == "u-1" and out["event"] == "login"


def test_the_configured_logger_masks_them(capsys):
    configure_logging("INFO")
    structlog.get_logger("test").info("two_factor_check", code="492817", user_id="u-1")
    line = capsys.readouterr().out.strip().splitlines()[-1]
    record = json.loads(line)
    assert record["code"] == MASK and "492817" not in line
    assert record["user_id"] == "u-1"


def test_phone_numbers_and_emails_inside_values_are_masked():
    # SPEC I4: personal-data patterns (B7) are masked wherever they appear in a log line.
    event = {
        "event": "question_failed",
        "detail": "call 98765 43210 or mail ravi.kumar@student.example.edu",
        "path": "/documents/1e2f3a4b-5c6d-4e7f-8a9b-0c1d2e3f4a5b",
        "count": 9876543210,  # numbers (not text) are left alone
        "request_id": "8f14e45fceea167a5a36dedd4bea2543",
    }
    out = mask_personal_data(None, "info", dict(event))
    assert "98765" not in out["detail"] and "98******10" in out["detail"]
    assert "ravi.kumar" not in out["detail"] and "r***@student.example.edu" in out["detail"]
    # Negative: ids, uuids and timestamps that only contain digits are not touched.
    assert out["path"] == event["path"]
    assert out["request_id"] == event["request_id"]
    assert out["count"] == 9876543210


def test_the_configured_logger_masks_personal_data(capsys):
    configure_logging("INFO")
    structlog.get_logger("test").warning("odd", note="my number is +91 98765 43210")
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert "98765" not in line and "43210" not in line
    assert json.loads(line)["timestamp"]  # the timestamp is added after masking, unchanged


def test_tracebacks_are_masked_too(capsys):
    # 9C P5: format_exc_info turns the exception into text AFTER the shared processors ran,
    # so masking must also run after it.
    configure_logging("INFO")
    try:
        raise ValueError("could not save question 'call 9876543210 or ravi@gmail.com'")
    except ValueError:
        structlog.get_logger("test").exception("answer_failed")
    out = capsys.readouterr().out
    assert "9876543210" not in out and "ravi@gmail.com" not in out
    assert "98******10" in out and "Traceback" in out


def test_standard_library_tracebacks_are_masked(capsys):
    import logging

    configure_logging("INFO")
    try:
        raise RuntimeError("bad row 9876543210")
    except RuntimeError:
        logging.getLogger("sqlalchemy.pool").exception("pool error")
    out = capsys.readouterr().out
    assert "9876543210" not in out and "98******10" in out


async def test_sql_errors_never_show_their_parameters(capsys):
    # 9C P5: hide_parameters=True: a failing statement's bound values are not added to the
    # exception text; Postgres may still quote the value in its own message, so the logged
    # traceback is masked as well.
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.database.session import make_engine
    from tests.conftest import TEST_DATABASE_URL

    engine = make_engine(TEST_DATABASE_URL)
    try:
        async with engine.connect() as conn:
            with pytest.raises(DBAPIError) as info:
                await conn.execute(text("SELECT CAST(:q AS integer)"), {"q": "call 9876543210"})
    finally:
        await engine.dispose()
    assert "parameters hidden" in str(info.value)
    assert "[parameters:" not in str(info.value)
    configure_logging("INFO")
    try:
        raise info.value
    except DBAPIError:
        structlog.get_logger("test").exception("answer_failed")
    assert "9876543210" not in capsys.readouterr().out
