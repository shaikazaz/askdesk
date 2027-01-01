"""The app refuses fake providers when ENV=production (CLAUDE.md quality rule 2)."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app
from app.providers.factory import (
    FakeProviderInProductionError,
    ProviderNotAvailableError,
    get_email_sender,
    get_embedder,
    get_llm_clients,
)
from app.providers.fakes import FakeEmailSender, FakeEmbedder, FakeLLM

REAL = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@db/x",
    "REDIS_URL": "redis://r:6379/0",
    "JWT_SECRET": "p" * 40,
    "LLM_PROVIDERS": "ollama,groq",
    "SEARCH_REWRITE_PROVIDERS": "groq,ollama",
    "EMBED_PROVIDER": "ollama",
    "EMAIL_PROVIDER": "smtp",
    # A real-looking Fernet key (test data): production refuses the dev 2FA key (SPEC A10).
    "TOTP_ENCRYPTION_KEY": "dGVzdC1vbmx5LWtleS1ub3QtdGhlLWRldi1rZXktISE=",
    # Real-looking mail and URL settings (test data): production refuses dev defaults.
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_USER": "sender@example.org",
    "SMTP_PASSWORD": "test-only-smtp-password",
    "EMAIL_FROM": "AskDesk <sender@example.org>",
    "APP_BASE_URL": "https://askdesk.example.org",
    # 9C Q10: a developer's .env (environment variables win over _env_file=None) may hold
    # bigger caps or COOKIE_SECURE=false; production needs these.
    "COOKIE_SECURE": "true",
    "TRUSTED_PROXY_IPS": "172.30.0.10",  # Caddy (SPEC J1)
    # 9C2 QA9: a login needs STARTTLS; a provider in the list needs its key (test data)
    "SMTP_STARTTLS": "true",
    "GROQ_API_KEY": "test-only-groq-key-not-real",
    "DAILY_REQUEST_CAP": "35",
    "LLM_GLOBAL_DAILY_CAP": "80",
    "DEMO_DAILY_CAP": "10",
}


def prod(**overrides) -> Settings:
    return Settings(_env_file=None, **{**REAL, "ENV": "production", **overrides})  # type: ignore[call-arg]


def unchecked_prod(**overrides) -> Settings:
    """Production settings that skipped validation (e.g. built in code or changed later)."""
    values = Settings(_env_file=None, **{**REAL, "ENV": "development"}).model_dump()  # type: ignore[call-arg]
    values.update(ENV="production", **overrides)
    return Settings.model_construct(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"LLM_PROVIDERS": "fake"},
        {"LLM_PROVIDERS": "ollama,fake"},
        {"EMBED_PROVIDER": "fake"},
        {"EMAIL_PROVIDER": "fake"},
    ],
)
def test_production_settings_refuse_fakes(overrides):
    with pytest.raises(ValidationError, match="fake providers are not allowed"):
        prod(**overrides)


def test_production_settings_accept_real_providers():
    assert prod().fake_providers() == []


def test_factories_refuse_fakes_even_if_validation_was_skipped():
    with pytest.raises(FakeProviderInProductionError):
        get_llm_clients(unchecked_prod(LLM_PROVIDERS=["fake"]))
    with pytest.raises(FakeProviderInProductionError):
        get_embedder(unchecked_prod(EMBED_PROVIDER="fake"))
    with pytest.raises(FakeProviderInProductionError):
        get_email_sender(unchecked_prod(EMAIL_PROVIDER="fake"))


def test_app_refuses_to_start_in_production_with_fakes():
    with pytest.raises(FakeProviderInProductionError):
        create_app(unchecked_prod(EMAIL_PROVIDER="fake"))


def test_test_env_builds_fakes(settings):
    assert isinstance(get_llm_clients(settings)[0], FakeLLM)
    assert isinstance(get_embedder(settings), FakeEmbedder)
    assert isinstance(get_email_sender(settings), FakeEmailSender)


def test_real_provider_without_its_key_gives_a_clear_error():
    # 9C2 QA9: production now refuses this at startup; the factory still says it clearly
    # for settings that skipped validation.
    with pytest.raises(ProviderNotAvailableError, match="GROQ_API_KEY"):
        get_llm_clients(unchecked_prod(GROQ_API_KEY=None))


def test_production_builds_real_llm_clients():
    clients = get_llm_clients(prod(LLM_PROVIDERS="ollama"))
    assert [(c.provider, c.model) for c in clients] == [("ollama", "qwen2.5:3b")]


def test_tests_never_see_real_third_party_secrets():
    """conftest blanks them even when Docker passes the real .env to the container."""
    s = Settings()  # type: ignore[call-arg]  # environment + the repo .env, like the app
    assert s.GROQ_API_KEY is None or s.GROQ_API_KEY.get_secret_value() == ""
    assert s.GEMINI_API_KEY is None or s.GEMINI_API_KEY.get_secret_value() == ""
    assert s.SMTP_PASSWORD is None or s.SMTP_PASSWORD.get_secret_value() == ""
    assert s.BREVO_API_KEY is None or s.BREVO_API_KEY.get_secret_value() == ""
    assert s.SENTRY_DSN == ""


def test_production_starts_with_real_settings():
    assert prod().ENV == "production"


@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"JWT_SECRET": "change-me-to-a-long-random-string"}, "JWT_SECRET"),
        ({"SMTP_HOST": "localhost"}, "SMTP_HOST"),
        ({"SMTP_HOST": "mailpit"}, "SMTP_HOST"),
        ({"SMTP_PASSWORD": ""}, "SMTP_PASSWORD"),
        ({"SMTP_USER": ""}, "SMTP_USER"),
        ({"EMAIL_FROM": "AskDesk <no-reply@askdesk.local>"}, "EMAIL_FROM"),
        ({"APP_BASE_URL": "http://localhost:5173"}, "APP_BASE_URL"),
        # 9C Q10
        ({"COOKIE_SECURE": "false"}, "COOKIE_SECURE"),
        ({"TRUSTED_PROXY_IPS": ""}, "TRUSTED_PROXY_IPS"),
        ({"APP_BASE_URL": "http://askdesk.example.org"}, "APP_BASE_URL"),
        ({"DAILY_REQUEST_CAP": "500"}, "DAILY_REQUEST_CAP"),
        ({"LLM_GLOBAL_DAILY_CAP": "1000"}, "LLM_GLOBAL_DAILY_CAP"),
        ({"DEMO_DAILY_CAP": "200"}, "DEMO_DAILY_CAP"),
        # 9C2 QA9
        ({"SMTP_STARTTLS": "false"}, "SMTP_STARTTLS"),
        ({"DATABASE_URL": "postgresql+asyncpg://askdesk:changeme@db:5432/askdesk"}, "DATABASE_URL"),
        ({"GROQ_API_KEY": "your-groq-api-key"}, "GROQ_API_KEY"),
        # Prompt 10 prep: the placeholders of infrastructure/deployment/env.production.example
        ({"SMTP_PASSWORD": "your-smtp-app-password"}, "SMTP_PASSWORD"),
        ({"SMTP_USER": "your-gmail-address@gmail.com"}, "SMTP_USER"),
        ({"APP_BASE_URL": "https://your-name.duckdns.org"}, "APP_BASE_URL"),
        ({"GROQ_API_KEY": ""}, "GROQ_API_KEY"),
    ],
)
def test_production_refuses_dev_placeholders(override, why):
    # Found in the 9B.8 recheck: these started fine and failed later (no emails, bad links).
    with pytest.raises(ValidationError, match=why) as error:
        prod(**override)
    assert "test-only-smtp-password" not in str(error.value)  # never echoed


def test_development_keeps_the_dev_defaults():
    dev = Settings(_env_file=None, **{**REAL, "ENV": "development", "SMTP_HOST": "localhost"})  # type: ignore[arg-type]
    assert dev.SMTP_HOST == "localhost"


def test_the_free_budget_caps_are_accepted_in_production():
    # 9C Q10: the defaults fit the free Groq budget
    s = prod()
    assert (s.DAILY_REQUEST_CAP, s.LLM_GLOBAL_DAILY_CAP, s.DEMO_DAILY_CAP) == (35, 80, 10)
    assert prod(DAILY_REQUEST_CAP="90").DAILY_REQUEST_CAP == 90


BREVO = {
    "EMAIL_PROVIDER": "brevo",
    "BREVO_API_KEY": "test-only-brevo-key",
    "SMTP_USER": "",
    "SMTP_PASSWORD": "",
}


def test_production_accepts_brevo_without_smtp_settings():
    assert prod(**BREVO).EMAIL_PROVIDER == "brevo"  # D79


@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"BREVO_API_KEY": ""}, "BREVO_API_KEY"),
        ({"BREVO_API_KEY": "your-brevo-api-key"}, "BREVO_API_KEY"),
        ({"EMAIL_FROM": "AskDesk <no-reply@askdesk.local>"}, "EMAIL_FROM"),
    ],
)
def test_production_refuses_a_half_set_brevo(override, why):
    with pytest.raises(ValidationError, match=why):
        prod(**{**BREVO, **override})
