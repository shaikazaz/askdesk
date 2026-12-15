"""App settings, read from environment variables (and the repo-root .env file if present).

Required values have no default: if one is missing, building Settings raises an error
and the app refuses to start.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# apps/api/app/core/config.py -> parents[4] is the repo root. Inside Docker the code sits at
# /app/app/core, so there is no repo root; env vars come from docker compose instead.
_PARENTS = Path(__file__).resolve().parents
_REPO_ROOT_ENV = _PARENTS[4] / ".env" if len(_PARENTS) > 4 else None

FAKE = "fake"
KNOWN_LLM_PROVIDERS = {"ollama", "groq", "gemini", FAKE}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,  # a bad JWT_SECRET must never be echoed in an error
    )

    ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"

    # Required: no defaults.
    DATABASE_URL: str
    REDIS_URL: str
    JWT_SECRET: SecretStr = Field(min_length=32)

    # AI providers
    LLM_PROVIDERS: Annotated[list[str], NoDecode] = ["ollama"]
    EMBED_PROVIDER: Literal["ollama", "fake"] = "ollama"
    EMAIL_PROVIDER: Literal["smtp", "fake"] = "smtp"
    OLLAMA_BASE_URL: str = "http://host.docker.internal:11434"
    OLLAMA_CHAT_MODEL: str = "qwen2.5:3b"
    OLLAMA_JUDGE_MODEL: str = "llama3.2:3b"
    OLLAMA_EMBED_MODEL: str = "bge-m3"
    EMBED_DIM: int = 1024
    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str = "llama-3.1-8b-instant"
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str = "gemini-2.0-flash"

    # Email
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USER: str = ""
    SMTP_PASSWORD: SecretStr | None = None

    APP_BASE_URL: str = "http://localhost:5173"
    DAILY_REQUEST_CAP: int = 500
    SENTRY_DSN: str = ""

    @field_validator("LLM_PROVIDERS", mode="before")
    @classmethod
    def _split_providers(cls, value: object) -> object:
        if isinstance(value, str):
            return [p.strip().lower() for p in value.split(",") if p.strip()]
        return value

    @field_validator("LLM_PROVIDERS")
    @classmethod
    def _check_providers(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("LLM_PROVIDERS needs at least one provider")
        unknown = set(value) - KNOWN_LLM_PROVIDERS
        if unknown:
            raise ValueError(f"unknown LLM providers: {sorted(unknown)}")
        return value

    @model_validator(mode="after")
    def _no_fakes_in_production(self) -> "Settings":
        if self.ENV == "production" and self.fake_providers():
            raise ValueError(
                f"fake providers are not allowed when ENV=production: {self.fake_providers()}"
            )
        return self

    def fake_providers(self) -> list[str]:
        """Names of the settings that point at a fake provider."""
        found = []
        if FAKE in self.LLM_PROVIDERS:
            found.append("LLM_PROVIDERS")
        if self.EMBED_PROVIDER == FAKE:
            found.append("EMBED_PROVIDER")
        if self.EMAIL_PROVIDER == FAKE:
            found.append("EMAIL_PROVIDER")
        return found


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
