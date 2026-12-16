"""Builds providers from settings. Real providers register here in later prompts.

Fake providers are refused when ENV=production. Settings validation already blocks that;
this second check also covers settings built or changed without validation.
"""

from collections.abc import Callable

from app.core.config import FAKE, Settings
from app.providers.base import EmailSender, Embedder, LLMClient
from app.providers.fakes import FakeEmailSender, FakeEmbedder, FakeLLM
from app.providers.ollama import OllamaEmbedder
from app.providers.smtp import SmtpEmailSender


class FakeProviderInProductionError(RuntimeError):
    pass


class ProviderNotAvailableError(RuntimeError):
    pass


LLM_BUILDERS: dict[str, Callable[[Settings], LLMClient]] = {FAKE: lambda s: FakeLLM()}
EMBEDDER_BUILDERS: dict[str, Callable[[Settings], Embedder]] = {
    FAKE: lambda s: FakeEmbedder(dim=s.EMBED_DIM),
    "ollama": OllamaEmbedder.from_settings,
}
EMAIL_BUILDERS: dict[str, Callable[[Settings], EmailSender]] = {
    FAKE: lambda s: FakeEmailSender(),
    "smtp": SmtpEmailSender,
}


def ensure_no_fakes_in_production(settings: Settings) -> None:
    if settings.ENV == "production" and settings.fake_providers():
        raise FakeProviderInProductionError(
            f"fake providers are not allowed when ENV=production: {settings.fake_providers()}"
        )


def _build[T](kind: str, name: str, builders: dict[str, Callable[[Settings], T]], s: Settings) -> T:
    if name == FAKE:
        ensure_no_fakes_in_production(s)
    try:
        builder = builders[name]
    except KeyError:
        raise ProviderNotAvailableError(f"{kind} provider {name!r} is not available yet") from None
    return builder(s)


def get_llm_clients(settings: Settings) -> list[LLMClient]:
    """LLM clients in the fallback order given by LLM_PROVIDERS."""
    return [_build("LLM", name, LLM_BUILDERS, settings) for name in settings.LLM_PROVIDERS]


def get_embedder(settings: Settings) -> Embedder:
    return _build("embedding", settings.EMBED_PROVIDER, EMBEDDER_BUILDERS, settings)


def get_email_sender(settings: Settings) -> EmailSender:
    return _build("email", settings.EMAIL_PROVIDER, EMAIL_BUILDERS, settings)
