# AskDesk Handbook Notes

## P2.1 API skeleton (app factory, settings, JSON logs, request IDs, error format, /health)
**Why:** Every later feature needs one place to read config, one log format and one error shape.
**How it works:**
- `create_app()` builds the FastAPI app. It loads `Settings` first; if a required value (DATABASE_URL, REDIS_URL, JWT_SECRET) is missing, pydantic raises and the app does not start. `hide_input_in_errors` keeps a bad secret out of the error text.
- `RequestContextMiddleware` (pure ASGI, safe for streaming) picks a request_id, binds it to structlog, adds the `X-Request-ID` header, writes one access-log line, and turns any crash into a clean 500.
- Error handlers turn 404/405/422/HTTP errors and our own `AppError` into `{"error":{"code","message","request_id"}}`. The 422 message names the field but never echoes the input.
- structlog renders JSON; uvicorn's own logs go through the same renderer.
**Files:** `apps/api/app/main.py` (`create_app`), `app/core/config.py` (`Settings`, `get_settings`), `app/core/logging.py` (`configure_logging`), `app/core/request_context.py` (`RequestContextMiddleware`), `app/core/errors.py` (`AppError`, `register_error_handlers`), `app/api/health.py`.
**Tests:** `tests/test_health.py`, `tests/test_errors.py`, `tests/test_settings.py` (missing values, short secret not echoed, bad provider names, bad ENV).
**Interview Qs:**
1. *Why a pure ASGI middleware instead of `@app.middleware("http")`?* The decorator style (BaseHTTPMiddleware) wraps the response body and has known problems with streaming and context variables. Pure ASGI just wraps `send`, so it works with SSE later.
2. *Why catch 500s in the middleware, not in an exception handler?* Starlette runs the `Exception` handler in the outermost middleware, outside ours, so the response would miss the `X-Request-ID` header. Catching inside our middleware keeps the header and the log line together.

## P2.6 Local .env with random secrets (done before 2.2 because the database needs a password)
**Why:** Secrets must never be typed into chat, printed, or committed (rule 5). A script makes strong random values and writes them straight into `.env`.
**How it works:** `scripts/make_env.py` copies `.env.example`, replaces `POSTGRES_PASSWORD` and `JWT_SECRET` with values from Python's `secrets` module, and puts the same password into `DATABASE_URL`. It prints only the key names. It refuses to overwrite an existing `.env`, because the Postgres volume already uses the old password.
**Files:** `apps/api/scripts/make_env.py` (`build_env`, `main`), `.env.example` (new POSTGRES_USER/DB/PASSWORD keys).
**Tests:** `tests/test_make_env.py`: values are random and different each run, the password matches inside DATABASE_URL, nothing secret is printed, an existing `.env` is never overwritten.
**Interview Qs:**
1. *Why `secrets` and not `random`?* `random` is a predictable generator meant for simulations. `secrets` uses the operating system's cryptographic generator, so values can't be guessed.
2. *Why hex for the database password?* It goes inside a URL. Hex has only 0-9 and a-f, so no character needs URL escaping.

## P2.2 Database: async SQLAlchemy models + Alembic migration for every SPEC table
**Why:** All later features store data. The schema itself blocks some bugs, so they can't happen even if app code is wrong.
**How it works:**
- 14 tables: workspaces, users, refresh_tokens, email_tokens, documents, chunks, conversations, messages, feedback, escalations, verified_answers, verified_answer_sources, feature_flags, audit_logs. Every table except `workspaces` has a NOT NULL `workspace_id` (SPEC A1).
- `chunks.embedding` is `vector(1024)` with an HNSW cosine index; `chunks.tsv` is a generated `tsvector` (from `embed_text`) with a GIN index. Postgres fills `tsv` by itself.
- Rules enforced by the database: a published document must have `doc_date` (B4); only one published version per version group (B5, partial unique index); no duplicate file per workspace (B1); no self-approval of verified answers (F2); valid roles/statuses; lowercase emails.
- `messages → verified_answers → escalations → messages` is a cycle, so that one foreign key is added at the end of the migration (`use_alter=True`).
- Migration `0001` creates the `vector` extension first and drops it on downgrade.
- Runs inside Docker: Windows Smart App Control blocks SQLAlchemy's compiled files on the laptop, so pytest and alembic run in the `api` container.
**Files:** `apps/api/app/db/base.py` (`Base`, mixins, `EMBED_DIM`), `app/db/session.py` (`make_engine`, `get_session`), `app/models/*.py`, `migrations/env.py`, `migrations/versions/0001_initial_schema.py`, `alembic.ini`, `Dockerfile`, `docker-compose.yml` (postgres, redis, api).
**Tests:** `tests/test_migrations.py` (fresh DB: upgrade → downgrade → upgrade; models match migration; indexes; vector(1024); generated tsv; workspace_id everywhere), `tests/test_models.py` (rollback isolation, keyword + vector search, and each DB rule with a negative test).
**Interview Qs:**
1. *Why HNSW and not IVFFlat?* HNSW needs no training step and gives good recall even on a small or empty table. IVFFlat must be built after data exists, and its lists must be tuned.
2. *Why a generated tsvector column instead of computing it in Python?* Postgres keeps it in sync on every insert and update, so it can never be stale, and the GIN index can use it directly.

## P2.3 Test setup: test database, rollback per test, fakes, production guard
**Why:** Tests must run offline, fast and repeatably (rule 2). Fakes must never reach production.
**How it works:**
- `conftest.py` uses a separate DB (`<db>_test`). It is dropped, recreated and migrated once per run. It refuses to drop any DB whose name doesn't look like a test DB.
- `db_session` opens a connection, starts a transaction, and binds the session with `join_transaction_mode="create_savepoint"`, so even a `commit()` in app code is rolled back after the test. `db_client` is an httpx `AsyncClient` whose requests use that session.
- `FakeLLM` returns queued replies (or a default), streams in small pieces (even mid-word), records calls, and can fail the first N calls. `FakeEmbedder` hashes words into 1024 slots, so similar texts get similar vectors. `FakeEmailSender` keeps an outbox.
- Guard: `Settings` rejects `fake` providers when `ENV=production`. `providers.factory` checks again (for settings built without validation), and `create_app` calls the same check at startup.
**Files:** `apps/api/app/providers/base.py` (interfaces), `fakes.py`, `factory.py` (`ensure_no_fakes_in_production`, `get_llm_clients`, `get_embedder`, `get_email_sender`), `tests/conftest.py`, `tests/factories.py`.
**Tests:** `tests/test_fakes.py`, `tests/test_production_guard.py` (each fake setting in production fails; factories and `create_app` also refuse; real providers pass).
**Interview Qs:**
1. *Why a savepoint instead of just rolling back the session?* App code calls `commit()`. Without a savepoint that commit would end the outer transaction and the data would stay. With `create_savepoint`, commit only releases a savepoint inside the outer transaction, which the fixture rolls back.
2. *Why check for fakes in two places?* Settings validation can be skipped (`model_construct`, or a value changed after startup). The factory check runs right where a provider is built, so a fake can't slip through either way.

## P2.4 Web app skeleton (Vite + React + TypeScript + Tailwind + Vitest)
**Why:** The base for every screen in SPEC K. Phone-first from day one (K2).
**How it works:**
- Vite 8 dev server with React and the Tailwind v4 Vite plugin (`@import 'tailwindcss'` in `index.css`, no config file needed).
- `proxy.ts` sends `/api/...` to the API with the `/api` prefix removed (`/api/health` → `/health`). The target comes from `VITE_API_PROXY_TARGET` (Docker: `http://api:8000`). In production Caddy will do the same, so the browser always calls same-origin `/api` URLs: no CORS needed.
- `VITE_USE_POLLING=true` turns on polling, because Docker on Windows does not pass file-change events into containers.
- Placeholder page: one centered column, `min-h-dvh` (correct height on phone browsers), bigger heading on wider screens.
**Files:** `apps/web/vite.config.ts`, `apps/web/proxy.ts` (`apiProxy`, `stripApiPrefix`), `src/App.tsx`, `src/main.tsx`, `src/test/setup.ts`.
**Tests:** `src/App.test.tsx` (heading and one `main` landmark), `proxy.test.ts` (prefix stripping, and `/apidocs` is not proxied).
**Interview Qs:**
1. *Why proxy `/api` instead of calling `http://localhost:8000` from the browser?* Same origin means cookies just work (httpOnly, SameSite=Lax) and no CORS rules are needed. Production uses the same layout through Caddy.
2. *Why `min-h-dvh` and not `min-h-screen`?* On phones, `100vh` includes the area behind the browser's address bar, so content gets hidden. `dvh` follows the visible height.

## P2.5 Dev Docker Compose (postgres, redis, mailpit, api, worker, web)
**Why:** One command (`docker compose up`) starts everything, the same way on every machine. Low memory (D10): about 410 MB for the whole stack.
**How it works:**
- `postgres` (pgvector/pgvector:pg16) and `redis:7-alpine` with health checks; `api` and `worker` wait for them.
- `api` runs `alembic upgrade head`, then uvicorn with `--reload` (polling through `WATCHFILES_FORCE_POLLING`, watching only `app/` and `migrations/`).
- `worker` runs Celery (prefork, concurrency 1) under `watchfiles`, so it restarts when Python files change. JSON-only messages (no pickle), `acks_late`, prefetch 1.
- `mailpit` catches every email: inbox at http://localhost:8025.
- `web` runs the Vite dev server with polling and `VITE_API_PROXY_TARGET=http://api:8000`. `node_modules` lives in an anonymous volume, so the Windows copy is never used in Linux.
- No Ollama container: `host.docker.internal:11434` reaches the laptop's Ollama.
- Every port is bound to 127.0.0.1, so nothing is exposed to the Wi-Fi network.
- `infra/certs/*.crt` (optional, git-ignored) is trusted inside both images. That fixes AVG's HTTPS scanning, which breaks `uv`/`npm` downloads in containers.
**Files:** `docker-compose.yml`, `apps/api/Dockerfile`, `apps/web/Dockerfile`, `apps/api/app/worker.py` (`make_celery`, `celery_app`, `ping`).
**Tests:** `tests/test_worker.py` (ping task runs and is registered; broker from settings; JSON only; acks_late). Checked by hand: `/api/health` through the web proxy, the worker ran a real `system.ping` job, API hot reload, containers reach Ollama.
**Interview Qs:**
1. *Why `accept_content=["json"]` in Celery?* Pickle can run code while it loads data. If someone could write to Redis, a pickle message could take over the worker. JSON is plain data.
2. *Why bind ports to 127.0.0.1?* `"5432:5432"` listens on every network interface, so anyone on the same Wi-Fi could try the database. `127.0.0.1:` keeps it reachable only from the laptop.

## P2.7 OpenAPI export without a server (+ role-matrix test started)
**Why:** The web app will generate its TypeScript API types from `openapi.json` (openapi-typescript). The role matrix (rule 4) needs a list of every endpoint.
**How it works:**
- `python -m app.export_openapi` builds the app with placeholder settings (no .env, DB or Redis needed), calls `app.openapi()` and writes `apps/api/openapi.json`. No uvicorn and no network.
- A test fails when the committed `openapi.json` is out of date, so the frontend types can't drift from the API.
- `tests/test_role_matrix.py` reads every endpoint from the OpenAPI schema and fails if one has no row in `MATRIX`. Right now only anonymous requests are tested; the logged-in roles join when login exists.
- Note: FastAPI 0.168 wraps included routers in a private `_IncludedRouter`, so `app.routes` no longer lists endpoints. The OpenAPI schema is the stable public list.
**Files:** `apps/api/app/export_openapi.py` (`build_schema`, `render`, `main`), `apps/api/openapi.json`, `tests/test_role_matrix.py` (`MATRIX`, `api_endpoints`).
**Tests:** `tests/test_export_openapi.py` (works without a server; writes the file; no settings values leak; committed file is up to date), `tests/test_role_matrix.py` (unlisted endpoint is caught; no stale rows; every role listed).
**Interview Qs:**
1. *Why commit the generated `openapi.json`?* The frontend build and its type generation then need no running API, and a diff in a pull request shows exactly how the API contract changed.
2. *How does the role-matrix test protect you?* It finds endpoints from the schema, not from a list someone has to remember to update. A new endpoint without a row fails CI, so nobody can forget to decide who may call it.

## P2.8 GitHub Actions CI
**Why:** Every push is checked on a clean Linux machine, so "works on my laptop" problems are caught early.
**How it works:**
- `api` job: Postgres (pgvector/pgvector:pg16) and Redis run as service containers. uv installs the locked dependencies (`--frozen`), then `ruff check`, `ruff format --check` and pytest run. The tests create their own `askdesk_test` DB from `DATABASE_URL`.
- `web` job: Node 24, `npm ci`, Vitest, then `npm run build` (TypeScript check + Vite build).
- `permissions: contents: read` (least privilege); `concurrency` cancels old runs on the same branch. No secrets are needed: tests use fakes.
**Files:** `.github/workflows/ci.yml`.
**Tests:** CI runs every test listed above.
**Interview Qs:**
1. *Why `uv sync --frozen`?* It installs exactly what `uv.lock` says and fails if the lock is out of date, so CI never tests different versions than the ones you committed.
2. *Why `permissions: contents: read`?* The default token can write to the repo. If a dependency or step were compromised, a read-only token limits the damage.

## P3.1 Seed command: pilot workspace, first admin, public demo workspace (SPEC A1)
**Why:** Signup needs a workspace with an allowed email domain, and someone must be admin from day one. "Try the demo" needs a demo workspace.
**How it works:**
- `python -m app.seed --slug .. --name .. --domain .. --admin-email ..` checks the input (slug format, admin email must use the domain), then asks for the admin password twice with `getpass` (hidden typing). The password is never printed, logged or passed on the command line.
- It creates only what is missing and never changes what exists, so running it twice is safe. A slug that exists with a different domain stops the command.
- The admin is created active and verified. The demo workspace has `is_demo=true` and no email domain (nobody can sign up there; visitors get guest sessions).
- Note: the prompt calls the flag `is_public_demo`; the column from Prompt 2 is `is_demo`. Same meaning, so no migration.
- Shared helpers in `app/core/security.py`: Argon2id hashing (`hash_password`, `verify_password` with a dummy hash so unknown emails cost the same time), random tokens stored as SHA-256 (`new_token`, `hash_token`), access JWTs (`create_access_token`, `decode_access_token`: HS256 only, audience, required claims).
**Files:** `apps/api/app/seed.py` (`check_input`, `ask_password`, `run_seed`, `main`), `app/core/security.py`, `app/core/config.py` (new account settings).
**Tests:** `tests/test_seed.py` (creates all three; second run changes nothing and does not ask for a password; bad input; password asked twice and never printed), `tests/test_security.py` (Argon2id, wrong/missing hash, email format, token hashing, expired/forged/`alg=none`/wrong-type JWTs).
**Interview Qs:**
1. *Why `getpass` instead of a `--password` argument?* Command-line arguments end up in shell history and in the process list, where other users can see them. `getpass` reads from the terminal without echoing.
2. *Why verify against a dummy hash when the email is unknown?* Argon2 is slow on purpose. If unknown emails returned at once, an attacker could time the responses to find out which emails have accounts.

## P3.2 Email through Celery: SMTP sender for Mailpit and Gmail (SPEC A2, A5)
**Why:** Sending email can take seconds or fail. The API should answer at once and let a background worker send (and retry) the email.
**How it works:**
- The API calls a `Mailer`. With `EMAIL_PROVIDER=smtp` that is `CeleryMailer`, which queues the `email.send` task (`.delay()` runs in a thread so the event loop never blocks). In tests (`EMAIL_PROVIDER=fake`) it is the `FakeEmailSender`, so tests stay offline.
- The worker runs `send_email`: it builds the sender from settings and sends. Network/SMTP errors (`OSError`) are retried with backoff, up to 5 times.
- `SmtpEmailSender` uses `smtplib`. `SMTP_STARTTLS=true` (Gmail) turns on TLS before login; the password is never sent over a plain connection. Mailpit needs neither.
- Links put the token after `#` (`/verify-email#token=...`). The browser never sends the part after `#` to a server, so tokens do not end up in access logs. The log line shows only a masked address (`r***@college.edu`) and never the body.
**Files:** `app/services/mail.py` (`CeleryMailer`, `make_mailer`, message texts), `app/tasks/email.py` (`send_email`, `mask_email`), `app/providers/smtp.py` (`SmtpEmailSender`), `app/providers/factory.py`, `app/worker.py` (`include=["app.tasks.email"]`).
**Tests:** `tests/test_email_sending.py` (task registered; task sends and masks the log; mailer queues the task; Mailpit mode sends no password; Gmail mode does STARTTLS before login; links use `#token=`).
**Interview Qs:**
1. *Why queue email instead of sending it inside the request?* A slow or broken mail server would slow down or break signup. A queue also gives retries with backoff for free.
2. *Why put the token after `#` in the link?* The fragment stays in the browser. It is not sent to the server, not written to proxy or access logs, and not leaked in the Referer header.
