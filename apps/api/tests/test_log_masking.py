"""SPEC A10-A12 + I4: codes, secrets, passwords and the device id are never written to logs,
even if a log call passes them by mistake (a structlog safety net)."""

import json

import structlog

from app.core.logging import MASK, configure_logging, mask_sensitive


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
