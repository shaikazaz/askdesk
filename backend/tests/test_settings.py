import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost/db",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "a" * 40,
}


def make(**overrides) -> Settings:
    values = {**BASE, **overrides}
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.mark.parametrize("missing", ["DATABASE_URL", "REDIS_URL", "JWT_SECRET"])
def test_missing_required_value_stops_startup(monkeypatch, missing):
    monkeypatch.delenv(missing, raising=False)
    values = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(ValidationError) as info:
        Settings(_env_file=None, **values)  # type: ignore[call-arg]
    assert missing in str(info.value)


def test_short_jwt_secret_is_rejected_without_echoing_it():
    with pytest.raises(ValidationError) as info:
        make(JWT_SECRET="tiny-secret-value")
    assert "tiny-secret-value" not in str(info.value)


def test_jwt_secret_is_hidden_in_repr():
    settings = make()
    assert "a" * 40 not in repr(settings)


def test_llm_providers_parse_from_comma_list():
    assert make(LLM_PROVIDERS="ollama, groq,gemini").LLM_PROVIDERS == ["ollama", "groq", "gemini"]


def test_unknown_llm_provider_is_rejected():
    with pytest.raises(ValidationError):
        make(LLM_PROVIDERS="ollama,openai-paid")


def test_empty_llm_providers_is_rejected():
    with pytest.raises(ValidationError):
        make(LLM_PROVIDERS="")


def test_invalid_env_name_is_rejected():
    with pytest.raises(ValidationError):
        make(ENV="staging")


def test_env_is_required(monkeypatch):
    # 9C2 QA2: no silent "development" (production checks off, /docs open)
    import pytest
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("ENV", raising=False)
    with pytest.raises(ValidationError, match="ENV"):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql+asyncpg://u:p@h/d",
            REDIS_URL="redis://r",
            JWT_SECRET="x" * 40,
        )  # type: ignore[call-arg]
