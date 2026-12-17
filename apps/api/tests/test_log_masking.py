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
        "detail": "call 98765 43210 or mail ravi.kumar@srmap.edu.in",
        "path": "/documents/1e2f3a4b-5c6d-4e7f-8a9b-0c1d2e3f4a5b",
        "count": 9876543210,  # numbers (not text) are left alone
        "request_id": "8f14e45fceea167a5a36dedd4bea2543",
    }
    out = mask_personal_data(None, "info", dict(event))
    assert "98765" not in out["detail"] and "98******10" in out["detail"]
    assert "ravi.kumar" not in out["detail"] and "r***@srmap.edu.in" in out["detail"]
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
