"""The e2e reset script must never touch a real database or real providers."""

import pytest

from app.core.config import Settings
from scripts.e2e_setup import (
    E2ESetupError,
    check_safe,
    check_totp_secret,
    empty_folder,
    redis_db,
)


def e2e_settings(**kw) -> Settings:
    values = {
        "LLM_PROVIDERS": "fake",
        "EMBED_PROVIDER": "fake",
        "EMAIL_PROVIDER": "fake",
        "STORAGE_DIR": "/data/e2e-uploads",
        "REDIS_URL": "redis://redis:6379/1",
        **kw,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_accepts_the_e2e_setup():
    check_safe(e2e_settings(), "askdesk_e2e")


@pytest.mark.parametrize("database", ["askdesk", "askdesk_test", "e2e_askdesk", ""])
def test_refuses_any_other_database(database):
    with pytest.raises(E2ESetupError, match="not named"):
        check_safe(e2e_settings(), database)


def test_refuses_production():
    settings = e2e_settings().model_copy(update={"ENV": "production"})
    with pytest.raises(E2ESetupError, match="production"):
        check_safe(settings, "askdesk_e2e")


@pytest.mark.parametrize("change", [{"LLM_PROVIDERS": "ollama"}, {"EMBED_PROVIDER": "ollama"}])
def test_refuses_real_providers(change):
    with pytest.raises(E2ESetupError, match="fake"):
        check_safe(e2e_settings(**change), "askdesk_e2e")


def test_refuses_the_real_upload_folder():
    with pytest.raises(E2ESetupError, match="STORAGE_DIR"):
        check_safe(e2e_settings(STORAGE_DIR="/data/uploads"), "askdesk_e2e")


def test_empty_folder_removes_old_files(tmp_path):
    (tmp_path / "ab").mkdir()
    (tmp_path / "ab" / "file").write_bytes(b"x")
    (tmp_path / "top").write_bytes(b"y")
    empty_folder(tmp_path)
    assert list(tmp_path.iterdir()) == []
    empty_folder(tmp_path / "missing")  # no error


@pytest.mark.parametrize(
    "url", ["redis://redis:6379/0", "redis://redis:6379", "redis://redis:6379/15"]
)
def test_refuses_the_dev_and_test_redis_databases(url):
    with pytest.raises(E2ESetupError, match="REDIS_URL"):
        check_safe(e2e_settings(REDIS_URL=url), "askdesk_e2e")


def test_redis_db_number():
    assert redis_db("redis://redis:6379/1") == 1
    assert redis_db("redis://localhost:6379") == 0


@pytest.mark.parametrize("secret", ["", "short", "lowercase-not-base32", "A1B0" * 5])
def test_refuses_a_missing_or_bad_totp_secret(secret):
    with pytest.raises(E2ESetupError, match="E2E_TOTP_SECRET"):
        check_totp_secret(secret)


def test_accepts_a_base32_totp_secret():
    check_totp_secret("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
