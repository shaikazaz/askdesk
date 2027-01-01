"""Builds providers from settings.

Fake providers are refused when ENV=production. Settings validation already blocks that;
this second check also covers settings built or changed without validation.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.core.config import FAKE, Settings
from app.providers.base import EmailSender, Embedder, LLMClient, ProviderNotAvailableError
from app.providers.brevo import BrevoEmailSender
from app.providers.chain import LLMChain
from app.providers.cloudflare import CloudflareEmbedder
from app.providers.fakes import FakeEmailSender, FakeEmbedder, FakeLLM
from app.providers.ollama import OllamaEmbedder
from app.providers.openai_compat import (
    build_claude,
    build_gemini,
    build_groq,
    build_ollama,
    build_openai,
    build_search_rewrite_groq,
    key_is_set,
)
from app.providers.smtp import SmtpEmailSender

if TYPE_CHECKING:
    from app.services.rag.generation.model_budget import ModelBudget


class FakeProviderInProductionError(RuntimeError):
    pass


LLM_BUILDERS: dict[str, Callable[[Settings], LLMClient]] = {
    FAKE: lambda s: FakeLLM(),
    "ollama": build_ollama,
    "groq": build_groq,
    "gemini": build_gemini,
    "openai": build_openai,
    "claude": build_claude,
}
EMBEDDER_BUILDERS: dict[str, Callable[[Settings], Embedder]] = {
    FAKE: lambda s: FakeEmbedder(dim=s.EMBED_DIM),
    "ollama": OllamaEmbedder.from_settings,
    "cloudflare": CloudflareEmbedder.from_settings,
}
EMAIL_BUILDERS: dict[str, Callable[[Settings], EmailSender]] = {
    FAKE: lambda s: FakeEmailSender(),
    "smtp": SmtpEmailSender,
    "brevo": BrevoEmailSender,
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
    """LLM clients in the order given by LLM_PROVIDERS, only the first one unless LLM_FALLBACK
    is on (D100: one primary model); "groq" becomes one client per
    model in GROQ_MODELS (9E E3), each with its own daily budget."""
    clients: list[LLMClient] = []
    for name in settings.LLM_PROVIDERS:
        if name == "groq":
            _build("LLM", name, LLM_BUILDERS, settings)  # checks the key once
            clients.extend(build_groq(settings, model) for model in settings.groq_models)
        else:
            clients.append(_build("LLM", name, LLM_BUILDERS, settings))
    return clients if settings.LLM_FALLBACK else clients[:1]


def get_llm_chain(settings: Settings, budget: "ModelBudget | None" = None) -> LLMChain:
    """The provider chain with retries, fallback and the Gemini privacy rule (SPEC E1, E6).
    budget (9E E3): the per-model daily counters and the "off for today" list in Redis."""
    return LLMChain.from_settings(settings, get_llm_clients(settings), budget=budget)


def get_embedder(settings: Settings) -> Embedder:
    return _build("embedding", settings.EMBED_PROVIDER, EMBEDDER_BUILDERS, settings)


def get_email_sender(settings: Settings) -> EmailSender:
    return _build("email", settings.EMAIL_PROVIDER, EMAIL_BUILDERS, settings)


def get_search_rewrite_chain(settings: Settings, budget: "ModelBudget | None" = None) -> LLMChain:
    """The chain for the search rewrite (SPEC D6): SEARCH_REWRITE_PROVIDERS in order; Groq
    only when its key is set ("when available"). No retries: a rewrite is optional."""
    clients: list[LLMClient] = []
    for name in settings.SEARCH_REWRITE_PROVIDERS:
        if name == FAKE:
            ensure_no_fakes_in_production(settings)
            clients.append(FakeLLM())
        elif name == "groq":
            # 9F: the .env.example placeholder is no key (a fresh clone did not start)
            if key_is_set(settings, "GROQ_API_KEY"):
                clients.append(build_search_rewrite_groq(settings))
        elif name == "ollama":
            clients.append(build_ollama(settings))
    return LLMChain.from_settings(
        settings.model_copy(update={"LLM_RETRIES": 0}), clients, budget=budget
    )
