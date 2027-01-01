"""App settings, read from environment variables (and the repo-root .env file if present).

Required values have no default: if one is missing, building Settings raises an error
and the app refuses to start.
"""

import base64
import datetime as dt
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url

# backend/app/core/config.py -> parents[3] is the repo root. Inside Docker the code sits at
# /app/app/core, so parents[3] is / without a .env; env vars come from docker compose instead.
_PARENTS = Path(__file__).resolve().parents
_REPO_ROOT_ENV = _PARENTS[3] / ".env"

FAKE = "fake"
# Dev and test only: a fixed, publicly known key, so local 2FA secrets survive restarts. The
# app refuses to start with it when ENV=production (SPEC A10).
DEV_TOTP_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"askdesk-dev-only-totp-key-32byte").decode()
KNOWN_LLM_PROVIDERS = {"ollama", "groq", "gemini", "openai", "claude", FAKE}
# 9E E3 (pending owner approval): only gpt-oss-20b is measured (8A/8B); the other two are
# fallbacks until the owner's Groq checks confirm them.
DEFAULT_GROQ_MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b")
# 9C Q10, D90: providers that are billed per use, not a free daily quota. The app refuses them
# unless ALLOW_PAID_LLM=true.
PAID_LLM_PROVIDERS = frozenset({"claude", "openai"})
# Groq's free tier: 100 requests a day per model; keep a margin for retries and evals.
SAFE_FREE_DAILY_LLM_CALLS = 90
# 9C2 QA9: the .env.example database password and other obvious ones
WEAK_DB_PASSWORDS = frozenset({"changeme", "change-me", "askdesk", "password", "postgres", ""})


def asyncpg_url(value: str) -> str:
    """The address a hosted PostgreSQL shows (postgresql://...?sslmode=require), in the form
    SQLAlchemy's asyncpg driver needs. Every other address is returned unchanged."""
    if not value.startswith(("postgres://", "postgresql://")):
        return value
    url = make_url("postgresql" + value[value.index("://") :]).set(drivername="postgresql+asyncpg")
    query = dict(url.query)
    query.pop("channel_binding", None)  # libpq only
    if "sslmode" in query:
        query["ssl"] = query.pop("sslmode")
    return url.set(query=query).render_as_string(hide_password=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,  # a bad JWT_SECRET must never be echoed in an error
    )

    # 9C2 QA2: required, no default. A server .env without ENV used to mean "development":
    # every production safety check off and /docs open. Now it refuses to start.
    ENV: Literal["development", "test", "production"]
    LOG_LEVEL: str = "INFO"

    # Required: no defaults.
    # repr=False: a printed Settings (a failing test) must not show the password in the address
    DATABASE_URL: str = Field(repr=False)
    REDIS_URL: str = Field(repr=False)
    JWT_SECRET: SecretStr = Field(min_length=32)

    # AI providers
    LLM_PROVIDERS: Annotated[list[str], NoDecode] = ["ollama"]
    # D100: one model answers every question: the first one of LLM_PROVIDERS. When it is not
    # available the student gets a clear message, not an answer of another, weaker model.
    # Offline mode: LLM_PROVIDERS=ollama. true: the next providers and models are tried too.
    LLM_FALLBACK: bool = False
    EMBED_PROVIDER: Literal["ollama", "cloudflare", "fake"] = "ollama"
    # "none": no email at all, for a demo-only server (guests have no email address).
    EMAIL_PROVIDER: Literal["smtp", "brevo", "none", "fake"] = "smtp"
    # A server without a Celery worker: the API itself runs the retention jobs (SPEC I4).
    RETENTION_IN_API: bool = False
    OLLAMA_BASE_URL: str = "http://host.docker.internal:11434"
    OLLAMA_CHAT_MODEL: str = "qwen2.5:3b"
    OLLAMA_JUDGE_MODEL: str = "llama3.2:3b"
    OLLAMA_EMBED_MODEL: str = "bge-m3"
    EMBED_DIM: int = 1024
    # EMBED_PROVIDER=cloudflare: bge-m3 at Cloudflare Workers AI, for a server too small for
    # Ollama. Only for the public demo (texts leave the server).
    CLOUDFLARE_ACCOUNT_ID: str = Field(default="", pattern=r"^([0-9a-f]{32})?$")
    CLOUDFLARE_API_TOKEN: SecretStr | None = None
    CLOUDFLARE_EMBED_MODEL: str = "@cf/baai/bge-m3"
    GROQ_API_KEY: SecretStr | None = None
    # llama-3.1-8b-instant was retired (HTTP 404 model_not_found, 2026-12-16). gpt-oss-20b
    # answered the owner's 10 questions correctly, Q4 (version test) included.
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    # 9E E3: Groq models tried in order, each its own entry in the chain with its own daily
    # budget (Groq's free tier counts per model and day). Unset: DEFAULT_GROQ_MODELS, unless
    # only GROQ_MODEL is set (then that one model: the old setting stays an alias).
    GROQ_MODELS: Annotated[list[str] | None, NoDecode] = None
    # Calls per Groq model per India day before AskDesk moves to the next model itself
    # (the free tier allows about 100 requests per model and day). 0 = no limit.
    GROQ_PER_MODEL_DAILY_CAP: int = Field(default=95, ge=0)
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str = "gemini-2.0-flash"
    # OpenAI-compatible endpoints (SPEC E1). Ollama's is OLLAMA_BASE_URL + "/v1".
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    # D90: OpenAI and Claude cost money per call, and they get the text of your documents. Both
    # stay off until ALLOW_PAID_LLM=true, and their model names have no default.
    ALLOW_PAID_LLM: bool = False
    OPENAI_API_KEY: SecretStr | None = None
    OPENAI_MODEL: str = ""
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    ANTHROPIC_API_KEY: SecretStr | None = None
    CLAUDE_MODEL: str = ""
    CLAUDE_BASE_URL: str = "https://api.anthropic.com/v1"  # its OpenAI-compatible endpoint
    # Answer generation (SPEC E1, E6)
    LLM_TIMEOUT_SECONDS: float = 180  # a cold local model can take a while to load
    CLOUD_LLM_TIMEOUT_SECONDS: float = 30  # Groq, Gemini (9C2 AN4)
    REWRITE_TIMEOUT_SECONDS: float = 15  # the follow-up rewrite is optional (9C2 AN4)
    # Answer tokens per reply. Reasoning models (Groq gpt-oss) spend hidden reasoning tokens
    # from this budget: 700 once left no room for the answer (Q4, 2026-12-16). qwen2.5:3b
    # stops after ~50 tokens, so a higher cap costs it nothing.
    LLM_MAX_TOKENS: int = 1500
    # D81: how long Groq's models think before an answer ("low", "medium", "high"; empty = the
    # model's own default). With gpt-oss's default (medium) long questions used 2,000 tokens on
    # thinking and the answer was cut; "low" was as right and leaves more room for sources.
    LLM_REASONING_EFFORT: str = "low"
    LLM_TEMPERATURE: float = 0.1
    LLM_RETRIES: int = Field(default=1, ge=0, le=3)  # extra tries per provider, then fallback
    LLM_RETRY_BACKOFF_SECONDS: float = 1.0
    # D86, D102: the free limit per minute is used up: wait this long at most and ask again. A
    # limit per minute never asks for more than 60 seconds. 0 = never wait.
    LLM_BUSY_MAX_WAIT_SECONDS: float = Field(default=60, ge=0, le=90)

    # Search and context (SPEC D2-D4, E3)
    SEARCH_VECTOR_TOP_K: int = 40
    SEARCH_KEYWORD_TOP_K: int = 40
    SEARCH_RRF_K: int = 60
    SEARCH_TOP_N: int = 8
    # Weak search = no keyword match and the best vector match is below this cosine
    # similarity: the LLM is not called (SPEC E3). Re-tuned in Prompt 8A on the eval sets
    # (164 questions, grid 0.40-0.55 x 0.30-0.45): 0.45 / 0.35 blocks 1 of 138 answerable
    # questions (was 4 at 0.50 / 0.40) and still stops both off-topic ones; at 0.40 "best
    # phone under 20000" reached the LLM.
    SEARCH_MIN_SIMILARITY: float = Field(default=0.45, ge=0, le=1)
    # SPEC D5: no chunk has every word -> try an OR of the words; a chunk needs at least
    # SEARCH_OR_MIN_SHARE of them (rounded up). Such a partial match lets the LLM run only
    # when the best vector match is at least SEARCH_MIN_SIMILARITY_ANY. Measured on the eval
    # sets (DECISIONS, Prompt 8A): weight 1.0 lowered pilot hit@5 90.1 -> 88.9, 0.5 kept
    # hit@5 but lowered MRR, 0.0 keeps the ranking and still unblocks 6 of 9 questions. So
    # the OR list only opens the weak-search gate; it does not move the ranking.
    SEARCH_OR_FALLBACK: bool = True
    SEARCH_OR_WEIGHT: float = Field(default=0.0, ge=0, le=1)  # RRF weight of an OR-only list
    SEARCH_OR_MIN_SHARE: float = Field(default=0.5, ge=0, le=1)
    SEARCH_MIN_SIMILARITY_ANY: float = Field(default=0.35, ge=0, le=1)
    # SPEC D7: correct misspelled question words against the workspace vocabulary (pg_trgm
    # similarity for 2-edit corrections of 7+ letter words; 1 edit is always allowed).
    TYPO_CORRECTION: bool = True
    TYPO_MIN_SIMILARITY: float = Field(default=0.45, ge=0, le=1)
    # SPEC D6: an LLM rewrites a messy question into a clean query + 2-3 variants. Built and
    # measured in Prompt 8A, then switched OFF: no variant beat "no rewrite" (pilot hit@5
    # 95.1 / MRR 0.831; best variant, rewrite only when the first search is unsure, weight
    # 0.5: 95.1 / 0.820) and it costs a Groq request on about half the questions. The demo
    # set's blocked questions went 4 -> 1 with it. See DECISIONS (Prompt 8A, D6).
    QUERY_REWRITE: bool = False
    QUERY_REWRITE_SKIP_CLEAN: bool = True  # not for short questions the documents know
    QUERY_REWRITE_WEIGHT: float = Field(default=0.5, ge=0, le=1)  # RRF weight of rewrites
    QUERY_REWRITE_ONLY_IF_UNSURE: bool = True  # rewrite only after an unsure first search
    QUERY_REWRITE_UNSURE_BELOW: float = Field(default=0.60, ge=0, le=1)  # best similarity
    SEARCH_REWRITE_PROVIDERS: Annotated[list[str], NoDecode] = ["groq", "ollama"]
    # SPEC J1: the reverse proxy in front of the API (Caddy). X-Forwarded-For is trusted only
    # from these addresses or networks; empty = no proxy (dev). Required in production.
    TRUSTED_PROXY_IPS: Annotated[list[str], NoDecode] = []
    # the same model as the last GROQ_MODELS entry: it SHARES that daily counter (ModelBudget
    # counts per model), so search rewrites use part of qwen's budget for answers
    SEARCH_REWRITE_GROQ_MODEL: str = "qwen/qwen3.8-27b"
    SEARCH_REWRITE_TIMEOUT_SECONDS: float = 20
    # SPEC D12: closest documents shown after "not found" need at least this similarity
    SUGGEST_MIN_SIMILARITY: float = Field(default=0.40, ge=0, le=1)
    LLM_RERANK: bool = False  # LLM picks the best 8 of the top 20 (tried in Prompt 8A)
    DOCUMENT_CATALOG: bool = True  # SPEC D13: list questions also get the document catalog
    RELATIVE_DATES: bool = True  # SPEC D10: resolve today/tomorrow/next week before search
    GLOSSARY_EXPANSION: bool = True  # SPEC D8: also search with the meanings of abbreviations
    HNSW_EF_SEARCH: int = 100
    # 9C2 SE4: index entries the iterative HNSW scan may visit (dead rows count too)
    HNSW_MAX_SCAN_TUPLES: int = Field(default=50_000, ge=1_000)
    HNSW_SCAN_MEM_MULTIPLIER: int = Field(default=4, ge=1, le=64)  # x work_mem (4 MB)
    # Below this many chunks in a workspace the vector search is exact (a scan); above it the
    # HNSW index is used (9C2 SE4). The pilot has ~900 chunks.
    VECTOR_EXACT_BELOW: int = Field(default=20_000, ge=0)
    # D81: our own estimate runs about a third below the model's count, and Groq's free plan
    # takes 8,000 tokens a minute, prompt and reserved answer (LLM_MAX_TOKENS) together: with
    # the 900 of the prompt itself, more than this would be refused.
    CONTEXT_TOKEN_BUDGET: int = 3800
    # D81: read the best documents completely when they fit the budget, and more of a long
    # one than its two best pieces (services/rag/context/reading.py).
    READ_WHOLE_DOCUMENTS: bool = True
    # At most this many chunks of one document in the answer context (owner, 2026-12-16):
    # one long document (the AY 2025-26 calendar had 5 of 8 sources in Q4) must not crowd
    # out short circulars. The freed places go to the next documents in the ranking.
    CONTEXT_MAX_CHUNKS_PER_DOC: int = Field(default=2, ge=1)
    # The ranking itself follows that rule (extra chunks move down, SPEC D9 row chunks).
    SEARCH_DIVERSIFY: bool = True
    # D80: the staff "why this answer?" view (POST /debug/ask). On in development; in
    # production only when set to true. Members and guests can never use it.
    RAG_DEBUG: bool = False
    # D80 (owner's failed questions, 22 Dec 2026), read from the question's words, no LLM:
    # FOCUS: other academic years last, documents named in the question first.
    # PARTS: each part of a question with several is searched on its own too.
    SEARCH_FOCUS: bool = True
    SEARCH_PARTS: bool = True
    # Which app/services/rag/prompts/answer_v<N>.txt answers use (SPEC E2); saved with every answer.
    # answer-v6 (9C2 ST1/ST2: v4 + "show the working" + "Not in the documents: ..." line) is
    # measured against v4 on local Ollama before it can become the default (DECISIONS D46).
    # answer-v7 (D80): every part of the question, documents that disagree, day counts.
    # answer-v8 (D81): any kind of document: tables, sums, summaries, amendments.
    ANSWER_PROMPT_VERSION: str = Field(default="answer-v11", pattern=r"^answer-v\d+$")
    REWRITE_HISTORY_MESSAGES: int = 6  # earlier messages shown to the follow-up rewrite

    # Question limits (SPEC E5). Days are counted in Asia/Kolkata.
    QUESTION_MAX_CHARS: int = 500
    MEMBER_ASK_PER_MINUTE: int = 10
    # Questions a day per account; 0 = no limit (owner, 2026-12-23, D82; it was 15).
    MEMBER_ASK_PER_DAY: int = Field(default=0, ge=0)
    GUEST_ASK_PER_MINUTE: int = 5  # per IP
    GUEST_ASK_PER_DAY: int = 30  # per IP
    # Verified answers (SPEC F3, E5, E6): served for a near-identical question only.
    # Tuned with bge-m3 on 20 pairs (tests/data/verified_match_pairs.json): near-miss pairs
    # ("DBMS exam" / "DBMS lab exam", "3 Nov" / "4 Nov") reach 0.946, near-identical
    # rewordings start at 0.982. A number check runs as well (docs/DECISIONS.md D11).
    VERIFIED_MATCH_MIN_SIMILARITY: float = Field(default=0.965, ge=0, le=1)
    # 9C C2: publishing a document flags approved verified answers whose question is at least
    # this close to one of its chunks (a corrigendum is a new document, not a new version).
    # Measured on the demo eval set (DECISIONS D41).
    VERIFIED_STALE_MIN_SIMILARITY: float = Field(default=0.55, ge=0, le=1)
    # "Ask a coordinator" per user per day (SPEC F1): staff time is the scarce resource.
    ESCALATIONS_PER_DAY: int = 10
    FEEDBACK_PER_DAY: int = 300  # SPEC G1: thumbs per user and day (changes count too)

    # Email
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USER: str = ""
    SMTP_PASSWORD: SecretStr | None = None
    # STARTTLS + login (Gmail: true, port 587). Off for Mailpit. The password is only ever
    # sent after TLS is on.
    SMTP_STARTTLS: bool = False
    # EMAIL_PROVIDER=brevo: real emails through Brevo's HTTPS API (DECISIONS D79).
    BREVO_API_KEY: SecretStr | None = None
    EMAIL_FROM: str = "AskDesk <no-reply@askdesk.local>"

    APP_BASE_URL: str = "http://localhost:5173"
    # LLM CALLS per workspace per day (a follow-up rewrite counts too); after that only
    # verified answers (SPEC E5). 9C Q1-Q2 (pending owner approval): Groq's free tier allows
    # ~40 answers a day per model and every workspace shares one key, so there is also one
    # global cap; the public demo has its own, smaller cap.
    DAILY_REQUEST_CAP: int = 35
    LLM_GLOBAL_DAILY_CAP: int = 80
    DEMO_DAILY_CAP: int = 10

    # Accounts and sessions (SPEC A2-A8)
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 7
    VERIFY_TOKEN_HOURS: int = 24
    RESET_TOKEN_MINUTES: int = 30
    GUEST_SESSION_MINUTES: int = 120
    # Secure cookies need HTTPS. Browsers allow them on http://localhost, but not on a
    # phone that opens http://<laptop-ip>:5173; set COOKIE_SECURE=false only for that.
    COOKIE_SECURE: bool = True
    # The browser sees the API under this prefix (Vite and Caddy strip it). The refresh
    # cookie is limited to <prefix>/auth so it is not sent with every request.
    API_PATH_PREFIX: str = "/api"
    DEMO_WORKSPACE_SLUG: str = "demo"
    # 9F Part 4: the demo's own "today" (its fictional circulars are dated around it), so
    # "tomorrow" and "upcoming" answers in the demo stay right for years. Empty: the real date.
    DEMO_TODAY: dt.date | None = dt.date(2026, 12, 17)
    # 9E E5: the public server hosts only the demo; a private (pilot) workspace next to it in
    # production stops the app unless this is turned on on purpose.
    ALLOW_PRIVATE_WORKSPACES: bool = False
    # Login security (SPEC A11-A14)
    MAX_SESSIONS_PER_USER: int = Field(default=3, ge=1, le=20)  # a 4th login ends the oldest
    DEVICE_COOKIE_DAYS: int = 400  # the longest cookie life browsers accept
    REAUTH_MINUTES: int = 5  # dangerous actions need the password entered this recently
    # TOTP 2FA (SPEC A10). The secrets are encrypted at rest with this Fernet key (.env).
    TOTP_ENCRYPTION_KEY: SecretStr = SecretStr(DEV_TOTP_ENCRYPTION_KEY)
    TOTP_ISSUER: str = "AskDesk"
    TWOFA_PENDING_MINUTES: int = 5  # password OK -> this long to enter the code
    TWOFA_LIMIT_PER_MINUTE: int = 5  # code attempts per IP + user (failures also lock out)

    # Rate limits (SPEC A6, A8)
    LOGIN_LIMIT_PER_MINUTE: int = 5  # per IP + email
    SIGNUP_LIMIT_PER_MINUTE: int = 3  # per IP
    RESET_LIMIT_PER_MINUTE: int = 3  # per IP
    LOCKOUT_FAILURES: int = 10  # per email + IP (9C Q8)
    EMAIL_LOCKOUT_FAILURES: int = 50  # per email from all IPs together, in an hour (9C Q8)
    LOCKOUT_MINUTES: int = 15
    LOGIN_IP_LIMIT_PER_MINUTE: int = 20  # per IP whatever the email (9C Q5)
    # 9C Q4: emails anyone can trigger (sign-up, reset, resend): 1 per address per 10 minutes,
    # and EMAIL_DAILY_CAP a day in total (Gmail allows ~500). Over: still 202, no email.
    EMAIL_PER_ADDRESS_MINUTES: int = Field(default=10, ge=0)
    EMAIL_DAILY_CAP: int = Field(default=300, ge=1)
    # 9C2 AC5: sign-up and reset answer after at least this long, so the time does not tell
    # whether the email has an account (a real one does more work: token, email queue).
    EMAIL_RESPONSE_FLOOR_MS: int = Field(default=400, ge=0, le=5000)
    GUEST_SESSIONS_PER_IP_PER_HOUR: int = 5
    CSP_REPORTS_PER_MINUTE: int = 20  # per IP (SPEC I2: POST /csp-report has no login)

    # Documents and ingestion (SPEC B1, C1, C3, C5)
    STORAGE_DIR: str = "/data/uploads"  # files on the server disk (DECISIONS: no cloud storage)
    UPLOAD_MAX_MB: int = 20
    UPLOAD_MAX_PAGES: int = 300
    CHUNK_TOKENS: int = 400
    CHUNK_OVERLAP_TOKENS: int = 60
    CHUNK_MIN_WORDS: int = 12  # smaller chunks are merged; pages with fewer are skipped
    TABLE_ROW_CHUNKS: bool = True  # SPEC D9: each table row also as its own chunk
    TABLE_ROW_PARENTS: bool = True  # SPEC D9: the answer gets the chunk around the row
    # DECISIONS D14: a note when a cited source prints a date with the wrong weekday
    DATE_CHECK: bool = True
    EMBED_BATCH_SIZE: int = 16  # small batches keep Ollama's memory use low on 8 GB RAM
    EMBED_TIMEOUT_SECONDS: float = 120
    INGEST_SOFT_TIME_LIMIT_SECONDS: int = 300
    INGEST_MAX_RETRIES: int = 3
    # OCR for scanned pages (SPEC C6): Tesseract, only on pages with no selectable text.
    OCR_ENABLED: bool = True
    OCR_DPI: int = Field(default=300, ge=72, le=300)  # 300 DPI max keeps RAM low
    OCR_LANGUAGE: str = "eng"
    OCR_PAGE_TIMEOUT_SECONDS: float = 60
    SENTRY_DSN: str = ""

    # Retention (SPEC I4, Celery Beat). Periods pending owner approval (DECISIONS D33).
    RETENTION_DAYS: int = Field(default=180, ge=1)  # questions, answers, feedback, escalations
    AUDIT_RETENTION_DAYS: int = Field(default=365, ge=30)
    GUEST_RETENTION_HOURS: int = Field(default=24, ge=1)  # after the demo session ended
    SESSION_RETENTION_DAYS: int = Field(default=30, ge=1)  # ended device sessions
    TOKEN_RETENTION_DAYS: int = Field(default=7, ge=1)  # used/expired email tokens
    RETENTION_BATCH_SIZE: int = Field(default=1000, ge=1, le=10_000)

    @field_validator("GROQ_MODELS", mode="before")
    @classmethod
    def _split_models(cls, value: object) -> object:
        if isinstance(value, str):
            return [m.strip() for m in value.split(",") if m.strip()] or None
        return value

    @property
    def groq_models(self) -> list[str]:
        if self.GROQ_MODELS:
            return list(self.GROQ_MODELS)
        if "GROQ_MODEL" in self.model_fields_set:
            return [self.GROQ_MODEL]
        return list(DEFAULT_GROQ_MODELS)

    @field_validator("TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def _proxy_networks(cls, value: object) -> object:
        import ipaddress

        items = value.split(",") if isinstance(value, str) else value
        out = [str(v).strip() for v in items or [] if str(v).strip()]
        for item in out:
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"TRUSTED_PROXY_IPS: {item!r} is not an IP address or network"
                ) from exc
        return out

    @field_validator("LLM_PROVIDERS", "SEARCH_REWRITE_PROVIDERS", mode="before")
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
    def _paid_only_on_purpose(self) -> "Settings":
        paid = sorted(set(self.LLM_PROVIDERS) & PAID_LLM_PROVIDERS)
        if paid and not self.ALLOW_PAID_LLM:
            raise ValueError(
                f"{paid} cost money for every call. Set ALLOW_PAID_LLM=true to use them"
            )
        return self

    @field_validator("SEARCH_REWRITE_PROVIDERS")
    @classmethod
    def _check_rewrite_providers(cls, value: list[str]) -> list[str]:
        unknown = set(value) - {"groq", "ollama", FAKE}  # never Gemini (private data)
        if unknown:
            raise ValueError(f"unknown search rewrite providers: {sorted(unknown)}")
        return value

    @model_validator(mode="after")
    def _no_fakes_in_production(self) -> "Settings":
        if self.ENV == "production" and self.fake_providers():
            raise ValueError(
                f"fake providers are not allowed when ENV=production: {self.fake_providers()}"
            )
        return self

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _hosted_database_url(cls, value: object) -> object:
        return asyncpg_url(value) if isinstance(value, str) else value

    @field_validator("TOTP_ENCRYPTION_KEY", mode="before")
    @classmethod
    def _empty_totp_key_means_unset(cls, value: object) -> object:
        # `TOTP_ENCRYPTION_KEY=` (empty, as in .env.example) = not set: the dev key, which
        # production refuses (_no_dev_totp_key_in_production).
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEV_TOTP_ENCRYPTION_KEY
        # Hosts that generate secrets use plain base64 (+ and /); Fernet needs - and _.
        return value.translate(str.maketrans("+/", "-_")) if isinstance(value, str) else value

    @field_validator("TOTP_ENCRYPTION_KEY")
    @classmethod
    def _check_totp_key(cls, value: SecretStr) -> SecretStr:
        try:
            raw = base64.urlsafe_b64decode(value.get_secret_value().encode())
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise ValueError("TOTP_ENCRYPTION_KEY must be a Fernet key (32 url-safe base64 bytes)")
        return value

    @model_validator(mode="after")
    def _no_dev_totp_key_in_production(self) -> "Settings":
        if (
            self.ENV == "production"
            and self.TOTP_ENCRYPTION_KEY.get_secret_value() == DEV_TOTP_ENCRYPTION_KEY
        ):
            raise ValueError(
                "TOTP_ENCRYPTION_KEY is the dev key: set a real key in .env when ENV=production"
            )
        return self

    @model_validator(mode="after")
    def _real_settings_in_production(self) -> "Settings":
        """Found in the 9B.8 recheck: production started with dev placeholders and only failed
        later (emails never sent, links to localhost). Refuse them at startup instead."""
        if self.ENV != "production":
            return self
        problems = []
        if "change-me" in self.JWT_SECRET.get_secret_value():
            problems.append("JWT_SECRET is the .env.example placeholder")
        if self.EMAIL_PROVIDER == "smtp":
            if self.SMTP_HOST.strip().lower() in {"localhost", "127.0.0.1", "mailpit", ""}:
                problems.append("SMTP_HOST is a local mail catcher")
            if not self.SMTP_USER or not self.SMTP_PASSWORD:
                problems.append("SMTP_USER and SMTP_PASSWORD are needed")
            # Prompt 10 prep: the placeholders of the example files
            password = self.SMTP_PASSWORD.get_secret_value() if self.SMTP_PASSWORD else ""
            if self.SMTP_USER.startswith("your-") or password.startswith("your-"):
                problems.append("SMTP_USER or SMTP_PASSWORD is an example placeholder")
        if self.EMAIL_PROVIDER == "none" and self.ALLOW_PRIVATE_WORKSPACES:
            problems.append("EMAIL_PROVIDER=none is only for the public demo")
        if self.EMAIL_PROVIDER == "brevo":
            key = self.BREVO_API_KEY.get_secret_value() if self.BREVO_API_KEY else ""
            if not key or key.startswith("your-"):
                problems.append("BREVO_API_KEY is empty or the .env.example placeholder")
        if self.EMAIL_PROVIDER not in (FAKE, "none") and ".local" in self.EMAIL_FROM.lower():
            problems.append("EMAIL_FROM is the dev sender address")
        if "your-name" in self.APP_BASE_URL.lower():
            problems.append("APP_BASE_URL is the example placeholder (your-name...)")
        if any(h in self.APP_BASE_URL.lower() for h in ("localhost", "127.0.0.1")):
            problems.append("APP_BASE_URL points to this computer (email links would break)")
        # 9C2 QA9
        if self.EMAIL_PROVIDER == "smtp" and self.SMTP_USER and not self.SMTP_STARTTLS:
            problems.append("SMTP_STARTTLS=false with a login (the password would go unencrypted)")
        db_password = make_url(self.DATABASE_URL).password or ""
        if db_password.lower() in WEAK_DB_PASSWORDS:
            problems.append("DATABASE_URL uses the example database password")
        for name, provider in (
            ("GROQ_API_KEY", "groq"),
            ("GEMINI_API_KEY", "gemini"),
            ("OPENAI_API_KEY", "openai"),
            ("ANTHROPIC_API_KEY", "claude"),
        ):
            secret = getattr(self, name)
            value = secret.get_secret_value() if secret is not None else ""
            if provider in self.LLM_PROVIDERS and (not value or value.startswith("your-")):
                problems.append(f"{name} is empty or the .env.example placeholder")
        if self.EMBED_PROVIDER == "cloudflare":
            token = self.CLOUDFLARE_API_TOKEN
            if not self.CLOUDFLARE_ACCOUNT_ID or not (token and token.get_secret_value()):
                problems.append("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are needed")
            if self.ALLOW_PRIVATE_WORKSPACES:
                problems.append("EMBED_PROVIDER=cloudflare is only for the public demo")
        if not self.TRUSTED_PROXY_IPS:
            problems.append(
                "TRUSTED_PROXY_IPS is empty (behind Caddy every visitor would share one IP for"
                " the per-IP limits)"
            )
        # 9C Q10
        if not self.COOKIE_SECURE:
            problems.append("COOKIE_SECURE=false (session cookies would travel without HTTPS)")
        if not self.APP_BASE_URL.lower().startswith("https://"):
            problems.append("APP_BASE_URL is not https:// (links and cookies need HTTPS)")
        if not set(self.LLM_PROVIDERS) & PAID_LLM_PROVIDERS:
            for name in ("DAILY_REQUEST_CAP", "LLM_GLOBAL_DAILY_CAP", "DEMO_DAILY_CAP"):
                if getattr(self, name) > SAFE_FREE_DAILY_LLM_CALLS:
                    problems.append(
                        f"{name} is above the free Groq budget ({SAFE_FREE_DAILY_LLM_CALLS} calls"
                        " a day); add a paid provider to LLM_PROVIDERS first"
                    )
        if problems:
            raise ValueError("not allowed when ENV=production: " + "; ".join(problems))
        return self

    @property
    def rag_debug_on(self) -> bool:
        return self.RAG_DEBUG or self.ENV != "production"

    def fake_providers(self) -> list[str]:
        """Names of the settings that point at a fake provider."""
        found = []
        if FAKE in self.LLM_PROVIDERS:
            found.append("LLM_PROVIDERS")
        if FAKE in self.SEARCH_REWRITE_PROVIDERS:
            found.append("SEARCH_REWRITE_PROVIDERS")
        if self.EMBED_PROVIDER == FAKE:
            found.append("EMBED_PROVIDER")
        if self.EMAIL_PROVIDER == FAKE:
            found.append("EMAIL_PROVIDER")
        return found


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
