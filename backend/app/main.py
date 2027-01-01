"""FastAPI app factory. Run with: uvicorn app.main:create_app --factory"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from app.api import (
    account,
    admin,
    ask,
    auth,
    conversations,
    csp,
    debug,
    documents,
    escalations,
    feedback,
    glossary,
    health,
    insights,
    library,
    overview,
    sources,
    twofactor,
    verified_answers,
)
from app.core.cache import NoStoreMiddleware
from app.core.code_version import CodeCheck
from app.core.config import Settings, get_settings
from app.core.csrf import CSRFMiddleware
from app.core.errors import register_error_handlers
from app.core.headers import SecurityHeadersMiddleware
from app.core.logging import configure_logging, get_logger
from app.core.nul_chars import RejectNulMiddleware
from app.core.proxy import TrustedProxyMiddleware
from app.core.request_context import RequestContextMiddleware
from app.database.session import make_engine, make_sessionmaker
from app.providers.factory import (
    ensure_no_fakes_in_production,
    get_embedder,
    get_llm_chain,
    get_search_rewrite_chain,
)
from app.services.demo_only import ensure_demo_only
from app.services.documents.storage import DiskStorage
from app.services.mail import make_mailer
from app.services.rag.generation.model_budget import ModelBudget
from app.services.rag.generation.prompts import load_prompt
from app.services.rag.ingestion.ingest_queue import CeleryIngestQueue
from app.services.retention_loop import retention_loop

API_VERSION = "0.1.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()  # stops startup if a required value is missing
    ensure_no_fakes_in_production(settings)
    load_prompt(settings.ANSWER_PROMPT_VERSION)  # a missing or broken prompt file stops startup
    configure_logging(settings.LOG_LEVEL)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        get_logger("app").info("startup", env=settings.ENV)
        async with app.state.sessionmaker() as session:  # 9E E5: the public server is demo-only
            await ensure_demo_only(session, settings)
        cleanup = (
            asyncio.create_task(retention_loop(app.state.sessionmaker, settings))
            if settings.RETENTION_IN_API
            else None
        )
        yield
        if cleanup is not None:
            cleanup.cancel()
            await asyncio.gather(cleanup, return_exceptions=True)
        await app.state.redis.aclose()
        await app.state.engine.dispose()
        get_logger("app").info("shutdown")

    is_prod = settings.ENV == "production"
    app = FastAPI(
        title="AskDesk API",
        version=API_VERSION,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.state.settings = settings
    app.state.code_check = CodeCheck() if settings.ENV == "development" else None
    # The engine connects lazily: creating it here opens no connection.
    app.state.engine = make_engine(settings.DATABASE_URL)
    app.state.sessionmaker = make_sessionmaker(app.state.engine)
    # Rate limits and lockouts (SPEC A6). Like the engine, it connects on first use.
    app.state.redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    app.state.mailer = make_mailer(settings)
    # Uploaded files (SPEC B1). No folder is created until the first upload.
    app.state.storage = DiskStorage(settings.STORAGE_DIR)
    app.state.ingest_queue = CeleryIngestQueue()
    # Answers (SPEC E1): providers in LLM_PROVIDERS order; embeddings for question search.
    # Building them opens no connection.
    budget = ModelBudget(app.state.redis, settings)  # 9E E3: per-model daily budgets
    app.state.llm_chain = get_llm_chain(settings, budget)
    app.state.search_rewrite_chain = get_search_rewrite_chain(settings, budget)  # SPEC D6
    app.state.embedder = get_embedder(settings)

    register_error_handlers(app)
    # The last middleware added runs first: request IDs are set before the CSRF check.
    app.add_middleware(RejectNulMiddleware)  # SPEC I1: NUL can't reach PostgreSQL (422)
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(RequestContextMiddleware)
    # Outermost: every response, errors included, says "never store me" (SPEC K2).
    app.add_middleware(NoStoreMiddleware)
    # SPEC I2: security headers on every response, errors included. No CORSMiddleware on
    # purpose: the web app and the API share one origin (/api), so no other site may read
    # our responses (tests/test_security_headers.py checks that no CORS header appears).
    app.add_middleware(SecurityHeadersMiddleware, production=is_prod)
    # SPEC J1: outermost, so the rate limits and logs already see the visitor's real IP
    if settings.TRUSTED_PROXY_IPS:
        app.add_middleware(TrustedProxyMiddleware, trusted=settings.TRUSTED_PROXY_IPS)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(twofactor.router)
    app.include_router(admin.router)
    app.include_router(documents.router)
    app.include_router(ask.router)
    app.include_router(sources.router)
    app.include_router(library.router)
    app.include_router(conversations.router)
    app.include_router(escalations.router)
    app.include_router(feedback.router)
    app.include_router(insights.router)
    app.include_router(overview.router)
    app.include_router(debug.router)
    app.include_router(verified_answers.router)
    app.include_router(glossary.router)
    app.include_router(csp.router)
    return app
