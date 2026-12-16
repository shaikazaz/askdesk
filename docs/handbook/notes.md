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
- `python -m app.seed --slug .. --name .. --domain .. --admin-email ..` checks the input (slug format, valid emails), then asks for the admin password twice with `getpass` (hidden typing). The password is never printed, logged or passed on the command line.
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

## P3.3 Signup with email verification (SPEC A2)
**Why:** Only people with the college email may join, and we must know they own that address.
**How it works:**
- `POST /w/{slug}/auth/signup` checks the email format, that the domain equals the workspace's `email_domain` (exact match, so `sub.college.edu` is refused), and the password length (10–128). It always hashes the password, so every path takes about the same time.
- New email: an inactive `member` is created, plus a verification token (random, 24 hours, only its SHA-256 stored). The link is queued as an email.
- Email already verified: no change; the owner gets a "you already have an account" email. Not verified yet: the newest password wins and older links stop working.
- Every valid request gets the same `202` body, so nobody can test which emails have accounts. Bad input gets a clear `422` (it does not depend on who exists).
- `POST /auth/verify-email` locks the token row (`FOR UPDATE`), checks it is unused and unexpired, marks it used and activates the user. Unknown, used or expired → `400 invalid_token`.
**Files:** `app/api/auth.py` (`signup`, `verify_email`), `app/services/accounts.py` (`issue_email_token`, `consume_email_token`).
**Tests:** `tests/test_signup.py` (19 tests: inactive user, hashed 24-hour token, single use, expiry, same 202 for existing emails, newest link wins, domain/format/password errors, demo has no signup, unverified cannot log in).
**Interview Qs:**
1. *Why store only a hash of the email token?* If the database leaks, the attacker gets hashes, not working links. The token is random, so a fast SHA-256 is enough (no salt or Argon2 needed).
2. *Why lock the token row with `SELECT ... FOR UPDATE`?* Two clicks at the same moment could both see "unused". The lock makes the second request wait and then see "used".

## P3.4 Login, refresh rotation with reuse detection, logout, GET /me (SPEC A3)
**How it works:**
- Login checks the password (Argon2id) and sets 3 cookies: `access_token` (JWT, 15 min, httpOnly), `refresh_token` (random, 7 days, httpOnly, path `/api/auth` only) and `csrf_token` (readable by JavaScript). All are `SameSite=Lax`; `Secure` is on unless `COOKIE_SECURE=false`.
- Each refresh token belongs to a family (one login). `POST /auth/refresh` locks the row, revokes it, links it to its replacement and returns new cookies. If a revoked token comes back, someone copied it: the whole family is revoked, and both the thief and the user must log in again.
- `GET /me` reads the access cookie. The user is loaded from the database each time, so a role change or deactivation works at once. The token's `sv` (session version) must match the user's; a password reset bumps it, which kills every old access token.
- `POST /auth/logout` revokes this device's family and clears the cookies. Other devices stay logged in.
- Wrong password and unknown email give the same `401` text. A correct password on an unverified account gets `403 email_not_verified` (safe: only the owner knows the password).
**Files:** `app/services/sessions.py` (`start_session`, `rotate_session`, `revoke_family`, `end_all_sessions`, cookie helpers), `app/api/deps.py` (`get_current_user`, `require_roles`), `app/api/auth.py` (`login`, `refresh`, `logout`, `me`).
**Tests:** `tests/test_sessions.py` (21 tests: cookie flags and lifetimes, rotation, reuse revokes the family, expiry, logout, tampered/expired JWTs, deactivated user, session version).
**Interview Qs:**
1. *Why rotate refresh tokens?* A stolen refresh token can be used only once before the real user's next refresh exposes it. Reuse is the alarm; revoking the family ends the attack.
2. *Why read the role from the database instead of the JWT?* A JWT can't be changed after it is issued. If the role lived in it, a demoted admin would keep admin rights for up to 15 minutes.

## P3.5 Double-submit CSRF (SPEC A4)
**How it works:** `CSRFMiddleware` (pure ASGI) checks every POST/PUT/PATCH/DELETE: the `X-CSRF-Token` header must equal the `csrf_token` cookie (`hmac.compare_digest`). Another site can make the browser send our cookies but cannot read them, so it can't copy the value. Exempt (no session yet): signup, login, password reset request/confirm, verify email, guest. Failing requests get `403 csrf_failed`. Because it is middleware, future endpoints are covered automatically.
**Files:** `app/core/csrf.py` (`CSRFMiddleware`, `EXEMPT_PATHS`, `is_exempt`), `app/main.py`.
**Tests:** `tests/test_csrf.py` (missing, wrong, header without cookie; PUT/PATCH/DELETE checked; GET not; exempt endpoints work; exempt list is exact).
**Interview Qs:**
1. *SameSite=Lax already blocks most cross-site POSTs. Why CSRF tokens too?* Defense in depth: older browsers, same-site subdomains and some top-level navigations are not covered by SameSite alone.
2. *Why compare with `hmac.compare_digest`?* A normal `==` stops at the first different character, so timing could reveal the token bit by bit. `compare_digest` takes the same time either way.

## P3.6 Password reset (SPEC A5)
**How it works:** `POST /w/{slug}/auth/password-reset` always returns the same `202`. Only an active, non-guest account gets an email with a 30-minute single-use token; a new request kills the older link. `POST /auth/password-reset/confirm` checks the new password first (a weak one does not use up the token), sets the new hash, bumps `session_version` and revokes every refresh token (logs out every device), clears the login lockout, and clears this browser's cookies.
**Files:** `app/api/auth.py` (`request_password_reset`, `confirm_password_reset`), `app/services/sessions.py` (`end_all_sessions`).
**Tests:** `tests/test_password_reset.py` (10 tests: 30 minutes, same 202 for unknown emails, unverified gets nothing, every device logged out, single use, expiry, older link dies, weak password keeps the token).
**Interview Qs:**
1. *Why log out every session after a reset?* People reset because they think someone else knows the password. Leaving old sessions alive would leave the attacker logged in.
2. *Why check the new password before using the token?* Otherwise a typo in the new password would burn the link, and the user would have to ask for a new email.

## P3.7 Rate limits and lockout in Redis (SPEC A6)
**How it works:** `ratelimit.hit` is a fixed-window counter: `INCR` + `EXPIRE` in one transaction on a key named after the window. Login: 5/min per IP+workspace+email; signup and reset: 3/min per IP. Over the limit → `429` with `Retry-After`. Lockout: failed logins are counted per workspace+email (also for emails with no account, so a lockout reveals nothing). The 10th failure sets a 15-minute lock; even the right password then gets `429`. A success or a password reset clears the count. Keys contain hashes, not emails.
**Files:** `app/core/ratelimit.py` (`hit`, `RateLimited`, `ensure_not_locked`, `record_login_failure`, `clear_login_failures`, `client_ip`).
**Tests:** `tests/test_rate_limits.py` (10 tests). Tests use Redis database 15 and empty it before each test.
**Interview Qs:**
1. *Why lock by email even when the account doesn't exist?* If only real accounts got locked, an attacker could find real emails by watching which ones lock.
2. *What is the weakness of a fixed window?* Someone can send 5 requests at the end of one minute and 5 at the start of the next (10 in 2 seconds). It is still good enough for login; a sliding window fixes it at more cost.

## P3.8 Roles and role changes (SPEC A7)
**How it works:** `require_roles("admin")` gives `401` when not logged in and `403` for other roles (guests are always `403` unless an endpoint allows them). `PATCH /admin/users/{id}` first locks the workspace row (`FOR UPDATE`), so role changes in one workspace run one at a time; then it refuses (`409 last_admin`) to remove the admin role from the last active admin. Changing to the same role does nothing. `GET /admin/users` lists the workspace's accounts (no guests, no password hashes).
**Files:** `app/api/admin.py` (`list_users`, `change_role`), `app/api/deps.py` (`require_roles`, `AdminDep`).
**Tests:** `tests/test_roles.py` (12 tests), `tests/test_role_matrix.py`.
**Interview Qs:**
1. *Two admins demote each other at the same moment. What stops zero admins?* Both requests lock the same workspace row first, so the second waits. When it runs, it counts one admin and refuses.
2. *Why return 409 and not 403 for the last admin?* The caller is allowed to change roles; the request conflicts with the current state of the data.

## P3.9 Guest demo sessions (SPEC A8)
**How it works:** `POST /auth/guest` (5 per IP per hour) creates a guest user in the workspace named by `DEMO_WORKSPACE_SLUG` (it must have `is_demo=true`). The guest has no password and an `@guest.invalid` address. The session ends 2 hours after the guest was created: the refresh token expires then, refreshes never extend it, and `/me` refuses it after that. Guests have the member role but `require_roles` refuses them unless an endpoint says `allow_guests=True` (the ask endpoint will, later).
**Files:** `app/api/auth.py` (`start_guest_session`), `app/services/sessions.py` (`guest_expires_at`, `session_end`).
**Tests:** `tests/test_guest.py` (10 tests).
**Interview Qs:**
1. *Why a real user row for each guest instead of one shared guest account?* Each guest gets its own conversations and limits, and one guest's session can't be hijacked by another. Old guest rows will be removed by the retention job (SPEC I4).
2. *Why use the `.invalid` domain?* RFC 2606 reserves it: it can never be a real address, so we can never email a stranger by mistake.

## P3.10 Audit log (SPEC A9)
**How it works:** `audit.record()` adds an `AuditLog` row to the caller's transaction, so the row is saved only if the action is saved. Only the SPEC actions are allowed (publish, replace, unpublish, delete, approve, role_change, data_deletion). Role changes write `{"from", "to"}`, not emails. `GET /admin/audit-logs` shows the admin's own workspace, newest first, with paging.
**Files:** `app/services/audit.py` (`record`, `AUDIT_ACTIONS`), `app/api/admin.py` (`list_audit_logs`).
**Tests:** `tests/test_audit.py` (6 tests).
**Interview Qs:**
1. *Why write the audit row in the same transaction as the action?* If they were separate, a crash between them could leave an action with no log, or a log for an action that never happened.
2. *Why not put emails into the audit details?* Logs are kept a long time and copied around. IDs are enough to find the person; this keeps personal data in one place (SPEC I4).

## P3.11 Workspace isolation (IDOR) and the full role matrix (SPEC A1, A7)
**How it works:** Every query filters by the logged-in user's `workspace_id`. A row from another workspace gets the same `404` as a row that does not exist. Credentials work only in their own workspace. A correctly signed JWT that names the wrong workspace is refused. The role matrix now logs in as anonymous, guest, member, staff and admin and calls every endpoint with a valid body and CSRF header; it fails if an endpoint has no row.
**Files:** `tests/test_idor.py`, `tests/test_role_matrix.py` (`MATRIX`, `Row`).
**Tests:** `test_idor.py` (7 tests, including "every table except workspaces has a NOT NULL workspace_id"), `test_role_matrix.py` (65 role × endpoint checks plus 5 structure tests).
**Interview Qs:**
1. *Why 404 and not 403 for another workspace's data?* 403 says "this exists, but not for you". 404 reveals nothing, not even that the ID is real.
2. *Why read the endpoints from the OpenAPI schema?* A hand-written list could be forgotten. The schema always lists every route, so a new endpoint without a matrix row fails CI.
- Update: the seeded admin may use an email outside the workspace domain (the owner uses a personal address). The person running the seed is trusted; API sign-ups still must match the domain. Tests: `test_seeded_admin_may_use_an_outside_address`, `test_outside_admin_can_log_in_but_outsiders_cannot_sign_up`.

## P4.1 Disk storage and upload checks (SPEC B1)
**Why:** uploads are untrusted. The type must come from the file's bytes, the size and page count must be limited before any parsing, and the uploaded name must never reach the disk.
**How it works:**
- `DiskStorage` saves each file under a random 32-hex-character key (`secrets.token_hex(16)`) in `root/ab/abcdef…`. It writes to a temp file and then renames it, so a crash never leaves half a file. Every key is checked against `^[0-9a-f]{32}$`, so `../../etc/passwd` can't be used as a key. A key is never overwritten.
- `check_upload` reads at most 20 MB + 1 byte (the extra byte shows the file is too big → `413`). The type comes from magic bytes: `%PDF-` for PDF; for DOCX, `PK\x03\x04` plus a zip that holds `[Content_Types].xml` and `word/document.xml`. The zip is refused if it would unpack to more than 200 MB (zip-bomb guard). Anything else → `415`. The name must end in the matching extension. Pages: pdfplumber counts them for a PDF; for a DOCX we read Word's own count from `docProps/app.xml`, if it is there. More than 300 → `422`.
- A SHA-256 of the bytes is the duplicate check: `UNIQUE (workspace_id, sha256)` in the database, plus a friendly `409 duplicate_file` that names the existing title.
- In Docker the `uploads` volume is mounted at `/data/uploads` in both the api (writes) and the worker (reads).
**Files:** `app/services/storage.py` (`DiskStorage`, `check_key`, `get_storage`), `app/services/files.py` (`check_upload`, `detect_kind`, `count_pages`, `clean_filename`), `tests/fixture_builder.py` (builds real PDFs/DOCX; writes `tests/fixtures`).
**Tests:** `test_storage.py` (15), `test_files.py` (22: renamed .exe/HTML/PNG, zip bomb, name mismatch, 20 MB edge, 300/301 pages, broken PDF, folder names stripped).
**Interview Qs:**
1. *Why not trust the Content-Type header or the extension?* The client sets both. Magic bytes are part of the file itself, so a renamed program or HTML page is caught.
2. *Why a random storage key instead of the original file name?* Names can hold folders (`../`), clash with other uploads, or reveal personal data. A random key avoids all three and can't be guessed.

## P4.2 Parsing, chunking and headers (SPEC C2, C3, C4)
**Why:** answers cite a page and a section, so each chunk must keep both. A chunk cut in the middle of a sentence can lose the fact a student asked about.
**How it works:**
- PDF: pdfplumber reads one page at a time and frees it afterwards (low memory). A line is a heading if its font is at least 15% bigger than the most common body size, or if it is short and bold. Lines found at the top or bottom of at least half the pages (running headers, "Page 3 of 9") are dropped.
- DOCX: python-docx reads paragraphs and tables in document order. `Heading …` and `Title` styles start a new section. Each table row becomes one block (`cell | cell | cell`), so a row is never split.
- Chunker: text → sentences. The splitter does NOT split after `Dr.`, `Rs.`, `a.m.`, `e.g.`, single initials, or when the next word starts in lower case. When in doubt it does not split: merging two sentences is harmless, cutting one is not. Sentences are packed up to 400 tokens. The next chunk starts with whole sentences from the end of the previous one, up to 60 tokens of overlap. A chunk never mixes pages or sections. Only a single sentence longer than 400 tokens is cut: first at line breaks (table rows), then between words.
- Tokens are estimated (words + punctuation marks). Loading bge-m3's tokenizer would cost memory for a number that only needs to be roughly right.
- C4: `embed_text = "Title · 2025-07-01 · Section\n" + content`. A missing date or section is left out. Both the vector and the keyword column (`tsv`, generated by Postgres from `embed_text`) see the title and section, so "hall ticket rules" also finds chunks whose text doesn't repeat the title.
**Files:** `app/ingest/parsing.py` (`parse_document`, `parse_pdf`, `parse_docx`, `ParseError`), `app/ingest/chunking.py` (`split_sentences`, `chunk_blocks`, `build_header`, `build_embed_text`).
**Tests:** `test_parsing.py` (10), `test_chunking.py` (13: size ≤ 400, chunks are filled, 45–60 tokens of overlap, sentences never cut, page/section boundaries, huge table cut at rows).
**Interview Qs:**
1. *Why overlap chunks?* A fact near a chunk boundary may need the sentence before it. With the overlap, that sentence is in both chunks, so search finds it either way.
2. *Why not let a chunk span two pages?* The citation shows one page. If a chunk spans pages 3–4 and cites page 3, the student may not find the fact. Short chunks at the end of a page are a small price.

## P4.3 Personal-data warning (SPEC B7)
**How it works:** during ingestion `find_personal_data` looks for Indian mobile numbers (optional +91/0, 10 digits starting 6–9, spaces or dashes allowed), emails, and the workspace's `settings.roll_number_pattern` regex (ignored if unset, invalid or longer than 200 characters). A span counted as an email is not also counted as a phone. Only counts and up to 5 masked samples (`98******10`, `r***@college.edu`) are stored in `documents.pii_findings`, never the full values. Publishing is refused (`409 personal_data_not_confirmed`) until a staff member calls `POST /documents/{id}/confirm-personal-data`, which records who confirmed and when.
**Files:** `app/ingest/pii.py` (`find_personal_data`, `mask`, `compile_roll_pattern`).
**Tests:** `test_pii.py` (21), plus the publish block in `test_publish.py`.
**Interview Qs:**
1. *Why store masked samples instead of the numbers?* The warning would otherwise be a second copy of the personal data, in a table that more people read.
2. *Why a confirmation instead of blocking these documents?* Many real notices must contain an office phone or email. A person decides; the system makes sure someone looked.

## P4.4 OllamaEmbedder (SPEC C5)
**How it works:** `OllamaEmbedder.embed` sends texts to `POST {OLLAMA_BASE_URL}/api/embed` in batches of `EMBED_BATCH_SIZE` (16), so Ollama never holds a huge request in 8 GB of RAM. It checks that every vector has `EMBED_DIM` (1024) numbers. A refused connection, timeout, HTTP 5xx or 429 raises `EmbeddingUnavailable` (retry later). Any other 4xx (for example "model not found") or a bad reply raises `EmbeddingError` (retrying won't help). Inside Docker, Ollama on the laptop is `http://host.docker.internal:11434`.
**Files:** `app/providers/ollama.py`, `app/providers/base.py` (`EmbeddingError`, `EmbeddingUnavailable`), `app/providers/factory.py` (registers `ollama`).
**Tests:** `test_ollama_embedder.py` (11, using `httpx.MockTransport`, no real Ollama). Live check: from the worker container, real bge-m3 returned 1024 numbers per text.
**Interview Qs:**
1. *Why two error types?* The task retries only what can heal by itself (Ollama restarting). A wrong model name would fail the same way four times, so it fails at once with a clear reason.
2. *Why check the vector length?* If someone sets a different embedding model, the vectors would not fit the `vector(1024)` column, or worse, they would fit but mean something else. Failing early with a clear message is better.

## P4.5 Documents API, status machine, edits and versions (SPEC B1–B4, B7)
**How it works:**
- Staff and admins only (`require_roles("staff", "admin")`). Every query filters by the caller's workspace; other workspaces get `404`.
- `POST /documents` (multipart: file, title, visibility, doc_date) runs every B1 check, saves the file, inserts the row (`processing`), commits, and only then queues the Celery job, so the worker always finds the row. If the row can't be saved, the file is deleted again. If the queue is down, the document becomes `failed` with "press Reprocess" instead of hanging in `processing`.
- `POST /documents/{id}/versions` uploads a revised file into the same version group (version = highest + 1, computed while the group is locked). Title and visibility default to the old version's.
- B2: `change_status` is the only way to change a status. Allowed: processing→draft|failed, draft→published|processing, failed→processing, published→replaced|unpublished. Anything else → `409 invalid_status_change`.
- `PATCH /documents/{id}`: visibility can change at any time (B3). Title and date are part of every chunk header (C4), so they can change only on a draft or failed document. A changed draft goes back to `processing` and is re-ingested.
- `POST /documents/{id}/reprocess`: failed or draft → processing, then queue. A document stuck in processing is simply queued again (ingestion is idempotent).
- `GET /documents/{id}/chunks` lets staff check what a draft will look like in search.
**Files:** `app/api/documents.py`, `app/services/document_states.py`, `app/services/ingest_queue.py` (`CeleryIngestQueue`, `RecordingIngestQueue` for tests).
**Tests:** `test_documents_api.py` (43), `test_document_states.py` (37: every allowed change and every forbidden pair), `test_role_matrix.py` (11 new endpoints × 5 roles).
**Interview Qs:**
1. *Why queue the Celery job after the commit, not before?* A fast worker could start before the commit and find no row (or an old one). After the commit, the row is guaranteed to be there.
2. *Why put the status rules in one function?* With one table of allowed changes, a bug can't sneak in through one endpoint that forgot a check, and one test can cover every pair.

## P4.6 Celery ingest task (SPEC C1, C5)
**How it works:**
- `ingest_document` only works on a `processing` document. It reads the row and commits (no lock is held during slow work), parses, chunks, embeds, then locks the row again. If the row is still `processing` with the same file, it deletes the old chunks, inserts the new ones and sets `draft` in ONE transaction. So a retry, a crash or a double "Reprocess" ends in the same state (idempotent). If the document was deleted meanwhile, the result is thrown away.
- Parsing runs in the worker's main thread on purpose. Celery's soft time limit is a signal that can interrupt the main thread, but not a background thread.
- `documents.ingest` task: `EmbeddingUnavailable` → retry after 10, 20, 40 s (+ jitter). After the 4th failed try → failed: "Ollama could not be reached after 4 tries… press Reprocess". Soft limit 300 s → failed: "took longer than 5 minutes". Hard limit 330 s kills a stuck process. Any other error → failed with a general reason; the stack trace goes to the log.
- The generated `tsv` column and the HNSW and GIN indexes come from migration 0001; nothing new was needed.
**Files:** `app/services/ingest.py` (`ingest_document`, `prepare`, `mark_failed`), `app/tasks/ingest.py` (`ingest_document_task`, `backoff_seconds`, `run_ingest`).
**Tests:** `test_ingest.py` (26: draft with 1024-d vectors and headers, keyword search via `websearch_to_tsquery`, vector search finds the right chunk, DOCX sections, run twice = same result, leftover chunks replaced, scanned PDF → failed with reason, missing file, personal data masked, Ollama down → retry, model error → failed, deleted mid-run → skipped, retries 4× then failed, soft limit, unexpected error). Live: a public fixture went upload → Celery → real bge-m3 → draft with 5 chunks.
**Interview Qs:**
1. *What makes the task idempotent?* It acts only on `processing`, and it replaces all chunks and sets the status in one transaction. There is no state between "half the chunks written" and "done".
2. *Why not hold the row lock during embedding?* Embedding can take minutes. A lock that long would block staff from even opening the document. Re-checking at the end gives the same safety.

## P4.7 Publish, replace, unpublish, delete and the permission filter (SPEC B5, B6, A9, D1)
**How it works:**
- Publish: first lock every version of the document (`SELECT … FOR UPDATE`, ordered by id so two requests can't deadlock). Then check: it is a draft (else `409`), it has a `doc_date` (B4, else `409 doc_date_required`), personal data was confirmed (B7), and no newer version is published. If another version is published, it becomes `replaced` and its verified answers (`approved` or `proposed`) become `needs_review` with a reason. Then the new version is published, the audit rows `replace` and `publish` are added, and everything commits together. The unique index "one published per group" is a database backstop.
- Unpublish: published → unpublished; linked verified answers → needs_review; audit `unpublish`.
- Delete: linked verified answers → needs_review (before the cascade removes the links), audit `delete`, delete the row (chunks cascade), then delete the file after the commit.
- Permission filter (`app/services/permissions.py`): `document_filter(viewer, preview_drafts)` and `visible_chunks(...)`. Members and guests see published + visibility everyone. Staff and admins see published of any visibility; with `preview_drafts=True` also drafts (B6). The flag is ignored for members and guests, so it can never widen their view. Nobody sees processing, failed, replaced or unpublished documents, or another workspace. Search (Prompt 5) must use only this.
**Files:** `app/api/documents.py` (`publish_document`, `unpublish_document`, `delete_document`, `_lock_group`, `_mark_linked_answers`), `app/services/permissions.py`.
**Tests:** `test_publish.py` (22, including a real two-connection test: publishing waits while another transaction holds the lock, and an all-or-nothing test: a failure after "replaced" leaves v1 published), `test_permissions.py` (18 canary tests: every hidden state × every role × preview on/off).
**Interview Qs:**
1. *Why lock the whole version group, not just the document being published?* Two staff could publish v2 and v3 at the same moment. Each would see v1 as the published one, and both would try to replace it. Locking the group makes the second request wait and then see the real state.
2. *Why mark verified answers `needs_review` instead of deleting them?* The answer may still be right. A person should decide, and until then it is not served as verified.

## P4 C6: OCR and table parsing — decided: needed (22 samples: 62 of 106 PDF pages had no text, 10 files fully scanned, 10 files with tables)

## P4.8 Fixes after the human check (SPEC B7)
**A. Phone false positives.** Root cause: the pattern `(?:[\s-]?\d){9}` allowed a space before every digit, so a calendar row like "Mon 6 13 20 27 3 10 17" became a "phone number". Fix: only 10 digits starting 6–9, optional `+91`, and at most one space or hyphen after `+91` and one in the middle (`98765 43210`). Tests: the calendar rows from the samples, `987 654 3210`, `98 76 54 32 10` are not phones; 8 real formats still are.
**B. Label after confirmation.** `docs_client` showed "[personal data found]" even after a staff confirmation because it only checked the findings. It now shows "[personal data confirmed]" when `personal_data_confirmed_at` is set.
**Interview Q:** *Why not also reject a phone followed by more digit groups?* We tried it: it also missed real numbers written in a list. For personal data a missed number is worse than a false alarm (a person confirms false alarms in seconds).

## P4.9 Table parsing (SPEC C6)
**How it works:** pdfplumber `find_tables()` finds ruled tables. Only tables with 2+ rows and 2+ columns count (a box around a paragraph is not a table). Each row becomes one block: `"Date: 15 Aug 2025, Day: Friday, Event: Independence Day holiday"`. The header is the first row with 2+ different values; title rows above it stay plain text; a repeated header is skipped; empty cells are left out. A `None` in the first column means a merged cell, so the value from above is copied ("Month: August" on every August row). Characters inside a table's box are filtered out of the normal text, so nothing appears twice. Rows and lines are put back in reading order by their position on the page. DOCX tables use the same function.
**Why:** a row like "15 Aug | Friday | Independence Day" means little on its own. With the headers, both the keyword and the vector search can match "When is the Independence Day holiday?", and each row is a whole fact that the chunker never splits.
**Files:** `app/ingest/parsing.py` (`table_rows_to_text`, `_page_tables`, `_outside`).
**Tests:** `test_tables.py` (10), plus keyword search on a calendar row in `test_ingest.py`.
**Interview Qs:**
1. *Why one block per row?* The chunker never cuts inside a block, so a row is never split from its own values.
2. *Why fill only the first column from above?* A `None` in column 1 can only be a vertical merge (nothing is to its left). In other columns it could be a horizontal merge, and copying from above would be wrong.

## P4.10 OCR for scanned pages (SPEC C6)
**How it works:** a PDF page with no selectable text and no table goes to `TesseractOcr`. The page is rendered by pdfplumber (pypdfium2) to a grayscale image at 300 DPI (less for pages larger than about A3, so an image stays under 40 megapixels), sent to the `tesseract` program through stdin (`-l eng`, one thread), and freed before the next page. Lines with fewer than 2 letters or digits are OCR noise and dropped; short ALL-CAPS lines count as headings. A page that fails (crash, 60-second timeout, missing program) is skipped with a log line; the rest of the document still works. Chunks from OCR pages get `chunks.is_ocr = true` (migration 0002); a chunk never mixes OCR and normal text, so later the answer step can say "this text was read from a scan and may contain small errors".
- Also fixed: the parser caught every exception as "could not be read", which would have hidden Celery's 5-minute soft time limit. `SoftTimeLimitExceeded` is now re-raised.
- `python -m app.reprocess --workspace cse --status failed --wait` puts a workspace's failed (or draft) documents back to processing and queues them, like pressing Reprocess on each.
**Result on the samples:** all 10 scanned documents (60 pages) reached draft; the 41-page Code of Conduct took 81 s (5-minute limit), one-page circulars about 2 s. Worker memory stayed about 220 MB of 512 MB.
**Files:** `app/ingest/ocr.py` (`TesseractOcr`, `make_ocr`), `app/ingest/parsing.py` (`_read_page`, `_ocr_lines`), `app/reprocess.py`, `Dockerfile` and CI (install `tesseract-ocr`).
**Tests:** `test_ocr.py` (19, real Tesseract on generated scans: only empty pages are OCR'd, mixed PDFs, blank scan, failing page skipped, time limit not swallowed, DPI cap, one thread), OCR end to end in `test_ingest.py`, `test_reprocess.py` (3).
**Interview Qs:**
1. *Why OCR only pages with no text instead of every page?* OCR is slow and makes small mistakes. Real text from the PDF is exact and free, so OCR is only the fallback.
2. *Why store an `is_ocr` flag per chunk?* Answers built from OCR text can then warn the student, and staff can find and check OCR text before publishing.

## P4.11 OCR letterhead noise and section names (SPEC C6, human check)
**Problem:** on the 41-page Code of Conduct scan, letterhead fragments became tiny chunks ('a" UNIVERSITY AP', '——_————andhra Pradesh') and 51 of 72 chunks had the section "UNIVERSITY AP" (the logo text, read as an ALL-CAPS heading on every page).
**Root cause:** (1) repeated-line removal compared exact text of the first and last line only; OCR misreads the letterhead differently on each page ("Andhrm Pendesh", "aAndhr Pradesh") and puts it after the clause-number column, not first. (2) any short ALL-CAPS OCR line counted as a heading.
**Fix:** `_RepeatedLines` groups short OCR lines (3–40 letters) by letter similarity (difflib ratio ≥ 0.75) on any position of the page; a group on at least half the pages (3+) is removed. Ruling marks are stripped from line ends; mostly-symbol lines and lone clause numbers ("13.21") are dropped. OCR headings must be numbered ("12. Ragging", ≤ 7 words) or ALL CAPS, made of real words ("VV VV" is not). An OCR block under 20 words with fewer than 2 real words or numbers (letterhead words don't count) is dropped.
**Result:** Code of Conduct: 83 chunks, 44 different sections, 0 with "UNIVERSITY AP"; the first chunks are "1. Purpose", "2. Scope and Applicability".
**Still open:** 1–2 page scans have nothing to compare with, so ~10 tiny letterhead-only chunks remain there ("Andhra Pradesh", "Andivea Prodesh").
**Tests:** 22 new in `test_ocr.py` (letterhead variants mid-page, sections from body headings, no chunk only letterhead, body lines on a few pages kept, long lines never letterhead, cleaning, headings, stamp/signature blocks).
**Interview Q:** *Why compare letters with a similarity score instead of exact text?* OCR makes different small mistakes on each page, so the same letterhead never matches exactly; letters-only keys plus a ratio absorb those mistakes while long body lines (over 40 letters) are never compared at all.

## P4.12 No chunk under 12 real words (SPEC C3, owner's rule)
**Problem:** 1–2 page scans still gave tiny letterhead-only chunks ("Andhra Pradesh", "Andivea Prodesh"): the repeated-line rule needs 3+ pages to learn a letterhead.
**Decision (owner):** no hidden, order-dependent state (letterhead lines are NOT saved in workspace settings). Instead a simple local rule.
**How it works:** after packing, `merge_small_chunks` looks at each page's chunks. A "real word" is a word of 3+ letters (any case) or a token with a digit, so "Ww", `a"`, "|" don't count. A chunk with fewer than 12 real words joins the next chunk on the same page (the next one keeps its section), or the previous one if it is the page's last. A PDF page with fewer than 12 real words in total is skipped and logged (`page_skipped_too_little_text`). If every page is skipped, the document fails: "Too little text was found…". Word files have no pages: short chunks are merged, never skipped. Merged chunks can be slightly over 400 tokens (by fewer than 12 words).
**Result:** after refreshing all 21 drafts: 174 chunks, 0 under 12 real words.
**Files:** `app/ingest/chunking.py` (`merge_small_chunks`, `count_real_words`), `app/services/ingest.py` (`TOO_LITTLE_TEXT`), setting `CHUNK_MIN_WORDS`.
**Tests:** 7 in `test_chunking.py`, 3 in `test_ocr.py` (1-page scan with a letterhead line, page with only a logo, real Tesseract scan), 1 in `test_ingest.py` (a document that is only a logo fails clearly).
**Interview Q:** *Why merge small chunks instead of deleting them?* A short chunk might be real ("Holiday on 19 Oct 2026."). Merging keeps every word searchable but stops a 2-word chunk from winning a search on its own; only a whole page with almost no words is dropped.

## P5 E1: OpenAI-compatible LLM client, provider chain, Gemini privacy rule (SPEC E1, E6; DECISIONS D4)
**Why:** one client for Ollama, Groq and Gemini keeps the code small; the chain gives retries and fallback; private college data must never reach Gemini.
**How it works:**
- `OpenAICompatibleLLM` calls `POST {base_url}/chat/completions` (Ollama: `OLLAMA_BASE_URL/v1`, Groq, Gemini's OpenAI endpoint). `stream()` reads Server-Sent Events (`data: {...}` lines up to `data: [DONE]`) and reports token usage through an `on_usage` callback. Every failure (no connection, timeout, 429, 5xx, refused request, broken event) becomes `LLMError`.
- Ollama's OpenAI endpoint silently cuts a prompt longer than its context window (we measured: 10,000 tokens sent, 2,050 used; `options.num_ctx` is ignored there). So the client compares the reported prompt tokens with our estimate and logs `llm_prompt_truncated` with the fix (`OLLAMA_CONTEXT_LENGTH=8192`).
- `LLMChain`: providers in `LLM_PROVIDERS` order; each gets 1 + `LLM_RETRIES` tries with doubling backoff, then the next provider, then `AllProvidersFailed`. A stream that breaks after sending text is not retried (`StreamBroken`): the reader already saw part of an answer.
- PRIVACY RULE in code: `DataScope.of(workspace)` comes from the workspace row (`is_demo`), never from user input. `clients_for()` removes Gemini for every non-demo workspace, and `_guard()` checks again right before each call and raises `PrivacyRuleViolation` (not an `LLMError`, so it is never swallowed as a fallback). A client whose URL is Google's API counts as Gemini whatever its name.
- Groq and Gemini need their API keys; a missing key (or the `.env.example` placeholder) stops startup with a clear error.
**Files:** `app/providers/openai_compat.py`, `app/providers/chain.py`, `app/providers/factory.py` (`get_llm_chain`), `app/providers/fakes.py` (FakeLLM: `provider`, `fail_after_pieces`, usage).
**Tests:** `test_llm_client.py` (18, mock HTTP server: request body, key header, SSE with comments and usage, 429/5xx/404, connection loss mid-stream, truncation warning), `test_llm_chain.py` (21: order, retries, backoff, fallback, stream broken after text, and 9 privacy tests: private workspace never reaches Gemini even when it is listed first, when every other provider fails, in streams, when it is the only provider, and when the filter is bypassed).
**Interview Qs:**
1. *Why check the privacy rule twice?* The filter decides which providers are tried; the guard sits next to the actual call. If someone later changes the filter or adds a new code path, the guard still blocks the call, and a test proves it by bypassing the filter.
2. *Why not retry a stream that failed halfway?* The student has already seen half an answer. Starting again with another model could give a different answer glued onto the first half, so we stop and show a clear error instead.

## P5 D2: Hybrid search (SPEC D2) and D1 canaries (search level)
**Why:** vectors find answers that use different words ("fee refund" vs "money back"); keywords find exact terms (course codes, names, dates) that embeddings blur. Together they miss less.
**How it works:**
- Vector list: top 40 chunks by cosine distance to the question's bge-m3 vector (pgvector HNSW). `SET LOCAL hnsw.iterative_scan = strict_order` and `hnsw.ef_search = 100`: an HNSW scan with a WHERE filter could otherwise stop before it finds 40 allowed chunks.
- Keyword list: top 40 by `ts_rank_cd` where `tsv @@ websearch_to_tsquery('english', question)` (GIN index). Websearch syntax works ("quoted phrase", `or`, `-word`); words are joined with AND, so a keyword hit is a strong signal.
- Reciprocal Rank Fusion: each chunk scores `1/(60 + rank)` per list it is in; the sum decides the top 8. Ties keep vector order.
- Both lists are built on `permissions.visible_chunks()`, the one permission filter.
- `SearchResult.is_weak(min_similarity)`: nothing found, or no keyword hit and the best cosine similarity under `SEARCH_MIN_SIMILARITY` → the answer step will not call the LLM (E3).
- If the embedding service is down, the question vector is None and search runs on keywords only.
**D1 canaries:** a draft, a staff-only document and a replaced version each hold a secret word, in a private workspace and in the demo workspace. Members and guests search for the words (exact, all at once, OR syntax, a close paraphrase; hybrid and keyword-only; draft preview on and off): 0 leaks. Control tests prove the search really runs (the public canary is found; staff find the staff-only one).
**Files:** `app/services/search.py` (`hybrid_search`, `rrf_merge`, `SearchResult.is_weak`), `tests/search_helpers.py`.
**Tests:** `test_search.py` (22: RRF math, top-N, tie order, weak rule, websearch syntax, odd input like `'; DROP TABLE`, limits from settings, keyword-only fallback, draft preview for staff only, other workspace), `test_canaries.py` (25).
**Interview Qs:**
1. *Why RRF instead of adding the two scores?* Cosine similarity and ts_rank are on different scales. RRF only uses ranks, so no tuning of weights is needed, and k=60 stops one list's top result from dominating.
2. *What goes wrong with HNSW plus a WHERE filter?* The index returns its best `ef_search` candidates and the filter runs afterwards, so you can get fewer rows than the LIMIT. pgvector 0.8+ iterative scans keep searching until the LIMIT is filled.

## P5 D4 + E2: Context builder and versioned prompt files (SPEC D4, E2)
**Why:** the model can only cite what it is shown, so each source needs a clear number and label; a fixed, versioned prompt lets us compare answers before and after a prompt change.
**How it works:**
- `build_context(hits, budget=6000)`: walks the search hits in rank order; skips a chunk whose text (lower case, punctuation removed) equals or sits inside one already chosen; skips a chunk that would pass the token budget (smaller later ones may still fit); numbers the kept ones S1..Sn with no gaps.
- Label: `[S1] Title · 2025-07-16 · page 3`; section when there is no page; `no date` if missing; OCR chunks get `(scanned text, may contain small errors)`.
- Source text is data: `</sources>`-like tags become `[tag removed]` and `[S9]` inside a document becomes `(S9)`, so a document can't close the block or fake a citation.
- `Source.citation()` is what is saved and sent to the browser: number, chunk and document ids, title, date, page, section, OCR flag (no chunk text).
- Prompt files `app/prompts/answer_v1.txt` and `rewrite_v1.txt`: comments, `=== system ===`, `=== user ===`, `$placeholders` (string.Template, so a `$` in a question is harmless). Rules: only the sources, `[S#]` after every sentence, exactly `NOT_FOUND` when the answer is missing, `<sources>` text is data never instructions, short answers, today's date. The user message starts with today's date in Asia/Kolkata (`2026-12-16 (Wednesday)`). The version (`answer-v1`) is saved with every answer.
**Files:** `app/services/context.py`, `app/services/prompts.py`, `app/prompts/*.txt`.
**Tests:** `test_context.py` (11), `test_prompts.py` (10: rules present, date at the IST midnight boundary, `$` values, broken file refused, path traversal refused).
**Interview Qs:**
1. *Why number sources per answer instead of using document ids?* Short markers like [S1] are easy for a small model to copy correctly; our code maps them back to the real chunk and document.
2. *Why version the prompt file instead of editing it?* Each saved answer records its prompt version, so evals and the weekly review can compare v1 and v2 answers fairly.

## P5 D3: Follow-up rewrite (SPEC D3)
**Why:** search needs a full question. "And the lab one?" finds nothing; "When is the DBMS lab exam?" does.
**How it works:** only when the conversation already has messages. The last 6 messages (each cut to 400 characters) and the follow-up go to the provider chain with `rewrite_v1.txt` (temperature 0, max 120 tokens). The reply is cleaned: first line only, "Standalone question:" and quotes removed. Empty, longer than 500 characters or containing NOT_FOUND → the original question. Any error (all providers down, no provider allowed) → the original question, so a rewrite problem never blocks an answer. The chain is called with the workspace's DataScope, so the Gemini rule holds here too; a `PrivacyRuleViolation` is re-raised, never swallowed.
**Files:** `app/services/rewrite.py` (`rewrite_question`, `clean_reply`, `format_history`), `app/prompts/rewrite_v1.txt`.
**Tests:** `test_rewrite.py` (14: rewrite used, first question makes no LLM call, failures and odd replies fall back, private workspace never reaches Gemini, cleaning, history trimming).
**Interview Qs:**
1. *Why rewrite before search instead of sending the whole chat to the answer model?* Search needs one clear query, and the answer prompt stays short and focused on the sources.
2. *What is the risk of rewriting?* The model can change the meaning. We save the standalone question with the message so staff can see what was really searched.

## P5 E3: Not-found rules and citation checks (SPEC E3, DECISIONS D6)
**Why:** a wrong answer is worse than "I don't know". The model must cite real sources, and a NOT_FOUND reply must never flash on screen as "NOT_FO…".
**How it works:**
- `NotFoundGate`: stream pieces go in, safe text comes out. While the start of the reply (ignoring spaces, `*`, quotes; case, spaces and `-` treated like `_`) could still become `NOT_FOUND`, it is held back. As soon as it can't ("Note…", "No," …) everything held is released. So `["NOT", "_FO", "UND"]` shows nothing and is detected as not found.
- `check_citations(text, allowed)`: finds `[S1]`, `[S1][S2]`, `[S1, S2]`, `[S1; S3]`, `[s2]`, `[ S1 ]`; keeps only numbers of sources the model was shown; rewrites groups as `[S1][S2]`; removes invalid markers and stray NOT_FOUND words.
- `new_valid_citations()` finds markers completed so far while streaming (a marker split as `[S2` + `]` is reported once complete), so citation events go out live.
- Zero valid citations in the finished answer → not found. Weak search → no LLM call at all (the answer service, E4).
**Files:** `app/services/citations.py`.
**Tests:** `test_citations.py` (31: NOT_FOUND split 8 ways, normal answers released at the earliest piece, grouped and invalid markers, zero citations, streaming detection).
**Interview Qs:**
1. *Why not just check the full text at the end?* The answer streams to the screen. Without the gate, a student would briefly see "NOT_FOU" before it is replaced.
2. *Why treat an uncited answer as not found?* An answer without a valid source can't be checked and is likely made up; the rule turns the model's mistake into a safe "not found" instead of a confident wrong answer.

## P5 E4: POST /ask with Server-Sent Events, saved messages; GET /search; D1 canaries through the API (SPEC E4, D1, D2)
**Why:** streaming shows the first words in about a second instead of a blank screen for the whole answer; saving every answer with its provider, model and prompt version makes answers traceable and comparable.
**How it works:**
- `POST /ask {question, conversation_id?, preview_drafts?}`. Before the stream starts (so errors are normal HTTP errors): question trimmed, empty → 422, over 500 characters → 422 `question_too_long`; the conversation must be the caller's own in the caller's workspace (else 404); the question is saved as a user message and committed.
- Then `answer_events()` (`app/services/answer.py`) yields events, sent as `event: <name>` + `data: <json>`:
  `meta` (conversation id, standalone question, prompt version) → `token` pieces (through the NOT_FOUND gate) → `citation` (each valid [S#] once, as soon as it is complete: title, date, page, section, OCR flag) → exactly one `done` or `error`.
- Steps: rewrite (D3) → embed (if the embedder is down, keyword search only) → hybrid search (D2) → weak search or no source → `not_found` without any LLM call → context (D4) → prompt (E2) → provider chain stream (E1) → citation check (E3) → save.
- `done` carries the final text: invalid markers removed, or the not-found message when the reply was NOT_FOUND or had zero valid citations (the browser replaces the streamed text with it).
- Every outcome is saved as an assistant message: `answer_type` (answer, not_found, error), citations (JSON, no chunk text), prompt/completion tokens (from the provider, else our estimate), latency, provider, model, prompt version. All providers down → `error` event `llm_unavailable` with a friendly message; a stream that breaks halfway → `stream_broken`; any unexpected crash → `internal` with no details sent.
- `created_at` of messages is set in Python: Postgres `now()` is the transaction start, which would sort an answer before its question.
- `GET /search?q=&preview_drafts=` shows the ranked hits (members, staff, admins; guests may only ask), 30 per minute per user.
- FastAPI closes `yield` dependencies after the response is sent, so the request's database session stays open while the answer streams.
- D1 canaries through the API: for members and guests, the secret words never reach the LLM's `<sources>`, the stream, the `done` event or the saved citations, even with `preview_drafts=true`. Both new endpoints are in the role matrix.
**Files:** `app/api/ask.py`, `app/services/answer.py`, `app/main.py` (`app.state.llm_chain`, `app.state.embedder`), `tests/ask_helpers.py`.
**Tests:** `test_ask_api.py` (25), `test_search_api.py` (8), `test_canaries.py` (+42 API cases), role matrix (+10).
**Interview Qs:**
1. *Why validate and save the question before the stream starts?* Once a 200 streaming response has begun, you can't change the status code. Errors the client must handle (422, 429, 404) have to be decided first.
2. *How do you stop a hidden document from leaking through the answer?* There is only one way to read chunks (`visible_chunks`), and canary tests plant secret words in drafts, staff-only and replaced documents and check the LLM prompt, the stream and the database for them.

## P5 E5 + E6: Question limits, daily workspace cap, verified answers when the LLM can't be used (SPEC E5, E6)
**Why:** free LLM tiers have daily quotas; one busy day (or one abusive user) must not use them up for everyone. When the model is down, staff-approved answers are still trustworthy, so students should still get them.
**How it works:**
- Limits are checked after the question is validated and before anything is saved (a refused question is not stored and makes no LLM call):
  members, staff and admins: 10 a minute and 100 a day per account; guests: 5 a minute and 30 a day per IP (a new guest account costs one click, so counting per account would limit nothing). Over a limit → 429 with `Retry-After` (seconds to the next minute, or to midnight in Kolkata for daily limits).
- Daily counters are Redis keys named with the Kolkata date (`rl:<name>:<hash>:2026-12-16`), kept 2 days. Keys hold a hash, never a raw IP or user id.
- Workspace cap (`DAILY_REQUEST_CAP`): each question that reaches the LLM adds 1, once (its rewrite and answer count together). A weak search that never calls the LLM adds nothing. At the cap the workspace is in verified-answers-only mode until midnight: `meta.mode = "verified_only"`, no rewrite, no LLM call; a close approved verified answer is served (`answer_type = verified`, `done.verified = {id, question}`, `messages.verified_answer_id`), otherwise an `error` event `daily_cap` with a clear message.
- E6 order: each provider is retried (`LLM_RETRIES`, doubling backoff), then the next provider (E1 chain); when all fail, a close approved verified answer is served; if none matches, the friendly `llm_unavailable` message.
- `find_verified_answer()`: approved answers in the viewer's workspace, cosine similarity of question embeddings ≥ `VERIFIED_MATCH_MIN_SIMILARITY` (0.92). An answer is skipped if any of its source documents fails the one permission filter (a staff-only or replaced source hides it from members). Knowledge-gap answers (no sources) are served. Prompt 6 (F3) adds matching before every answer, the feature flag and the near-miss rule.
**Files:** `app/services/ask_limits.py` (`check_ask_limits`, `WorkspaceQuota`), `app/core/ratelimit.py` (`hit_daily`, `add_daily`, `kolkata_day`), `app/services/verified.py`, `app/services/answer.py` (`_verified`, verified-only branch), `app/api/ask.py`.
**Tests:** `test_ask_limits.py` (21: 10/min, daily, per account, staff, guests per IP across accounts, 5/min default, too-long question not counted, cap → no LLM call, cap still serves verified, no rewrite at the cap, weak questions not counted, follow-up counted once, cap per workspace, Kolkata midnight, hashed keys), `test_verified_fallback.py` (13).
**Interview Qs:**
1. *Why count the workspace cap only when the LLM is really called?* The cap protects the provider quota. A "not found" from a weak search costs nothing, so it should not block other students.
2. *Why may a verified answer be hidden from a member?* It was written from sources. If one source is staff-only, showing the answer would leak that document's content, so the same permission filter decides.

## P5 CLI: ask questions from the terminal (scripts/ask_client.py)
**Why:** test answers end to end (login, CSRF, streaming, citations) before the chat page exists.
**How it works:** `AskClient` extends `DocsClient` (same cookie and CSRF handling). `--guest` starts a demo guest session instead of logging in. Commands: `ask QUESTION` (streams the answer, then prints each citation as `[S1] Title · date · page`), `chat` (follow-ups keep the conversation id), `search QUERY` (ranked hits with RRF score, similarity and ranks, no LLM), `batch FILE --out table.md` (one line per question: `question | expected title words | expected pages`; `NOT_FOUND` as the expected title for unanswerable ones). The batch table has: answer type, citations valid? (every sentence has a valid [S#]), correct page?, cited pages, latency. On a per-minute 429 it waits `Retry-After` and tries again; a daily limit stops it.
**Files:** `scripts/ask_client.py`. **Tests:** `test_ask_client.py` (22, mock API).
**Interview Q:** *Why reuse the browser's login flow in a CLI instead of a backdoor token?* The CLI then tests the exact path the web app uses (cookies, CSRF, rate limits), and there is no extra way into the API to secure.

## P5 Live check and weak-search threshold (SPEC E3)
**Live run (real API, bge-m3, qwen2.5:3b, temporary staff account with draft preview, deleted afterwards):** for 10 answerable questions the top search hit was the right document every time (best similarity 0.58–0.71); 8 off-topic questions scored 0.29–0.56. Keyword (AND) matches were rare (4 of 18), so vectors carry most questions. "What is the minimum attendance required?" → "75% [S1]" citing the Attendance Policy page 1 (27 s with model warm-up); "Who won the cricket world cup?" → not found in 0.3 s with no LLM call.
**Threshold:** `SEARCH_MIN_SIMILARITY` 0.45 → 0.50. It blocks the clearly off-topic questions without an LLM call; borderline ones (wifi password 0.51, passport 0.50, bus pass 0.56) go to the model, whose NOT_FOUND / zero-citation rules are the second gate. Refusing a real question is worse than one extra LLM call.
**Found:** Ollama's OpenAI endpoint used only 2,050 of ~6,000 prompt tokens (live `llm_prompt_truncated` warning). Fix on the laptop: Windows environment variable `OLLAMA_CONTEXT_LENGTH=8192`, then restart Ollama.
**Interview Q:** *How did you choose the similarity threshold?* From measured scores on real documents: answerable vs off-topic questions, then a value below the lowest answerable score, because a false "not found" costs more than one extra LLM call.

## P5 docs_client: confirm and publish several documents with one login
**Why:** the owner must publish 9 drafts and confirm 2 personal-data flags under their own admin account (B7 records who confirmed; the audit log records who published). One login per command and the 5-logins-a-minute limit (A6) made 11 separate commands slow.
**How it works:** `confirm-personal-data ID...` and `publish ID...` take one or more ids; each document is tried in turn, a refused one is printed as `REFUSED` and the others continue; the exit code is 1 if any was refused.
**Tests:** `test_docs_client.py` (+2: one login for three ids, a 409 in the middle does not stop the rest).

## P5 Real-model run: the owner's 10 questions on qwen2.5:3b (SPEC D, E)
**Setup:** `OLLAMA_CONTEXT_LENGTH=8192` (the model now loads with an 8,192 context; real prompts were 1,826–4,028 tokens, no `llm_prompt_truncated` warning). The owner published the 9 needed drafts and confirmed the 2 personal-data flags under their admin account. Asked as a temporary member (published documents only); the account and its messages were deleted afterwards.
**Result:** 8 answered + 2 not found (both without an LLM call, 0.1–0.2 s). Citations: 7 fully cited, 1 partly (Q8: one sentence of two). Correct document and page: 8 of 10. Latency 7–16 s per answer on the GTX 1650.
**Failures:**
- Q4 (version test, "last teaching day"): answered "02 December 2026 (Tuesday)" but cited the AY 2025-26 calendar. Root cause: Circular 10 is a scan; OCR turned "02nd December 2026" into `02"4` / `0254 December 2026` (the superscript "nd"). The model could not read the date in the newest source and copied "02 … Tuesday" from the 2025 calendar, changing the year (2 Dec 2026 is a Wednesday). The prompt already says "prefer the newest document date" (answer-v1 rule 5); it could not help because the newest date was unreadable.
- Q2: the right answer ("one week post the event", page 4) but cited [S1] page 2 (also about OD claims). A small-model citation slip.
**Scorer fix (rule 9):** `sentence_coverage` split "B.Sc." and "B. Tech" as sentence ends, so Q6 looked partly cited. Root cause: the regex splits after any ". " before a capital. Fix: a piece ending in a short abbreviation ("B.", "B.Sc.", "Dr.") is joined to the next. Test: the exact Q6/Q8 answers.
**Memory incident:** with qwen2.5:3b (8k context) and bge-m3 loaded, Docker, VS Code and the browser, Windows briefly ran out of memory (PowerShell and `docker compose` failed to start). It recovered when Ollama unloaded the idle models after 5 minutes.
**Interview Q:** *Your answer had the right date. Why count it as a failure?* It cited a document from the previous academic year and changed its year. That is the right date by luck, and the student can't verify it from the citation. In a helpdesk, a correct answer with the wrong source is still a trust failure.

## P5 A: OCR ordinal dates repaired (SPEC C6; owner's Q4)
**Problem:** Circular 10 is a scan. OCR read the raised "nd" of "02nd December 2026" as junk: `02"4 December`, `0274 December`, `0254 December`, `034 November`, `04t: November`. The newest source's date was unreadable, so the answer model copied a date from last year's calendar.
**Fix:** `fix_ocr_ordinal_dates()` runs on every OCR line (never on normal PDF text). Right before a month name it turns a day + ordinal into the plain day: normal suffixes (`02nd`, `28th`), a quote plus 1–2 characters (`02"4`), 1–2 letters plus `:`/`;` (`04t:`), and a zero-padded day plus 1–2 digits (`0274`, `034`). The digit form needs the leading 0, so a year like "2026 December" or "1874 December" is never touched; month words inside other words ("Mayank") don't count.
**Scan of stored OCR chunks:** only Circular 10 had real misreads (8). Other matches were normal ordinals ("31st January") that were already readable. Published documents can't be reprocessed (SPEC B2), so Circular 10 is deleted and uploaded again; `docs_client delete ID` was added for that (it shows the document, then deletes it; the API audits the delete).
**Files:** `app/ingest/parsing.py` (`fix_ocr_ordinal_dates`, `_clean_ocr_line`), `scripts/docs_client.py` (`delete`).
**Tests:** `test_ocr.py` (+19: the exact Circular 10 misreads, normal ordinals, 8 texts that must not change), `test_docs_client.py` (+1).
**Interview Q:** *Why only repair digits after a leading zero?* "0274 December" can only be a padded day plus junk, but "2026 December" or "1874 December" could be a real year. A rule that rewrites real data is worse than the OCR error it fixes.

## P5 B: Prompt answer-v2 (SPEC E2; owner's Q4)
**Why:** in Q4 the model changed a year it copied, and it did not say which circular changed the date.
**What changed (answer-v1 kept unchanged for comparison):** the prompt now explains the label (`[S#] Title · YYYY-MM-DD · page`: the date is the document date). New rule 3: "Copy dates, years and numbers exactly as they appear in the source. Never change them." Rule 5: if sources disagree, prefer the newest document date *from its label* and name the document that changed it ("changed by Circular 10 dated 18 Nov 2026"). The example shows two disagreeing sources.
**How the version is chosen:** setting `ANSWER_PROMPT_VERSION` (default `answer-v2`, must match `answer-v<N>`). `create_app` loads the file at startup, so a missing or broken prompt stops the app instead of failing on the first question. The version is saved with every answer.
**Tests:** `test_prompts.py` (+6: v1 still loads, v2 rules, the label format in the prompt matches `make_label`, settings validation, startup refuses a missing prompt), `test_ask_api.py` (+1: the setting decides which prompt is sent and saved).
**Interview Q:** *Why make the prompt version a setting instead of a code constant?* You can switch back to v1 without a deploy if v2 turns out worse, and evals can run the same questions on both.

## P5 D: Grounding check (owner's rule) and dropping uncited sentences (SPEC E2, E3)
**Why:** a small model can copy a wrong year (Q4) or leave a sentence without a source (Q8). A cheap check in code catches both without another LLM call.
**How it works (`app/services/grounding.py`), after the citation check:**
1. Markers written after the full stop are moved before it ("75%. [S1]" → "75% [S1]."), so each marker belongs to its sentence.
2. The answer is split into units: sentences (not at "B.", "B.Sc.", "Dr."), or a whole bullet list with its "… used for:" line, so one citation at the end of a list covers the list.
3. A unit without a valid [S#] is dropped (the E2 rule "cite after every sentence").
4. Every number in a unit must appear in the text or label of a source *that unit cites*. The label counts, so "changed by Circular 10 dated 18 Nov 2026" is grounded by `[S2] … Circular 10 · 2026-11-18`. Leading zeros don't matter (07th = 7), Indian digit grouping is ignored (1,00,000 = 100000), ":00" is ignored, and "2027-28" matches "2027-2028". A full year must be written as in the source: "AY 2025-26" does **not** ground "2026" (exactly the Q4 mistake).
5. Nothing left → `not_found`. The `done` event carries `checks: {dropped_uncited, dropped_ungrounded}`; the log line `answer_sentences_dropped` has counts only (dropped text may hold personal data). The saved answer is the checked text.
**Known limit:** "hall B. It is…" is read as one unit (the "B." abbreviation rule needed for "B. Tech"); that only makes the check more lenient, never drops a good sentence.
**CLI:** the batch table has a "Dropped" column ("1 uncited, 0 ungrounded").
**Tests:** `test_grounding.py` (24, built from the real run's answers: Q4's mistake dropped, Q8's uncited sentence dropped, Q7's list kept, numbers only from the sentence's own sources), `test_ask_api.py` (+4).
**Interview Q:** *Why check numbers and not words?* Dates, amounts and percentages are the facts students act on and the easiest for a model to change; words are paraphrased all the time, so a word check would drop good answers.

## P5 Fix: flaky tests (two causes, both reproduced)
**1. Rate-limit windows (rule 9).** Problem: a full run failed twice and passed on the rerun. Cause: per-minute limits use fixed windows on the real clock; a test making 11 requests can cross a minute boundary, the count starts again and the expected 429 never comes. Fix: the limiter reads time through `ratelimit._clock()`, and an autouse fixture pins it 30 s into a minute; `test_window_boundary_starts_a_new_count` shows why.
**2. HNSW and dead rows.** Problem: two older vector tests (`test_models`, `test_ingest`) sometimes got a wrong chunk or `None`. Cause: every test rolls back, but rolled-back chunks stay in the HNSW index until VACUUM; the new tests add thousands, many with the very vector those tests search for. A plain index scan takes its 40 best candidates, drops the invisible ones, and can lose the live row (reproduced: 400 dead rows → `None`). Production search is safe: `hybrid_search` uses pgvector's iterative scan (`test_search_dead_rows.py` proves it finds the live chunk). Fix: those two tests check cosine ordering, not the index, so they use an exact scan (`enable_indexscan = off`). After the fixes: 4 full runs in a row green.
**Interview Q:** *Why not just rerun flaky tests?* A flaky test hides real bugs and teaches everyone to ignore red builds; here one cause (dead index entries) is also a real production risk worth knowing about.

## P5 Fix: lists without bullet marks, list numbers, and the CLI's final text (SPEC E3, E4)
**Found in:** the answer-v2 run of the owner's 10 questions.
**1. Lists without marks (Q7).** The model wrote "…can be used for:" then "a. Field data collection" and four more lines with no bullet marks. The grounding check only knew "-", "*", "•" and "1." items, so each line was a separate sentence, and the 5 uncited lines were dropped; only the last line (with [S1]) was kept. Fix: after a line ending in ":", plain lines also belong to the list, up to the first one that has a [S#]; "a." / "b)" count as list marks (lowercase only, so "B. Tech …" at the start of a line is still a sentence).
**2. List numbers.** "2) Item" put the number 2 in the check, so a numbered list could be dropped as "ungrounded" when the source had no 2. Fix: `_claimed_numbers()` removes [S#] markers and list marks before collecting numbers.
**3. CLI display.** `ask_client` printed only the streamed tokens for an `answer`, so Q7/Q8 looked unchanged although the server had dropped sentences. Fix: `print_result()` prints `done.content` when it differs from the streamed text (ignoring a marker moved before the full stop). The table scorer also skips list marks, so Q7 is no longer "partly".
**Files:** `app/services/grounding.py` (`_LIST_ITEM`, `_paragraphs`, `_claimed_numbers`), `scripts/ask_client.py` (`print_result`, `sentence_coverage`).
**Tests:** `test_grounding.py` (+9: the exact Q7 text, an unmarked list without a citation, a list ending at its citation, 5 list-mark forms, "B. Tech" at a line start), `test_ask_client.py` (+5).
**Interview Q:** *The model's output is free text. How do you keep a rule-based check from destroying good answers?* Test it on real model output, not only hand-written examples: the Q7 list shape never appeared in my tests, only in the real run. Each such shape becomes a test.

## P5 answer-v2 run and the Q4 investigation
**Run:** same 10 questions, member view, qwen2.5:3b, answer-v2 plus the grounding check, after Circular 10 was re-uploaded. 7 answered, 3 not found. All 7 answers fully cited; correct page 8/10 (Q2 still cites page 2; Q4 failed).
**Q4:** retrieval is right: Circular 10 (02 December 2026) is [S2], Circular 06 (01 December) is [S1]. But 5 of the 8 sources are the AY 2025-26 calendar, and one row reads "Last Teaching Day 02.12.2025 Tuesday". The model writes "02 December 2026 (Tuesday)" and cites that calendar (v1, and v2 without the example) or the newest document, Circular 13 (answer-v2). Neither source holds "02 … 2026", so the grounding check drops the sentence and the answer is "not found". Three prompt variants (stricter rule 5, no example, no "name the changer" rule) changed nothing.
**Lesson:** a 3B model links a citation to the source whose wording looks most like the question, not to the newest one. The grounding check turns a wrong citation into an honest "not found".
**Interview Q:** *Is "not found" a better result than a right date with the wrong citation?* Yes for a helpdesk: the student is sent to a coordinator instead of trusting a citation that does not say what the answer says. But it is still a miss, so it stays on the failure list.

## P5 D4: at most 2 chunks per document in the answer context (owner's decision for Q4)
**Why:** in Q4 the AY 2025-26 calendar filled 5 of the 8 sources, so short circulars had less room and the small model had more chances to cite the wrong row.
**How:** `hybrid_search` now returns `candidates` (the whole RRF list, best first) next to `hits` (the top 8, unchanged for GET /search). `build_context(candidates, max_sources=8, max_per_document=2)` keeps a document's 2 best-ranked chunks, skips the rest and fills the freed places with the next documents. Duplicates and chunks that don't fit the token budget don't use up a document's places. Setting: `CONTEXT_MAX_CHUNKS_PER_DOC` (default 2).
**Files:** `app/services/search.py` (`SearchResult.candidates`, `rrf_merge(top_n=None)`), `app/services/context.py` (`build_context`), `app/services/answer.py`, `app/core/config.py`.
**Tests:** `test_context.py` (+5), `test_search.py` (+2), `test_ask_api.py` (+2: a long calendar can't crowd out a circular; the cap comes from settings).
**Interview Q:** *Why cap per document instead of lowering top-k?* Lowering k drops good sources from every document; the cap only stops one long document from taking all the places, so different documents (often the newer circular) get in.

## P5 Fix: tests could see real third-party secrets
**Problem:** after the owner put a real GROQ_API_KEY in .env, `test_real_provider_without_its_key_gives_a_clear_error` failed. **Cause:** Docker passes the real .env to the container; `conftest.py` forced fake providers but left real keys in the environment, so a test could even have reached Groq. **Fix:** conftest sets GROQ_API_KEY, GEMINI_API_KEY, SMTP_PASSWORD and SENTRY_DSN to "" before any app import (an empty environment variable also wins over the repo .env file). **Test:** `test_tests_never_see_real_third_party_secrets`.
**Interview Q:** *Why blank the variables instead of deleting them?* Settings also read the repo .env file on a host; a deleted variable would fall back to the file's real value, an empty one wins over it.

## P5 E3: a closing citation covers its paragraph (owner's Q8 decision)
**Why:** in Q8 the dropped uncited sentence was the actual answer ("The B. Tech 7th Semester exams were not postponed"), and only "They will proceed as scheduled [S1]." was left.
**Rule:** the [S#] of a paragraph's last sentence also covers the earlier sentences of that paragraph. Their numbers are still checked against that source. The cover counts only if the last sentence is kept, so a kept sentence is never left without a marker after it. A paragraph ends at a blank line (Markdown); a single line break (Groq's "  \n" hard break) stays inside it; a list is its own paragraph.
**Bug found on the way (rule 9):** the first version treated every line as a paragraph. Groq gpt-oss answered Q4 correctly, wrote a hard break, then the cited sentence, and the check dropped the answer sentence. Fixed with the blank-line rule; test with the exact text.
**Files:** `app/services/grounding.py` (`_paragraphs` returns a paragraph number, `ground_answer` computes covers), `scripts/ask_client.py` (scorer uses the same rule).
**Tests:** `test_grounding.py` (+8), `test_ask_api.py` (+1, 1 changed), `test_ask_client.py` (cases updated).
**Interview Q:** *Doesn't this weaken "cite every sentence"?* Slightly, inside one paragraph only, and the numbers are still checked. Models often cite once per paragraph; dropping the first sentence removed the real answer, which is worse for the student than a paragraph-level citation.

## P5 E3: the citation follows the words (owner's Q2: page 2 vs page 4)
**Root cause:** chunks never span pages and the labels are right. The model got [S1] page 2 ("at least a week in advance … Post the event") and [S2] page 4 ("submit the ODs latest by one week post the event"), wrote page 4's words and attached [S1]. Our code checked numbers, not words, and this answer had no number.
**Fix:** for a sentence with one citation, count the longest run of words it shares with each source. The marker moves to another source only if that one source shares at least 4 words in a row, the run covers at least 60% of the sentence (it is really quoted from there), and it is 2 words longer than the cited source's run; ties never move. The number check then runs against the new source. `done.checks.moved_citations` and the log line `answer_checked` count moves.
**Bug found on the way (rule 9):** without the 60% rule, Groq's own-words answer "You must submit your OD claim within one week after the event [S2]" (right page) was moved to the Attendance Policy, which shares only "within one week after" (4 of 12 words). Test with the exact case.
**Files:** `app/services/grounding.py` (`shared_run`, `better_source`, `repoint`), `app/services/answer.py`, `scripts/ask_client.py` (shows "1 citation moved").
**Tests:** `test_grounding.py` (+11), `test_ask_api.py` (+1: a fake model cites page 1 with page 2's words; the saved citation is page 2).
**Interview Q:** *Why not ask the model to fix its own citations?* Another LLM call costs time and can make the same mistake; a verbatim word match is cheap, explainable and only acts when the evidence is strong.

## P5 Groq run and the retired model
**Finding:** the configured `GROQ_MODEL=llama-3.1-8b-instant` no longer exists (HTTP 404 `model_not_found`); the key itself works. The chain fell back correctly: the student saw "The AI helper is not available right now". The default is now `openai/gpt-oss-20b` (listed by GET /models for the key; tested on the 10 questions). The owner must change the GROQ_MODEL line in their own .env.
**How it was run:** a one-off API container with `LLM_PROVIDERS=groq` on port 8001 (the dev API and .env unchanged), a temporary member account, 35 s between questions for the free-tier per-minute token limit.
**Interview Q:** *How do you notice a provider retiring a model?* The 404 shows in the log line `llm_stream_failed`; Sentry and the uptime check (Prompt 10) should alert on a run of `llm_unavailable` answers.

## P5 Fix: reasoning models need a bigger answer budget (SPEC E1)
**Problem:** in the full Groq run Q4 came back "not found" with exactly 700 completion tokens. **Cause:** gpt-oss is a reasoning model; its hidden reasoning tokens come from the same `max_tokens` budget, and this time it used all 700, so no answer text was sent (`finish_reason: "length"`). **Fix:** `LLM_MAX_TOKENS` 700 → 2000 (qwen2.5:3b stops after ~50 tokens, so it costs nothing there), and the client logs `llm_answer_cut` whenever a provider reports `finish_reason: "length"`. **Check:** Q4 asked 3 more times on Groq: right 3/3, using 766, 778 and 1532 completion tokens. **Tests:** `test_llm_client.py` (+4).
**Interview Q:** *Why did the answer become "not found" and not an error?* The stream ended normally with no text, so there were no valid citations, and the not-found rule applied. The new warning makes this kind of silent failure visible in the logs.

## P5 Final run (owner's 10 questions)
| | Ollama qwen2.5:3b | Groq openai/gpt-oss-20b |
|---|---|---|
| Answered / not found | 7 / 3 | 8 / 2 |
| All answers fully cited | yes | yes |
| Right document and page | 9/10 (Q4 fails safely) | 10/10 (Q4 3/3 after the token fix) |
| Latency per answer | 9–18 s | 1–2.5 s |
v1 → final on Ollama: Q2 page fixed (citation moved), Q8 whole answer kept and cited, Q4 changed from a wrong citation to an honest "not found".
**Interview Q:** *What did the real-model runs find that unit tests did not?* Every shape of model output that broke a rule: lists without bullet marks, Markdown hard breaks, paraphrases sharing a stock phrase, reasoning tokens eating the budget, and a retired model name. Each became a test with the exact text.

## P6.1 K1/K2: API support for the web app (source viewer, example questions, no-store)
**Feature:** `GET /sources/{chunk_id}` returns the text behind one [S#] citation (title, date, page, section, `is_ocr`, chunk text); `/me` now lists `workspace.example_questions`; every API response carries `Cache-Control: no-store`.
**Why:** citation events carry no chunk text (they are saved with each message), so the chat's source viewer needs a read path. K2 says API responses are never cached.
**How it works:** the source endpoint selects through `visible_chunks(viewer, preview_drafts)` (the one permission filter, rule 3), so a member or guest gets 404 for a draft, staff-only, replaced or other-workspace chunk, the same as a missing id. Staff see drafts only with `preview_drafts=true` (B6); replaced versions stay hidden even from staff. 60 reads/minute per user. Example questions come from `workspaces.settings["example_questions"]` (bad values are skipped, at most 6). `NoStoreMiddleware` is the outermost middleware, so errors (401, CSRF 403, 500) are covered too; the answer stream keeps its own `no-cache, no-store`.
**Files:** `app/api/sources.py` (`get_source`), `app/core/cache.py` (`NoStoreMiddleware`), `app/api/auth.py` (`example_questions`, `WorkspaceOut`), `app/main.py`.
**Tests:** `test_sources.py` (9: fields, 6 hidden statuses, guest, staff preview, other workspace, bad id, 401, rate limit), `test_web_support.py` (7), role matrix row (guest 404: their workspace is the demo one).
**Interview Q:** *Why 404 and not 403 for a hidden chunk?* A 403 would confirm the id exists; 404 tells an attacker nothing, the same rule as IDOR (A1).
**Interview Q:** *Why set no-store in the API instead of only in Caddy?* The API knows its responses are private; one middleware covers dev, tests and production, and Caddy (J1) can't forget it.

## P6.2 K1: typed API client, CSRF header and single-flight refresh (fixes "two refreshes log you out")
**Feature:** every web call goes through `apiFetch`; a typed client (`api`) built with openapi-fetch from types that openapi-typescript generates from `apps/api/openapi.json`.
**Why:** the access cookie lives 15 minutes. When it expires, a page often fires several requests at once; each gets 401. If each sent its own POST /auth/refresh, the second would reuse an already-rotated refresh token, the server would treat it as theft (A3 reuse detection) and revoke the family: the user is logged out. This was a known issue since Prompt 3.
**How it works:** one module-level promise `refreshing`: the first 401 starts the refresh, every other 401 awaits the same promise, then all retry once. A counter `generation` goes up after each successful refresh; a request whose 401 arrives after a refresh already finished just retries. Auth endpoints (login, refresh, …) never trigger a refresh. A refused refresh calls `onSessionEnded` listeners (the app shows the login page). State-changing requests copy the `csrf_token` cookie into `X-CSRF-Token` (A4); the retry reads the cookie again because a refresh sets a new CSRF value. Each request is cloned before sending, so the retry can resend the body.
**Generation:** `npm run gen:api` runs openapi-typescript 7.13 through `npx` with TypeScript 5.9 (openapi-typescript's peer) because the app itself uses TypeScript 7. CI regenerates and fails if `schema.d.ts` differs. The web container mounts `apps/api/openapi.json` read-only at `/api/openapi.json`, so the same `../api/openapi.json` path works in Docker, on Windows and in CI.
**Files:** `apps/web/src/api/http.ts` (`apiFetch`, `refreshSession`, `onSessionEnded`), `src/api/client.ts` (`api`, `unwrap`, `ApiError`), `src/api/schema.d.ts` (generated).
**Tests:** `http.test.ts` (10: CSRF on unsafe methods only, 5 parallel 401s → 1 refresh and 5 successes with their own bodies and the new CSRF value, late 401 → no second refresh, refused refresh → session ended, network error, auth paths, refresh per expiry), `client.test.ts` (4).
**Interview Q:** *Why not refresh the token on a timer before it expires?* Timers drift, sleep with the laptop and run in every tab; reacting to 401 with one shared promise is simpler and also handles a server-side logout.
**Interview Q:** *Why can't the 5 requests just each refresh?* Refresh tokens rotate and are single use; a second use of the same token is exactly what a thief's replay looks like, so the server revokes the whole family by design.

## P6.3 K1: auth pages, app shell and route guards (fixes "email pages missing")
**Feature:** start page (workspace code + "Try the demo"), `/w/{slug}/login`, `/w/{slug}/signup`, `/w/{slug}/forgot-password`, `/verify-email#token=…`, `/reset-password#token=…`, a logged-in shell with a role-based menu, and route guards.
**Why:** the email links have pointed to `/verify-email` and `/reset-password` since Prompt 3, but no page existed.
**How it works:** the email token is in the URL *fragment*: browsers never send it to any server, log line or Referer. The page reads it in its first render, removes it from the address bar with `history.replaceState`, and sends it once in a POST body. React's dev mode runs effects twice, and the token works only once, so a ref makes sure only one request is sent. `GET /me` (TanStack Query, memory only) says who is logged in; a refused refresh empties the cache and shows the start page. The last workspace slug (no personal data) is kept in localStorage so the verify page can link to the right login. Menu: Ask (everyone), Documents (staff, admin), Users (admin); Escalations, Approvals and Insights are shown disabled (`aria-disabled`, "Soon") until Prompts 7–8. Guests see a banner with the end time of their 2-hour session.
**Files:** `src/pages/auth.tsx` (`StartPage`, `LoginPage`, `SignupPage`, `ForgotPasswordPage`, `VerifyEmailPage`, `ResetPasswordPage`), `src/auth/session.ts` (`useMe`, `useLogout`, `useStartDemo`, `takeFragmentToken`), `src/components/AppShell.tsx` (`MENU`, `RequireAuth`), `src/components/ui.tsx` (44 px buttons, 16 px inputs, accessible dialog), `src/App.tsx`, `src/test/render.tsx`.
**Tests:** `auth.test.tsx` (16): token sent once and removed from the URL, never logged, never in a query string; used link message; reset with mismatched and matching passwords; login error and success; sign-up and forgot-password messages; bad workspace code; demo button; guards; menus by role. (The placeholder `App.test.tsx` was replaced by these; its "one main landmark" check moved here.)
**Interview Q:** *Why a fragment and not `?token=`?* Query strings reach the server's access log, proxies and the Referer header of the next page; a fragment stays in the browser.
**Interview Q:** *Why is the role check in the web app not a security control?* Anyone can change browser code; the API checks every role on every request (role matrix). The web guard only avoids showing pages that would fail.

## P6.4 K1: chat page (streaming, citation chips, source viewer, badges, examples)
**Feature:** `/chat` streams the answer from `POST /ask`; `[S#]` markers become chips; a chip (or a row in the "Sources" list under the answer) opens the source viewer (title, date, page/section, chunk text); badges "Verified answer", "Not found", "Scanned text, may contain small errors" (any cited chunk with `is_ocr`) and "Today: verified answers only"; example questions from the workspace (or 3 defaults); staff can tick "Include drafts (staff preview)" (B6). Follow-up questions keep the `conversation_id` from `meta`.
**Why streamed text is replaced:** the grounding check (Prompt 5) may drop sentences after they were streamed. Tokens are only a preview; `done.content` and `done.citations` are the truth, so a dropped sentence disappears when `done` arrives. A stream that ends without `done`/`error` says "The answer stopped halfway".
**How it works:** `EventSource` can only GET, so `readSse` reads the POST body stream by hand: events end at a blank line, pieces can split anywhere (even inside a UTF-8 letter, so `TextDecoder` runs in stream mode), CRLF is normalised (a CR at the end of a piece waits for its LF). Markdown is rendered by react-markdown with `skipHtml`, images (and script/iframe/style) disallowed, and links only for http(s) with `rel="noopener noreferrer nofollow"`; `[S#]` is rewritten to an internal `#cite-N` link that the custom `a` renders as a chip, only if that citation exists. Inline chips stay small (an invisible `::before` layer gives a 44 px tap area without making lines taller); the Sources list has full 44 px rows. A hidden `role="status"` line says "Answering…" / "Answer ready." for screen readers instead of reading every token. Feedback buttons are hidden: their API comes in Prompt 8 (G1).
**Files:** `src/pages/Chat.tsx` (`ChatPage`), `src/chat/sse.ts` (`readSse`), `src/chat/ask.ts` (`askStream`, event types), `src/chat/AnswerMarkdown.tsx` (`linkMarkers`, `AnswerMarkdown`), `src/chat/SourceViewer.tsx`.
**Tests:** `sse.test.ts` (5), `AnswerMarkdown.test.tsx` (5: chips, unknown markers, no raw HTML/img/script, no javascript: links, lists), `Chat.test.tsx` (10: streamed preview replaced by done, source viewer, hidden source error, not found, verified, error and 429, stream cut, examples + follow-up conversation id, staff draft toggle, 500-character limit).
**Interview Q:** *Why not `dangerouslySetInnerHTML` with a sanitizer?* The model's output is untrusted (it can echo prompt-injected text). Never producing HTML is simpler and safer than cleaning it; Markdown elements are built by React, which escapes text.
**Interview Q:** *Why not let the browser's EventSource handle reconnects?* An answer is one POST per question; a silent reconnect would ask again and count twice against the limits. The page shows a clear "ask again" message instead.

## P6.5 K1: staff documents on phone and PC
**Feature:** `/documents` (list with status filters, upload) and `/documents/{id}` (details and date edit, personal-data review and confirm, publish, upload new version, unpublish, delete, reprocess, draft preview, other versions).
**Why:** until now staff used `scripts/docs_client.py` in a terminal. Staff will mostly do this from a phone.
**How it works:** TanStack Query hooks in `src/documents/api.ts`; the list and the detail refetch every 3 s while a document is `processing` (the Celery worker changes it), and stop when nothing is processing. Upload sends `multipart/form-data` through the typed client (`bodySerializer` returns the `FormData`; the browser sets the boundary), checks type and 20 MB in the browser first (the server checks again: magic bytes, pages, duplicates), then opens the new document's page. Buttons appear only when the status allows them (Publish only for drafts; Unpublish only when published). Publish is disabled with the reasons listed until the date is set and personal data is confirmed (B4, B7). Publish, unpublish and delete open a confirm dialog (bottom sheet on phones); the publish dialog names the version that will become "replaced". A 409 from the server is shown as its message. Changing a draft's title or date warns that it is processed again.
**Test gotcha:** Vitest with jsdom 31 can't send a jsdom `File` inside `FormData` as a fetch body. `src/test/setup.ts` swaps in Node's own `File` and `FormData` (not `Blob`, or Vitest's converter grabs them).
**Files:** `src/pages/Documents.tsx`, `src/pages/DocumentDetail.tsx` (`publishBlockers`, `DetailsForm`, `PersonalDataReview`, `DraftPreview`, `Versions`), `src/documents/api.ts`, `src/documents/UploadDialog.tsx`.
**Tests:** `Documents.test.tsx` (12): list badges and filter, upload fields sent, wrong type and >20 MB refused locally, date needed and saved, personal data confirm, publish confirm names the replaced version, 409 message, delete cancel/confirm, unpublish, reprocess, draft preview with OCR note, new version upload.
**Interview Q:** *Why poll instead of WebSockets for "processing → draft"?* Processing takes seconds to a minute and only staff watch it; a 3-second poll only while something is processing is simple, needs no extra server piece, and stops by itself.
**Interview Q:** *The button is hidden in the UI, so is the action safe?* No: hiding is for usability. The API enforces the status machine (409) and roles (403) for every request.

## P6.6 K1: admin users page and "Try the demo"
**Feature:** `/admin/users` (admins only) lists accounts (guests are not listed by the API) with a role picker per user; the start page has a "Try the demo" button (built in 6.3) that starts a 2-hour guest session in the public demo workspace and opens the chat.
**How it works:** picking a role opens a confirm dialog that explains what the role can do; confirming sends `PATCH /admin/users/{id}`. Demoting yourself gets an extra warning and a red button. The server's "last admin" rule (409) and audit log (A9) stay the only real protection; the page shows the server message. "Try the demo" calls `POST /auth/guest` (per-IP limit on the server), puts the returned user in the `me` cache and goes to `/chat`; the guest banner shows when the session ends, and the menu says "Leave the demo" instead of "Log out".
**Files:** `src/pages/AdminUsers.tsx`, `src/pages/auth.tsx` (`DemoButton`), `src/auth/session.ts` (`useStartDemo`).
**Tests:** `AdminUsers.test.tsx` (4: change after confirm, cancel sends nothing, last-admin 409 + self-demote warning, staff redirected), demo button test in `auth.test.tsx`.
**Interview Q:** *Why confirm a role change?* A role select on a phone is easy to change by accident, and the change takes effect at once (roles are read from the database on every request).

## P6.7 A8/K1: fictional demo documents and the seed-demo command
**Feature:** `demo_docs/` (committed) holds 5 fictional PDFs for "AskDesk Demo College": Examination Rules 2026 (v1, January) and its Revised version (v2, June: reporting time 30 → 45 minutes, supplementary fee Rs. 500 → 750, revaluation 7 → 10 days), Holiday List 2026 (a ruled table), Library Rules, Fee Payment Q&A, plus `demo_docs.json` (titles, dates, which file replaces which, 5 example questions). `python -m app.seed_demo` loads them into the demo workspace.
**Why:** "Try the demo" needs public data. The owner chose fictional files (2026-12-16): nothing real can leak, and the v1 → v2 pair shows the version-aware answer (a guest asking "What time should I reach the exam hall?" must get 45 minutes, never the replaced 30).
**How it works:** `scripts/make_demo_docs.py` writes the PDFs with the test fixture builder (deterministic bytes, no personal data, every page says "fictional"). `seed_demo` reads the manifest, runs every B1 check, skips files already in the workspace (same SHA-256), runs the same ingestion as the Celery job (synchronously, with the configured embedder: Ollama bge-m3 in development), stops if personal data is found, and publishes through `services/publishing.publish` — the SAME function the API's publish endpoint now calls (moved out of `api/documents.py`, behaviour unchanged, existing publish tests green). A "replaces" file becomes version 2 of that group, so v1 becomes "replaced". Audit rows have no actor (the command, not a person). It refuses any non-demo workspace. A leftover draft from an interrupted run is published on the next run.
**Live run (dev database, real bge-m3):** 5 published, Examination Rules v1 replaced, 5 example questions set.
**Files:** `demo_docs/`, `apps/api/scripts/make_demo_docs.py`, `app/seed_demo.py` (`load_manifest`, `run_seed_demo`), `app/services/publishing.py` (`lock_group`, `mark_linked_answers`, `publish`), `app/api/documents.py`, `docker-compose.yml` (mounts `demo_docs` at `/demo_docs`).
**Tests:** `test_seed_demo.py` (15): all published and v1 replaced with audit rows, a guest's search finds 45 minutes and never the replaced rules, re-run adds nothing, leftover draft, private workspace refused, missing workspace, personal data stops the seed, too-little-text stops it, 5 bad manifests (missing file, path traversal, bad date, unknown "replaces", missing field), missing manifest, fictional/no "@" check, committed files are byte-identical to the generator.
**Interview Q:** *Why move publish into a service instead of copying it?* The replace rule (lock the group, mark the old version, flag verified answers, audit) must be identical for every caller; two copies would drift.
**Interview Q:** *Why run ingestion synchronously in the seed instead of queueing Celery jobs?* The command must finish with everything published and report problems in the terminal; it runs once, so waiting a few seconds is fine.

## P6.8 K2: installable app, phone-first layout, nothing cached
**Feature:** `manifest.webmanifest` (name, `display: standalone`, start URL `/`, theme colour, icons 192, 512 and a maskable 512), `apple-touch-icon` (180) and an SVG favicon; `Cache-Control: no-store` from the Vite dev and preview servers (the API already sends it, 6.1); no service worker.
**Why:** students mostly use phones (D3). "Add to Home screen" needs a manifest with icons (Android) or an apple-touch-icon (iPhone). K2 also says logged-in pages and API answers are never cached.
**How it works:** `scripts/make-icons.mjs` draws the icon (blue rounded square, white speech bubble, blue check) with anti-aliased distance functions and writes PNGs with Node's zlib: no image package, deterministic output. The maskable icon keeps the drawing in the middle 70 % because Android crops it to a circle; the iPhone icon is a full square (iOS rounds it and shows transparency as black). Modern Chrome and Safari install a web app without a service worker, so there is none: a service worker would be the one thing that could serve an old logged-in page offline. Layout: every page is one column on phones and gets a sidebar from the `md` breakpoint; inputs use 16 px text (phones zoom into smaller inputs); buttons are at least 44 × 44 px; the composer and dialogs respect the iPhone safe areas (`env(safe-area-inset-*)`).
**Production note (J1):** Caddy must send `no-store` for `index.html` and long caching only for the hashed `/assets/*` files.
**Files:** `apps/web/public/manifest.webmanifest`, `public/icons/*`, `public/favicon.svg`, `index.html`, `vite.config.ts` (`NO_STORE_HEADERS`, `preview` on port 4173 with the same `/api` proxy), `scripts/make-icons.mjs`.
**Tests:** `pwa.test.ts` (7): manifest fields, icon files are PNGs of the declared sizes, HTML links, viewport, no service worker anywhere in `src`, no-store on both servers. Playwright (6.9) checks the 44 px rule and both screen sizes.
**Interview Q:** *Why no service worker in a "PWA"?* Installability no longer needs one, and this app is useless offline (answers need the server). Without it there is no cache that could show one student's page to the next user of a shared phone.
**Interview Q:** *What does "maskable" mean?* The OS may cut the icon into a circle or squircle; a maskable icon fills the square with background and keeps the logo inside the safe zone so nothing important is cut off.

## P6.9 K2: end-to-end browser tests (Playwright) with a docker compose "e2e" profile
**Feature:** `docker compose --profile e2e` starts `api-e2e` (fresh seeded database), `worker-e2e`, `web-e2e` (the production build served by `vite preview`) and `playwright` (official image with Chromium and WebKit). 8 tests × 4 projects (Chromium and WebKit, each at 375×812 phone and 1280×800 desktop) = 32 runs: sign-up → verify through the Mailpit email → log in → ask → open a citation; staff upload → processing → draft → publish; "Try the demo"; guests can't open staff pages; manifest/icons served; `no-store` on pages and API; no side-scrolling; every control at least 44 px.
**Why:** unit tests mock the API; only a real browser against the real API, worker and email catches broken wiring (cookies, CSRF, proxy, Celery, SSE) and layout problems on small screens and in Safari's engine.
**How it works:** isolation from the dev data: database `askdesk_e2e` (dropped and recreated on every start), Redis database 1 (emptied on start: lockouts and rate limits of the last run), upload volume `e2e-uploads`. `scripts/e2e_setup.py` refuses ENV=production, any database not named `*_e2e`, Redis 0 or 15, real AI providers or the real upload folder. It seeds workspace `e2e` (staff and admin with a throwaway password), the demo workspace and the fictional demo documents in both, with the fake embedder. The fake LLM always answers "This is a fake answer [S1]."; `SEARCH_MIN_SIMILARITY=0.05` because bag-of-words vectors score low. Per-IP limits are raised because four browser projects share one IP. Cookies are not `Secure` inside the compose network (plain http). Uploads use a tiny PDF built in the test with a random letters-only word, so the SHA-256 duplicate check never trips and no "phone number" appears. One browser at a time (`workers: 1`) for 8 GB RAM. CI runs this job only on pushes to main (free minutes), after the API and web jobs pass.
**Found on the way:** the e2e web container failed to build because the `askdesk-web-dev` image still had the old `node_modules` (new packages had only been installed into the running dev container): rebuild the image after changing package.json. Repeated local runs hit the 15-minute lockout (A6) for the same wrong-password email: Redis state survived the database reset; now the setup empties its Redis database and the test uses a new email each run. Git Bash turned `/out` into `C:/Program Files/Git/out` in a `docker compose run` argument: use `MSYS_NO_PATHCONV=1`.
**Result:** 32 passed (1.2 min) after a clean restart of the stack; the citation opened in the test is "Examination Rules 2026 (Revised) … 45 minutes", never the replaced v1.
**Files:** `docker-compose.yml` (profile e2e), `apps/api/scripts/e2e_setup.py`, `apps/web/playwright.config.ts`, `apps/web/e2e/*.spec.ts`, `e2e/helpers.ts` (`verifyLinkFor`, `expectTouchTargets`, `expectNoSideScroll`), `e2e/pdf.ts`, `apps/web/e2e.Dockerfile`, `.github/workflows/ci.yml` (job `e2e`).
**Tests:** `test_e2e_setup.py` (14: refuses production, other databases, real providers, the real upload folder, Redis 0/15; empties folders).
**Interview Q:** *How do you test email verification end to end without a real inbox?* Mailpit catches every SMTP message and has a JSON API; the test searches by recipient, takes the link from the text body and opens it in the browser.
**Interview Q:** *Why test WebKit if students use Chrome on Android?* iPhones only have WebKit (every iOS browser uses it), and it differs in cookies, date inputs and layout; bugs there are invisible in Chromium.

## P6 Fix: CI web job failed on an unhandled error in the test setup
**Problem:** CI's Vitest step failed with "Errors: 1 error" although all 76 tests passed: `TypeError: FormData constructor: Argument 1 could not be converted`. **Cause:** the test setup (6.5) replaced the global `FormData` with Node's so uploads can be sent; React calls `new FormData(formElement)` when a form is submitted, and Node's FormData can't read a form. Locally I had only looked at the pass count, not the exit code (it was 1 too). **Fix:** the test `FormData` extends Node's and, when given a form, copies its text fields from jsdom's own FormData. Test-only change; the app is unchanged. **Check:** `npx vitest run` exit code 0, 76 passed, no errors.
**Interview Q:** *How can a test run fail when every test passed?* Vitest also fails on errors thrown outside a test's own promise (here, inside a React event listener), because such errors can hide real bugs. Always check the exit code, not only the summary line.

## P7.1 F1: escalations ("Ask a coordinator"), staff queue, answer by email
**Feature:** a student escalates an answer (`POST /escalations` with `message_id`) or types a question directly; staff see the queue (`GET /escalations`, oldest first, `?status=open|in_progress|answered`), take one (`/take` → in_progress) and answer it (`/answer` → answered). The student gets an email and reads the reply in `GET /me/escalations`. Response time = `answered_at - created_at` (`response_seconds`).
**Why:** a "not found" answer must not be a dead end, and staff need the context (what was asked, which documents search tried) to answer quickly.
**How it works:** every answer now saves `messages.sources_tried` (title, date, page, chunk id; no chunk text): the sources given to the LLM, or the top 5 hits when search was too weak. They come from the asker's own search, so they pass the one permission filter. Escalating an answer copies its question (the rewritten standalone question for follow-ups) and these sources. The answer must be in one of the caller's own conversations (else 404, like a missing id). A partial unique index allows one escalation per answer (409 on a double tap). 10 escalations per user per day (Redis daily counter, 429). Answer: the row is locked (`FOR UPDATE`) so two staff can't both answer; the answer is committed first, then the email is queued through the existing Celery mail task; if queueing fails the answer stays saved and `email_sent_at` stays empty. Students get a smaller response model (no staff emails, no sources); staff get asker, taker, answerer, sources and response time. Migration 0003: statuses open/in_progress/answered (the unused "closed" maps to answered), `note`, `sources_tried`, `taken_by`, `taken_at`.
**Files:** `app/api/escalations.py` (`create_escalation`, `_from_message`, `escalation_queue`, `take_escalation`, `answer_escalation`), `app/services/answer.py` (`tried_sources`), `app/services/mail.py` (`escalation_answered_message`), `app/models/chat.py`, `migrations/versions/0003_escalations.py`.
**Tests:** `test_escalations.py` (29): escalate a real not-found answer (question + sources attached), sources saved with every answer, follow-up uses the rewritten question, direct question, 4 bad inputs (422), someone else's / other workspace / a question message (404), double escalation (409), daily limit (429), queue order and status filter, workspace isolation, take, answer + email + response time, answer twice (409, one email), empty answer, email failure keeps the answer, other-workspace staff (404), students see only their own (IDOR 404), student vs staff detail views, members can't take/answer. Role matrix: 6 new rows. Canaries: saved `sources_tried` and the escalation copy hold no draft, staff-only or replaced text.
**Interview Q:** *Why commit the answer before sending the email?* The email goes through Redis/Celery, which can be down. The student must never lose a reply because the mail queue failed; the app shows it anyway and `email_sent_at` tells staff whether the email went.
**Interview Q:** *Why 404 and not 403 for another student's escalation?* A 403 would confirm that the id exists. 404 reveals nothing (SPEC A1/I1).

## P7.2 F2: verified answers: propose, approve by a different staff member, reject, edit, audit
**Feature:** staff propose a verified answer (question + answer + 1-10 published source documents) or record a knowledge gap (`knowledge_gap: true`, no answer or sources). Another staff member approves it; the proposer gets 403 `self_approval`. Reject (with an optional reason; the proposer may withdraw this way), archive (stop serving, or close a gap), and edit (`POST /verified-answers/{id}/revisions`) which adds a new revision that needs approval again. List with `?status=` and `?kind=answer|gap`; detail shows every revision of the group.
**Why:** a verified answer is served without the LLM, so a second person must check it (four-eyes rule). Edits go through the same check, or one person could change an approved answer alone.
**How it works:** migration 0004 adds `group_id` (= the id of revision 1, set in the model constructor), `revision`, and `rejected_by/at/reason`. Two partial unique indexes keep at most one approved and one pending (non-gap) proposal per group; a race that breaks them is answered with 409. Editing locks the group's rows (id order), archives an older pending proposal ("replaced by a newer edit"), and inserts revision N+1. The approved revision is still served while the edit waits; approving the edit archives the older approved / needs_review revisions and an open gap of the group. The question is embedded at propose/edit time (outside the locks; Ollama down → 503 and nothing saved), so approval is instant. The self-approval check is in code (403) and in the database (CHECK `approved_by <> proposed_by`). Each propose, approve, reject, edit, archive and knowledge gap writes an audit row; audit rows now use the real clock instead of `now()` (the transaction start), so two actions in one transaction keep their order.
**Files:** `app/api/verified_answers.py` (`propose`, `edit`, `approve`, `reject`, `archive`, `_published_docs`, `_lock_group`, `_sources_for_approval`), `app/models/verified.py`, `migrations/versions/0004_verified_revisions.py`, `app/services/audit.py`.
**Tests:** `test_verified_answers.py` (34): propose with sources + audit + embedding, can_approve for another member, 9 bad proposals (422 codes), other-workspace source and escalation, linked escalation, embedding down (503), self-approval 403 (also for an admin), approval by another member, approve twice (409), reject with reason, withdraw, approval needs published sources, approver picks other sources, edit → revision 2 (old one still approved; the editor can't approve their edit), second edit replaces the pending one, archived can't be edited, bad edits, knowledge gap (never approved or rejected), answering a gap closes it on approval, archive, list filters, workspace isolation (404), members 403. Role matrix: 7 new rows.
**Interview Q:** *Why a new row per revision instead of updating the answer?* The approved text keeps being served, unchanged, until the edit is approved, and the history (who proposed and who approved each version) is never overwritten. The "different approver" rule then applies to every version naturally.
**Interview Q:** *Why enforce "no self-approval" twice?* The API check gives a clear 403 message; the database CHECK means no future code path (a script, a bug) can ever store a self-approved answer.

## P7.3 F3: verified answers before normal search, "Not my question", near-miss rule, flag
**Feature:** when a question is near-identical to an approved verified answer's question, `/ask` serves that answer at once (`answer_type: "verified"`, `done.verified = {id, question, sources}`; the web shows "Verified answer to: '…'"). No search and no LLM call, so it also saves the daily cap. "Not my question" asks again with `skip_verified: true` → normal search. A per-workspace flag `verified_matching` (default on; `GET/PUT /admin/feature-flags`, audited) turns it off.
**Why:** staff-checked answers are the most trusted ones, and a repeat question should not cost an LLM call. But serving the wrong verified answer ("DBMS lab exam" answered with the "DBMS exam" date) is worse than no verified answer, so matching must be strict.
**How it works:** cosine similarity of bge-m3 embeddings ≥ 0.965 AND the same numbers in both questions (`numbers_in`: digits, number words, ordinals; "03" = "3"). Tuned with the real model on 20 pairs from the pilot documents (`scripts/tune_verified_match.py --write` stores the measured similarities in `tests/data/verified_match_pairs.json`): near-misses ≤ 0.946, near-identical ≥ 0.983, 0 wrong decisions (DECISIONS D11). The 5 nearest approved answers are checked, so a near-miss that happens to be closest can't hide the right one. Served only if the answer is approved, not a gap, has at least one source, and every source passes the viewer's permission filter. The daily-cap (E5) and outage (E6) paths use the same matcher; "Not my question" also skips them.
**Files:** `app/services/verified.py` (`find_verified_answer`, `numbers_in`, `key_terms_agree`), `app/services/flags.py`, `app/services/answer.py` (`_verified`), `app/api/ask.py` (`skip_verified`), `app/api/admin.py` (`list_flags`, `set_flag`), `scripts/tune_verified_match.py`.
**Tests:** `test_verified_matching.py` (46): served with no LLM call, "Not my question", DBMS lab exam not matched, flag off in one workspace only, flag list/set/audit/unknown key, every near-miss pair through the matcher, the number guard alone stops the 5 number near-misses, a near-miss nearest answer doesn't hide the right one, number reading, the tuning set has the DBMS pair + 11 more, and threshold + guard decide all 20 recorded real-model pairs right. E5/E6 tests now switch matching off so they still test their own path. Changed on purpose: a Prompt 5 test said a knowledge gap without sources is served; under F2 a gap is never served (test replaced, plus "no source left → not served").
**Interview Q:** *Why not only a similarity threshold?* Embeddings see "holidays in 2026" and "holidays in 2027" as almost the same sentence. A cheap exact check on the numbers catches the most dangerous near-misses (dates, years, semesters) no matter how long the question is.
**Interview Q:** *How did you choose 0.965?* By measuring, not guessing: real bge-m3 similarities for near-miss and near-identical pairs from the real documents, then a value in the gap between the two groups. The pairs and numbers are committed, and a test fails if a future threshold change would decide any of them wrong.

## P7.4 F4: needs_review after a source changes, re-approval, knowledge-gap list
**Feature:** publishing a new version of a source, unpublishing it or deleting it turns its approved and pending verified answers into `needs_review` (with a reason such as `Source "Exam rules" (version 1) was replaced by version 2.`). They are not served until a staff member who did not propose them re-approves (`POST /verified-answers/{id}/approve`). `GET /verified-answers?status=needs_review` lists them; `?kind=gap&status=proposed` is the open knowledge-gap list.
**Why:** a verified answer copied from last year's rules is dangerous: it skips search, so it would hide the new version. The answer must stop the moment its source changes, and a person must check it against the new text.
**How it works:** the marking already ran in the same locked transaction as publish/unpublish/delete (Prompt 4, `publishing.mark_linked_answers`); the matcher serves only `approved` answers. Re-approval (D12): each source that is no longer published moves to the published version of its document (the UI shows `published_version_id`, "now version 2"); if a source has no published version (unpublished) or no source is left (deleted: the link rows cascade), approval is 409 until the approver picks published sources. The four-eyes rule applies again. Uploading a new version alone changes nothing; only publishing it replaces the old one (B5).
**Files:** `app/services/publishing.py` (`mark_linked_answers`, unchanged), `app/api/verified_answers.py` (`_sources_for_approval`, `approve`), `app/services/verified.py` (only approved answers).
**Tests:** `test_needs_review.py` (7): replace → needs_review with reason → listed → member gets normal search → proposer 403 → another staff member re-approves → source moved to v2 → served again; unpublish → 409 until new sources are picked; delete → no sources → 409; a pending proposal also needs review; other answers untouched; uploading a new version alone changes nothing; open knowledge-gap list.
**Interview Q:** *Why mark needs_review inside the publish transaction instead of a background job?* Between the publish and a background job, the old answer would still be served next to the new document. In one transaction there is no such moment.
**Interview Q:** *Why not update the answer's sources automatically and keep serving it?* The new version may change exactly the fact in the answer (3 days → 5 days). Moving the link is only safe after a person has read the new text.

## P7.5 K1 for F1-F4: coordinator, escalations, approvals, verified answers, knowledge gaps
**Feature:** chat: "Ask a coordinator" under a not-found answer (the question is shown read-only; an optional note) and in the page header (type a question); a verified answer shows "Verified answer to: '…'", the documents it was checked against, and "Not my question" (asks the same question again with `skip_verified`, without a second question bubble). Pages: `/my-escalations` (members, staff, admins; not guests), `/escalations` (staff queue with Open / In progress / Answered / All chips, oldest first) and `/escalations/:id` (documents tried, take, answer form, response time, "email sent"; afterwards "Propose as a verified answer" or "Mark as a knowledge gap"), `/approvals` (waiting + needs review, "Proposed by …", Approve hidden on your own proposals with the reason, Reject with a reason, Propose an answer), `/verified-answers` (status chips incl. Needs review, Edit = new revision, Archive; admins see the "Verified answers before search: On/Off" switch), `/knowledge-gaps` (write an answer, close, record a gap). Menu: Escalations and Approvals enabled, "My escalations" for real accounts, Insights still "Soon".
**Why:** staff do this work on phones between classes; students need to see the reply even if the email is lost.
**How it works:** TanStack Query hooks in `src/trust/api.ts` (every mutation refreshes its list). `AnswerFormDialog` is shared by propose / edit / answer-a-gap / record-a-gap; the source picker lists published documents (with a title filter) as 44 px checkbox rows; the submit button stays disabled until question, answer and at least one source are there (the server checks again). The Approve button is hidden when `can_approve` is false, but the 403 message from the server is shown if it happens anyway. Approvals, Verified answers and Knowledge gaps share one tab bar (`ReviewTabs`) so the main menu stays short on phones. Timestamps use the viewer's time zone (`formatWhen`).
**Found on the way:** the OpenAPI schema had two `VerifiedOut` models (email verification in auth.py and mine); FastAPI renamed both to long module names. Renamed mine to `VerifiedAnswerOut`.
**Files:** `src/pages/Chat.tsx`, `src/chat/EscalateDialog.tsx`, `src/pages/MyEscalations.tsx`, `EscalationQueue.tsx`, `EscalationDetail.tsx`, `Approvals.tsx`, `VerifiedAnswers.tsx`, `KnowledgeGaps.tsx`, `src/trust/api.ts`, `src/trust/components.tsx`, `src/App.tsx`, `src/components/AppShell.tsx`, `src/auth/session.ts` (`hasAccount`).
**Tests:** `trust.test.tsx` (13): escalate a not-found answer with a note, header escalation + server error, verified answer + Not my question, My escalations, guests redirected, queue filter, take → answer → propose with a source, members can't open the queue, approvals (who proposed, own has no Approve, needs review "moves to the published version", approve, reject with reason), self-approval 403 message, verified answers (edit as revision, needs-review filter, admin switch), staff see no switch, knowledge gaps (answer, close). Menu tests updated (Escalations/Approvals enabled, Insights soon, guests only Ask). 90 web tests, exit code 0.
**Interview Q:** *If the Approve button is hidden for your own proposal, why does the page still handle a 403?* The page can be stale (another tab, a role change), and hiding a button is not security. The server is the rule; the UI only avoids a pointless tap.
**Interview Q:** *Why re-send the question for "Not my question" instead of showing search results you already had?* The server never ran search for a verified answer (that is the point: no LLM cost). Asking again with `skip_verified` uses the same path and limits as any question.

## P7.6 E2E: the trust loop in Chromium and WebKit, phone and desktop
**Feature:** `e2e/trust.spec.ts`, 2 tests × 4 projects: (1) a student asks a coordinator → staff open the queue, take it and answer → the student sees the reply in "My escalations" and the email arrives in Mailpit; (2) staff A uploads and publishes a document, proposes a verified answer from it → A sees no Approve button ("a different staff member must approve it") → staff B approves → a student asking the same question gets "Verified answer to: '…'" → staff A publishes a new version → Approvals shows it under "Needs review" ("replaced by version 2") → the student now gets a normal answer, not the old verified text. Touch targets (44 px) and no side-scrolling are checked on the new screens.
**How it works:** the e2e seed adds a second staff member (`staff2@e2e.test`) and a student; the test switches users by clearing cookies and logging in again (one browser, low RAM). `ESCALATIONS_PER_DAY` is raised for e2e. Each run uses a random letters-only word, so questions and uploads never collide across the 4 projects or earlier runs.
**Found on the way:** the new "Ask a coordinator" button made `getByRole('button', { name: 'Ask' })` ambiguous (Playwright matches names by substring): the student spec now uses `exact: true`. Escalating a *not-found* answer is not in the e2e: with the fake bag-of-words embedder, whether a made-up question is "too weak" depends on hash collisions, so it would be flaky; the API and web unit tests cover that path.
**Result:** 40 passed (2.0 min): the 32 earlier runs + 8 new.
**Files:** `apps/web/e2e/trust.spec.ts`, `e2e/helpers.ts` (`openMenu`, `switchUser`, `emailText`), `apps/api/scripts/e2e_setup.py`, `docker-compose.yml`.
**Interview Q:** *Why test the four-eyes rule in a browser when the API already has a 403 test?* The browser test proves the whole loop works for real people: two accounts, the queue, the serving path and the replace rule, through cookies, CSRF, Celery and the real UI.
**Interview Q:** *How do you keep end-to-end tests from depending on each other?* Fresh database per stack start, unique random words per test, and every test creates its own data instead of using another test's.

## P8A.0 Eval sets and runner (measure first)
**Feature:** two question sets in 12 categories (clean, typo, hinglish, vague, abbreviation, relative_date, list, table, replaced_version, near_miss, unanswerable, injection): `evals/dev_questions.jsonl` (68, on the public demo documents, committed) and `private/eval/pilot_questions.jsonl` (96, on the real pilot documents, never committed). `python -m app.evals.run` scores retrieval (hit@5, MRR@10, answerable questions blocked by the weak-search gate, off-topic questions blocked) or answers (correct, right page, language), and `python -m app.evals.compare` shows before → after per category and the rows that changed.
**Why:** "smart search" changes can make some questions better and others worse. Without numbers per category, a change that helps typos but hurts clean questions looks like progress. Every Prompt 8A feature is kept only if these numbers go up.
**How it works:** the runner calls the same `retrieve()` and `answer_events()` the API uses, inside one database transaction that is rolled back (nothing is saved). Retrieval mode needs no LLM (seconds). Answer mode uses Groq and sleeps between questions to stay under 8,000 tokens/minute; the free tier allows only 100 requests per day per model, so answers are scored on a fixed sample (the first 3 rows of each category) before and after. Answers are graded by rules (`answer_has` strings, cited document + page, "not found" for not-found rows), not by a judge model: repeatable and free. The pilot set is scored in the staff view with drafts, because 12 of 22 pilot documents are still drafts.
**Files:** `app/evals/dataset.py` (`load_rows`, `sample`), `app/evals/grading.py` (`score_retrieval`, `grade_answer`, `summarize_*`), `app/evals/run.py`, `app/evals/compare.py`, `app/services/retrieve.py` (`retrieve`, shared by answers and evals), `evals/README.md`; docker-compose mounts `evals/` and `private/eval/` into the api container.
**Tests:** `test_evals.py` (20): loader defaults, 6 bad rows refused with the line number, duplicate ids, bad JSON, empty file, sampling, the committed dev set is complete (12 categories, the owner's 3 failures, an off-topic row), alternatives in `answer_has`, rank by page vs document, hit@5/MRR/blocked numbers, catalog hits for list rows, grading of answerable / not-found / injection / vague / Hinglish / Telugu rows, compare output.
**Interview Q:** *Why grade answers with string rules instead of an LLM judge?* A judge costs requests (Groq allows 100 a day), can be biased toward its own style and changes between runs. Expected facts ("45 minutes", "2 December") plus the cited page are cheap, exact and repeatable; a judge is only worth it for open-ended answers.
**Interview Q:** *What is MRR and why report it next to hit@5?* Mean Reciprocal Rank averages 1/rank of the first right chunk. hit@5 says whether the right chunk made the top 5; MRR also says whether it is first or fifth, which matters because the context has limited room.

## P8A.1 D5: keyword OR fallback
**Feature:** when no chunk contains every word of the question, keyword search retries with an OR of the words. A chunk must contain at least half of them (rounded up), and chunks that match more words come first. Common Hinglish filler words ("kab", "hai", "kitna") are dropped first.
**Why:** `websearch_to_tsquery` needs every word, so natural questions ("which is our university name") almost never had keyword hits, and with a modest vector score they were stopped by the weak-search gate as "not found" without asking the LLM.
**How it works:** `question_lexemes` asks Postgres for the stemmed words (`to_tsvector('english')`), `any_word_query` quotes each one and joins them with `|`, and a "minimum should match" count (`CASE WHEN tsv @@ word`) filters and orders the chunks. Measured three ways: at full RRF weight the partial matches pushed good chunks down (pilot hit@5 90.1 → 84.0); with "half the words" 88.9; with weight 0 the ranking stays exactly as before. So the OR list only opens the gate: `SearchResult.keyword_mode == "any"` counts as found only if the best vector match is at least 0.40 (`SEARCH_MIN_SIMILARITY_ANY`), so "best phone under 20000" (one word matches the code of conduct) is still stopped without an LLM call. Result: pilot blocked questions 9 → 3, demo 10 → 7, off-topic still 2/2 blocked.
**Files:** `app/services/search.py` (`question_lexemes`, `any_word_query`, `_keyword_search`, `SearchResult.is_weak`, `rrf_merge(keyword_weight)`), `app/services/query_text.py` (`HINGLISH_STOP_WORDS`, `content_words`), `app/core/config.py` (`SEARCH_OR_*`).
**Tests:** `test_search_fallback.py` (15): quoting (quotes and backslashes can't add operators), Hinglish filler removed but English "main" kept, OR finds a chunk with 2 of 3 words, an all-words match skips the fallback, 1 of 4 words is not enough, switch off, only stop words → nothing, odd input (SQL-like, operators, curly quotes), the OR query goes through the permission filter (draft and staff-only chunks never reach a member), weight 0 keeps the vector order, 5 gate cases. Existing: "needs every word" test now runs with the fallback off.
**Interview Q:** *Why not just use OR from the start?* OR matches almost everything through one common word, and RRF gives the keyword list the same weight as the vector list, so noise ranks high. AND is precise but brittle. AND first, then a "half the words" OR, is the usual compromise (like Elasticsearch's minimum_should_match).
**Interview Q:** *Why can the OR result open the gate but not change the ranking?* The measurements said so: any weight above 0 lowered MRR on the pilot set. Its value is the yes/no signal "the documents talk about this", not the order.

## P8A.2 D7: typo matching with pg_trgm
**Feature:** misspelled question words are corrected against the workspace's own vocabulary before search: "when is the convacation ceremoney" → "when is the convocation ceremony", "holyday" → "holiday". The corrected question is searched as an extra query next to the original, and the two rankings are merged with RRF.
**Why:** keyword search needs real words, and a misspelled rare word ("convacation") also moves the embedding away from the right chunk. Two pilot typo questions were stopped as "not found" without an LLM call.
**How it works:** `search_terms` (migration 0005, pg_trgm GIN index) holds every 3-40 letter word of the chunks a *member* may see, read through `visible_chunks()`: draft and staff-only words are never in it, so a correction can't reveal them. `refresh_vocabulary` rebuilds it in the same transaction as publish/replace, unpublish, delete and a visibility change (`python -m app.rebuild_vocabulary` for existing data). `correct_typos` skips short words (<5 letters), Hinglish filler, English stop words and words whose stem is already known ("documents" when "document" is there); for the rest it picks the vocabulary word with the same first letter, at most 1 edit away (2 for 7+ letters) and trigram similarity >= 0.45. `merge_results` fuses the searches; the question is weak only if every search is weak.
**Files:** `app/services/vocabulary.py` (`refresh_vocabulary`, `correct_typos`), `app/services/search.py` (`merge_results`), `app/services/retrieve.py`, `app/models/search.py`, `migrations/versions/0005_search_terms.py`, `app/rebuild_vocabulary.py`, hooks in `services/publishing.py` and `api/documents.py`.
**Tests:** `test_vocabulary.py` (17): only member-visible words (draft and staff-only words never enter, never suggested), common typos, first capital kept, 7 real-word cases left alone (stop word, same stem, short, "cricket", Hinglish, first letter, draft word), glossary-style known words, other workspace, refresh after unpublish, publish → refresh → a new word is corrected, unpublish/delete/visibility through the API, retrieve searches the corrected copy (and not when switched off), merge of two searches, the rebuild command refuses an unknown workspace. Migration tests include the new table.
**Interview Q:** *Why build the vocabulary only from member-visible documents?* The corrected question is shown back (and searched). If a draft's words were in it, a student typing something close to a secret project name would get the real name: a leak through spelling correction. Building it through the one permission filter closes that door.
**Interview Q:** *Why search both the original and the corrected question?* A correction can be wrong (a name, a word the documents don't contain). Searching both and merging with RRF means a bad correction can only add candidates, not remove the original ones.

## P8A.3 D8: glossary of abbreviations
**Feature:** staff keep a glossary per workspace on a phone-first screen (Glossary in the menu): "OD = on-duty", "mid-sem = mid-term examination", "chutti = holiday", "SRMAP = SRM University AP". A question that uses a term is also searched with its meaning. `python -m app.seed_glossary --workspace cse` loads 29 starter terms (and `--add "TERM=meaning"`); existing terms are never overwritten.
**Why:** students write "OD", "supply", "reval", "chutti"; documents write "On-Duty", "supplementary", "revaluation", "holiday". Neither keywords nor embeddings reliably connect a short form the model never saw in this college's sense.
**How it works:** `glossary_terms` (migration 0006, unique per workspace by lower-case `term_key`). `expand()` puts "(meaning)" after the first whole-word use of each term (longer terms first, so "end-sem" wins over "sem"; "od" inside "odd" never matches). Measured: expanding every term made things worse (pilot MRR 0.769 → 0.761: "AY (academic year)" adds noise when the documents themselves say "AY"), so `unused_terms()` keeps only terms that no visible chunk contains (a GIN `@@` check through `visible_chunks()`). The expanded question is one more search, merged by RRF. Glossary words are never "typo-corrected". API: `GET/POST /glossary`, `PATCH/DELETE /glossary/{id}` for staff and admins, each change audited (`glossary_add/edit/delete`), 300 terms max, duplicates 409, another workspace's term 404.
**Files:** `app/services/glossary.py` (`expand`, `unused_terms`, `load_terms`), `app/api/glossary.py`, `app/models/search.py` (`GlossaryTerm`), `migrations/versions/0006_glossary_terms.py`, `app/seed_glossary.py`, `app/data/glossary_defaults.json`, `app/services/retrieve.py`; web `src/pages/Glossary.tsx`, menu item, route.
**Tests:** `test_glossary.py` (24): expansion (meaning after the term, longer terms first, whole words, meaning already present, dotted and two-word terms), only unused terms, `unused_terms` through the permission filter (a draft's word is invisible to members), retrieve searches the expanded copy (and not when off), glossary words not typo-corrected, other workspace, API add/list/edit/delete + audit trail, 7 bad inputs, rename onto another term, size limit, another workspace 404, starter list, `--add` parsing, seeding never overwrites. Role matrix: 4 rows. Web: `Glossary.test.tsx` (4) + menu test; Playwright `glossary.spec.ts` (phone + desktop, Chromium + WebKit).
**Interview Q:** *Why not let the LLM rewrite handle abbreviations?* The LLM doesn't know that this college's "OD" means on-duty or that "CLA" is an internal test; staff do. A glossary is deterministic, free, works when the LLM is down, and staff can fix it in seconds.
**Interview Q:** *Why skip terms that the documents already contain?* Then keyword search already matches the term itself; adding the long form only adds words that pull other chunks up. The eval showed it: MRR dropped until this rule was added.

## P8A.4 D10: relative dates ("is tomorrow a holiday?")
**Feature:** "today", "tomorrow", "day after tomorrow", "yesterday", "aaj", "this/next/last week", "next Monday", "this/next month" and "next holiday" are resolved with today's date in Asia/Kolkata before search, and the model is told what they mean.
**Why:** documents never contain the word "tomorrow". Asked on 2 November 2026, "is tomorrow a holiday?" must find Circular 07 ("closed on 03.11.2026"); search for the words alone found it at rank 3-9 or not at all (pilot relative_date hit@5 was 62.5%).
**How it works:** `resolve_dates(question, today)` returns the question with the date written after the phrase ("tomorrow (Tuesday 3 November 2026)"), the exact days (at most 7) and notes for the prompt. `retrieve()` searches the annotated question as one more query, and `date_search()` finds chunks that mention the exact days in any common format (`day_pattern`: 03.11.2026, 3-11-26, 3rd November, Nov. 3, 3rd of November; a Postgres `~*` regex on `visible_chunks()`, newest documents first). A date match alone counts like a partial keyword match for the weak gate. Prompt `answer-v3` (now the default) adds a notes block: resolved dates and glossary meanings. The first v3 run lost an answer: the model wrote "today is 7 December 2026" and the grounding check dropped it (the number was in no source), so numbers AskDesk computed itself (today's date, resolved dates) are now trusted; every other number still needs a cited source. "kal" means both tomorrow and yesterday in Hindi, so it is left alone.
**Files:** `app/services/dates.py` (`resolve_dates`, `day_pattern`, `days_pattern`), `app/services/search.py` (`date_search`), `app/services/retrieve.py`, `app/services/answer.py` (`question_notes`, trusted numbers), `app/services/grounding.py` (`trusted_numbers`), `app/prompts/answer_v3.txt`, `app/services/prompts.py` (`notes`).
**Tests:** `test_dates.py` (35): 9 phrase cases (incl. "next Monday" asked on a Sunday, Hinglish "aaj", "tmrw"), weeks Monday-Sunday, months across the year end, open ranges, no dates, longest phrase wins, 8 document date formats match and 5 other days don't, date search through the permission filter (a draft's date only in the staff preview), retrieve uses the day, notes reach the v3 prompt (and older prompts ignore them). `test_grounding.py`: computed dates are trusted, other numbers still dropped.
**Interview Q:** *Why resolve dates in code instead of letting the LLM work it out?* Search happens before the LLM: if retrieval never finds the 3 November circular, the best model can't answer. Code also never gets the weekday arithmetic wrong.
**Interview Q:** *Doesn't trusting extra numbers weaken the grounding check?* Only numbers AskDesk produced itself (today and the resolved days) are trusted, not numbers the model made up or glossary text. A wrong exam date still has to appear in a cited source to survive.
