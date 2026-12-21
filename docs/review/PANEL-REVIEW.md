# AskDesk: Principal Engineering Review Panel (2026-12-22)

Branch `main`, starting at commit `bc4290c` (after Prompt 9G). Run while the owner was away, start
to end, with no stops for confirmation. Eight reviewers: Principal Architect, Senior Frontend +
UI/UX, Senior Backend, DBA, AppSec (OWASP Top 10 2021), QA/SDET lead, DevOps/SRE, and Technical
Recruiter + Hiring Manager. Every finding below was checked by reading the code at the given line
or by running something; "CONFIRMED" means proved, "SUSPECTED" means the code path is real but the
impact was not measured. No Groq or Gemini call was made. Nothing from `private/` was read or
committed.

Fix IDs used in commits: P-FE1..4 (web), P-BE1..2 (API), P-OPS1..2 (deploy files), P-QA1 (tests).

---

## Phase 1: understand

### Architecture map

```
Browser: React 19 + Vite + TS (apps/web)
  pages/Chat.tsx + chat/sse.ts (fetch stream) | TanStack Query | api/http.ts = the one fetch
  (CSRF header, single-flight refresh with Web Locks, re-auth retry) | openapi-fetch typed by
  schema.d.ts (generated; CI fails on drift)
        |  /api/*  (Vite proxy in dev, Caddy in production)
        v
FastAPI (app/main.py): middlewares TrustedProxy -> RequestContext -> RejectNul -> CSRF ->
  SecurityHeaders -> NoStore
  app/api/*        14 routers; deps.py = JWT + live user_sessions row + roles + re-auth
  app/services/*   business logic. RAG: answer.py (orchestrator) -> retrieve.py -> search.py
                   -> permissions.py (THE one filter) -> context.py -> prompts.py
                   -> citations.py -> grounding.py -> freshness.py
  app/providers/*  Protocols, LLMChain with DataScope (Gemini only for the demo), OpenAI-compatible
                   client, Ollama, fakes (refused in production), SMTP
  app/ingest/*     pdfplumber / python-docx parsing, OCR, chunking, PII scan
  app/models/*     SQLAlchemy 2; migrations 0001-0017 (Alembic)
Celery worker + Beat (ingest, email, retention; NullPool engine per task)
Postgres 16 + pgvector (HNSW m16/ef64, cosine) + generated tsvector (GIN) + pg_trgm
Redis 7 (rate limits, quotas, broker; AOF) | Ollama bge-m3 | Groq | SMTP
```

Layering is clean: services, providers, models, ingest and tasks never import `app.api`; models
never import services (grep).

**POST /ask, step by step** (`app/api/ask.py:152` -> `app/services/answer.py:505`):
1. clean and mask the question; per-user/IP limits (Redis); workspace quota.
2. load your own conversation (404 for anyone else's), save the user message, **commit**.
3. read the verified-matching flag (this starts the next transaction) and open the SSE stream.
4. gates: someone's personal records (fixed reply, no LLM), follow-up rewrite (LLM, 15 s),
   embed (bge-m3), verified-answer match, daily cap.
5. retrieve: glossary, typo fix, relative dates, optional search rewrite (LLM), hybrid search
   (vector top 40 + keyword top 40 through `visible_chunks`, OR fallback), date search, RRF,
   table-row parents, branch ranking, document catalog.
6. context (6000 tokens, [S#] labels); weak search -> "not found" with no LLM call.
7. generate: versioned prompt, provider chain with fallback, NOT_FOUND gate on the stream.
8. checks in code: citations must be valid, numbers must come from the sources (grounding),
   dates, branch notes; then save the answer (**commit**) and send `done`.

### SPEC features: Done / Partial / Missing / Broken (checked in code, not only in STATUS)

| Area | Items | State | Notes (evidence) |
|---|---|---|---|
| A Accounts | A1-A13, A15 | Done | role matrix walks every route (`tests/test_role_matrix.py`); refresh rotation + reuse detection (`services/sessions.py`); 2FA with replay guard; devices; session cap |
| | A14 re-auth | Partial | every existing dangerous endpoint has it; there is no "publish many at once" endpoint (D21) |
| B Documents | B1-B7 | Done | magic bytes, zip-bomb limit, SHA-256 per workspace (unique index), locked publish/replace, PII gate. Bug found and fixed: damaged DOCX was a 500 (P-BE2) |
| C Ingestion | C1-C6 | Done | job tokens, idempotent re-runs, OCR and tables needed and built |
| D Search | D1-D13 | Done | one permission filter on every path (re-checked by two reviewers); D6 built but off by default (measured, D6 row) |
| E Answers | E1-E4, E6 | Done | citations and numbers checked by code; SSE events as specified |
| | E5 limits | Partial (by decision) | code uses `MEMBER_ASK_PER_DAY=15`, SPEC says 100 (D39 pending); the demo budget can be drained by one visitor (D75) |
| F Trust loop | F1-F4 | Done | self-approval refused by a DB CHECK; needs_review on replace |
| G Quality | G1-G3 | Done | Bug found and fixed: a member could hide questions from Insights with `preview_drafts` (P-BE1) |
| H Evals | H1-H3 | Done | frozen test set by checksum; offline canaries in CI. Reports lack git SHA/temperature (QA-4) |
| I Security | I1, I3, I4 | Done | |
| | I2 headers | Partial | CSP is report-only until a week after deploy (D29, by plan) |
| J Deploy | J1-J3 | Partial | production compose, Caddy, deploy/rollback scripts exist and were smoke-tested locally; no host yet (Azure for Students is gone, D62) |
| | J4 backups | **Missing** | no backup or restore script anywhere (`git ls-files` has none); planned for Prompt 11 |
| | J5 monitoring | **Missing** | `SENTRY_DSN` setting exists but nothing reads it; no UptimeRobot; no outage drill |
| K Web | K1, K2 | Done | phone + PC in Chromium and WebKit; axe in e2e. Gaps: every page is titled "AskDesk" (FE-5); no code splitting (FE-4) |

Nothing in the SPEC is **Broken**. `docs/SPEC-CHECK.md` is stale in two places: it says "no automatic
axe scan" (there is one: `apps/web/e2e/look.spec.ts`) and "one head (0011)" (head is 0017).

---

## Phase 2: run it (real output)

| Suite | Command | Result |
|---|---|---|
| API (before fixes) | `docker compose exec -T api python -m pytest -q` | **2482 passed, 37 skipped**, 2 warnings in 1020 s |
| ruff | `uv run --frozen ruff check app tests` + `format --check` | `All checks passed!`, `241 files already formatted` |
| Web (before fixes) | `npx tsc -b && npx vitest run --maxWorkers=1` | tsc clean; 223 passed + 2 skipped (27 files), the one failure was this review's new test running against the old code |
| Repo-root deploy tests (after fixes) | throwaway container, `--network none`, repo mounted read-only | 15 passed |
| API (after fixes) | same | **2486 passed, 38 skipped** in 769 s (+4 new tests; the new compose test is the 38th skip and passed in the repo-root container) |
| Web (after fixes) | same | tsc clean; **226 passed, 2 skipped** (28 files) |

The 37 skips need the repo root (they run in CI, where skips are refused) or the private pilot set.
Playwright was not re-run here (the full matrix takes about 1.5 h and runs out of memory on this
laptop); the touched screens have unit tests and CI runs the e2e matrix after the push.

**Browser walk** (built-in browser, http://localhost:5173, desktop and 375x812):
- Start page renders the real demo answer with "Source 1"; "Try the demo" gives a guest session
  (`POST /auth/guest` 201) and the chat; the branch picker, Try-these list and demo banner show.
- "When should I reach the exam hall?" returned the **verified answer** (no LLM call; DB row:
  `answer_type=verified`, `provider` empty) with "Checked against" and feedback buttons.
- It took **17 s** (`latency_ms=17021`): bge-m3 was cold in the dev Ollama. Production already sets
  `OLLAMA_KEEP_ALIVE: 24h` (`docker-compose.prod.yml`), so this is a dev-only effect.
- `/demo/staff-tour` shows all 7 sections. Phone layout: no sideways scroll (`scrollWidth 375`).
- Console: every anonymous first visit logged `POST /api/auth/refresh 403 csrf_failed` (twice
  when the demo button is pressed). Fixed (P-FE1).

---

## Phase 3: deep audit, one table per role

Severity: Critical (breach or data loss now), High (likely outage/loss or a broken safeguard),
Medium (real defect with a plausible trigger), Low (edge case or hardening), Info.
Status: **Fixed** (commit), **Decision** (pending owner row in DECISIONS.md), **Rec** (recommended).

### 1. Principal Architect

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| AR-1 | Medium | `app/services/answer.py:505-800`; `app/api/verified_answers.py:409-725` | Two god-files: `_answer` is one ~296-line async generator mixing gates, retrieval, streaming, grounding and saving; the verified-answer workflow and its locking live in the HTTP router (unlike `publishing.py`). | Split answer.py into gates / retrieve+context / generate / post-checks; move the VA workflow to `services/verified_workflow.py`. | Rec |
| AR-2 | Medium | `ask.py:188,204`; `answer.py:282-289` | One DB transaction and pooled connection are held across up to 3 LLM calls (see DB-1). An architectural coupling of I/O-bound LLM work to a DB session. | End the read transaction before generation. | Decision D76 |
| AR-3 | Low | `docs/SPEC-CHECK.md` | Stale (axe, migration head). | Refresh with the 9G facts. | Rec |
| AR-4 | Info | `apps/api/app/providers/chain.py` | Good: Protocol-based providers, DataScope from the workspace row (never user input) keeps Gemini on demo data only. | — | — |

Largest files: answer.py 800, verified_answers.py 725, api/auth.py 690, web Chat.tsx 662, web
auth.tsx 640, documents.py 639, evals/run.py 602, ingest/parsing.py 568, grounding.py 526,
web Security.tsx 453.

### 2. Senior Frontend + UI/UX

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| FE-1 | Medium | `src/components/AppShell.tsx:177` | When another tab logs in as someone else (shared lab PC), the chat page kept the previous user's messages in React state, showed them, and saved them under the new user's storage key. (The server refuses the old conversation id: `ask.py:115-121`.) | `<AppShell key={me.id}>` | **Fixed** P-FE2, 3d11834 |
| FE-2 | Medium | `src/pages/Chat.tsx:317-319` | `scrollIntoView` runs on every streamed token: a student reading higher up is pulled to the bottom on each chunk. | Scroll only when a message is added or the user is near the bottom. | Rec |
| FE-3 | Medium | `src/App.tsx:20-44` | No route code splitting: one ~555 KB JS chunk; every student downloads all staff/admin pages. | `React.lazy` for staff, admin and staff-tour routes. | Rec |
| FE-4 | Medium | `Chat.tsx:358`, `chat/AnswerMarkdown.tsx` | Every token re-renders the whole chat and re-parses markdown for up to 40 restored messages (no `memo` in `src`). | Memoised message bubble; batch tokens per animation frame. | Rec |
| FE-5 | Medium | `index.html:17` | Every route is titled "AskDesk" (WCAG 2.4.2); route changes are silent for screen readers. | `useTitle` in PageHeading; focus the h1 on navigation. | Rec |
| FE-6 | Medium | `src/chat/SourceViewer.tsx:103` vs `:123` | A `useQuery` ran after an early return (Rules of Hooks); latent crash "Rendered more hooks". No eslint-plugin-react-hooks in CI. | Hook moved above the return; add the lint rule. | **Fixed** P-FE3 (lint: Rec) |
| FE-7 | Low | `src/chat/EscalateDialog.tsx:40` | The "sent" dialog reused the form dialog's instance, so focus stayed on the removed Submit button (WCAG 2.4.3). | `key="sent"` | **Fixed** P-FE4 |
| FE-8 | Low | `src/api/http.ts:60` | A visitor with no session sent `POST /auth/refresh` and got 403 on every first visit (console error, wasted request). | No csrf cookie -> no refresh. | **Fixed** P-FE1 |
| FE-9 | Low | `src/documents/UploadDialog.tsx:33-47` | Cancel/Escape stay active during an upload and don't abort it; the document still appears. | Disable closing while pending or pass an AbortSignal. | Rec |
| FE-10 | Low | `src/components/ui.tsx:234` | A backdrop tap closes form dialogs and loses typed text (escalation note, reject reason). | Don't close on backdrop when a form has text. | Rec |
| FE-11 | Low | `Chat.tsx:383-397` | After an `error` event the live status still says "Answer ready.". | Status from the answer type. | Rec |
| FE-12 | Low | `AppShell.tsx:391-401` | Phone menu has no max-height/scroll, no Escape, stays open after Back (SUSPECTED on 375x667 for admins with 12 items). | `max-h` + `overflow-y-auto`, close on route change. | Rec |
| FE-13 | Low | `pages/DocumentDetail.tsx:205-219`, `pages/Approvals.tsx:45-59` | Mutation state carries over between versions; one shared approve mutation for the list. | Key by id; one mutation per row. | Rec |
| FE-14 | Info | `src/chat/Feedback.tsx:43` | The thumbs vote is not in the saved chat; after reload it looks unvoted. | Save the rating with the message. | Rec |

Solid (checked): one fetch choke point with CSRF, single-flight refresh across tabs and re-auth
retry; no `dangerouslySetInnerHTML`; markdown with `skipHtml`, no images, only http/https/mailto
links; httpOnly cookies, nothing secret in localStorage; open-redirect guard on `next`; SSE parser
handles split UTF-8; dialogs trap focus and return it; text colour pairs all pass AA (lowest
ink-500 on ink-100 = 4.99:1); 44 px targets built into the base styles; no service worker.

### 3. Senior Backend

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| BE-1 | Medium | `app/api/ask.py:185`; `services/insights.py:143` | `preview_drafts=true` from a member labelled their question "preview", which Insights leaves out; any student could hide questions from staff. | Honour it only for staff. | **Fixed** P-BE1, bee4f65 |
| BE-2 | Low | `app/services/files.py:88-90`, `:69-72` | A DOCX with a damaged entry raised `BadZipFile` (500); a NUL in the file name reached Postgres (500). | 422 `unreadable_file`; strip control characters. | **Fixed** P-BE2 |
| BE-3 | Medium | `verified_answers.py:620-645` vs `publishing.py:30-61` | Approve reads the source documents without a lock and locks in the opposite order to publish: a publish in between can link an approved answer to a just-replaced document (never served, never flagged), and the inverse lock order can deadlock (500). The embedder runs while locks are held. | Lock the documents `FOR SHARE` in id order first, embed before locking, map deadlock to 409. | Rec |
| BE-4 | Low | `api/escalations.py:337-345` | Any staff member can answer an escalation a colleague has taken (TR5 fixed only `/take`). | Same `already_taken` 409 on `/answer` (or decide it is wanted). | Rec |
| BE-5 | Low | `api/admin.py:152-192` | The admin 2FA reset skips the workspace-row lock and `_still_admin` re-check that `change_role` has (AC6). | Same lock and re-check. | Rec |
| BE-6 | Low | `services/data_deletion.py:68-70,128` | Plain `FOR UPDATE` on the workspace row blocks every insert in the workspace during a data deletion; the "deleted" email is queued before the commit. | `FOR NO KEY UPDATE`; queue after commit. | Rec |
| BE-7 | Info | `documents.py:458-465` | Changing a published document to staff-only does not mark its verified answers needs_review (they silently stop being served). | Mark them. | Rec |
| BE-8 | Info | `answer.py:672-694` | Tokens stream before the grounding check, so a dropped number is visible until `done` (documented trade-off). | Buffer per sentence if wanted. | — |

Solid: own-only rules on conversations, feedback, escalations and devices (404); ingestion
idempotency with job tokens; production config refuses fakes, placeholders and weak secrets;
Argon2 off the event loop with a 2-slot semaphore.

### 4. DBA

Measured on the dev DB (2 workspaces, 1,426 chunks, alembic head 0017), read-only.

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| DB-1 | High | `ask.py:188,204`; `answer.py:289`; `db/session.py:19` (pool 5+5) | Idle-in-transaction across LLM calls (up to ~215 s): 11 slow answers exhaust the pool for every endpoint; the open transactions hold AccessShare locks (block deploy migrations) and pin VACUUM. `/health` never touches the DB, so monitoring stays green. CONFIRMED code path, load impact SUSPECTED. | See D76. | Decision D76 |
| DB-2 | Medium | models: chat.py, user.py, audit.py, verified.py | 15 FK columns without an index; EXPLAIN of the FK actions shows seq scans; the daily refresh-token purge scans `refresh_tokens` once per deleted row. | One migration, `CREATE INDEX CONCURRENTLY` on the 5 busiest. | Decision D77 |
| DB-3 | Medium | `migrations/env.py`; `0017_message_origin.py:22-24` | No `lock_timeout`; CHECK constraints added without `NOT VALID` (full scan under ACCESS EXCLUSIVE) while the old API serves. With DB-1 a deploy could queue every query. | `SET lock_timeout='5s'` for online runs; `NOT VALID` + `VALIDATE`. | Rec |
| DB-4 | Medium | `services/search.py:110-115`; `config.py:150` | `VECTOR_EXACT_BELOW=20000` (D65) is high: exact scan measured 82 ms warm / 3.0 s cold at 1.3k chunks; plus a `count(*)` per search, up to ~5 searches per ask. | Measure and lower to 2-5k, decide once per ask. | Rec |
| DB-5 | Medium | `permissions.py:69`; `models/document.py:101` | Every search hit loads the full chunk row including the 1024-float embedding (up to ~400 vectors per ask, unused). | `defer(Chunk.embedding)` in `visible_chunks`. | Rec |
| DB-6 | Medium | `services/verified.py:153-169` | The verified-answer ANN query runs before `hnsw.iterative_scan` is set; once the planner uses HNSW, filtered rows can come back empty and an LLM call is spent. SUSPECTED (seq scan today). | Set the same SET LOCAL first, or a partial index on approved rows. | Rec |
| DB-7 | Low | `models/chat.py:47` | Model/DB drift `alembic check` can't see: `ck_messages_ck_messages_origin` (double prefix) exists only in the DB. | CheckConstraint in the model + rename with `op.f`. | Decision D77 |
| DB-8 | Low | `services/vocabulary.py`; index `ix_search_terms_term_trgm` | The trigram GIN index is never used (`similarity()` is not indexable; `idx_scan=0`) yet rebuilt on every publish. | Use the `%` operator or drop the index. | Rec |
| DB-9 | Low | `docker-compose.prod.yml` postgres | Untuned: shared_buffers 128 MB in a 1 GB limit, maintenance_work_mem 64 MB, no statement/idle timeouts. | `command: postgres -c ...`. | Rec |
| DB-10 | Low | `search.py:339` | `date_search` uses `~*` on content with no index (fine at 1.4k chunks). | trigram GIN on content if it grows. | Rec |

Solid: the generated `english` tsvector matches the query config and its GIN index is used; HNSW
really works with the permission filter (EXPLAIN ANALYZE: index scan + filter, iterative scan read
106 tuples for 40); unique constraints the code relies on exist (SHA-256 per workspace, one
published version per group, one approved answer per group); retention deletes in batches;
migrations run in one transaction, up/down/up tested, `alembic check` clean.

### 5. AppSec (OWASP Top 10 2021)

| ID | OWASP | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|---|
| SEC-1 | A04 Insecure design | Medium | `config.py:170` vs `:201`; `answer.py` `_use_llm` | One IP may ask 30 a day but the whole public demo has 10 AI calls a day: one visitor can switch the demo to "used up" for everyone in ~2 minutes (verified Try-these still work). | Per-IP share of the demo budget. | Decision D75 |
| SEC-2 | A07 Auth failures | Medium | `auth.py:435-459`; `ratelimit.py:126-135` | Wrong 2FA codes only hit time-based lockouts; no per-account cap and no email to the user. ~0.25%/day guess rate from one IP once a staff password is known. | Consecutive-failure counter on the user row; after ~20 require a password reset and email the user. | Rec |
| SEC-3 | A07 | Medium | `ratelimit.py:99-104,131-135` | Anyone can keep a known staff email locked (5 IPs x 10 tries every 15 min); campus NAT shares the per-IP lock. | Skip the email-wide lock for a device cookie that already logged in (OWASP device-cookie lockout). | Rec |
| SEC-4 | A04 | Medium | `auth.py:280-318`; `ratelimit.py:216-230` | One IP can use the day's whole email budget with random sign-ups (3/min); every verify/reset mail is then skipped silently; never-verified rows stay forever. Pilot/private servers only (sign-up is closed on the demo-only server). | Per-IP daily email cap; retention removes never-verified accounts. | Rec |
| SEC-5 | A01 | Low | `api/ask.py:185` | Members hiding questions from Insights (BE-1). | — | **Fixed** P-BE1 |
| SEC-6 | A01 | Low | `csrf.py:36`; `auth.py:630-666` | `POST /auth/guest` is CSRF-exempt with no body: a cross-site form can swap a logged-in user's cookies for a guest session (silent logout). | Refuse `Sec-Fetch-Site: cross-site` on exempt POSTs. | Rec |
| SEC-7 | A02/A05 | Low | `services/sessions.py:371-378` | Double-submit token not bound to the session and without the `__Host-` prefix; a planted cookie (first http visit before HSTS) defeats CSRF. | `__Host-csrf_token` and/or HMAC of the session id. | Rec |
| SEC-8 | A07 | Low | `sessions.py:228-232` | Refresh reuse detection has no grace window: a phone that lost the refresh response is logged out on retry. | Accept the previous token for ~30 s if its replacement was never used. | Rec |
| SEC-9 | A05 | Low | `docker-compose.prod.yml` networks; redis | One flat network: internet-facing Caddy can reach Postgres, Ollama and a password-less Redis that holds reset links in Celery messages (AOF on disk). | Internal `backend` network (Ollama needs outbound for `ollama pull`); Redis `requirepass`. | Rec |
| SEC-10 | A09 | Low | `auth.py:402-406,589-597` | 400 ms is a minimum, not a constant: under load the existing-account path can be slower (email enumeration). SUSPECTED. | One "maybe send" task for every request. | Rec |
| SEC-11 | A05 | Info | `docker-compose.prod.yml` web | CSP starts report-only (D29); switch to enforce after week one. | Calendar it. | — |

Solid (checked by reading every router): workspace isolation on every query; the one permission
filter on every retrieval path (search, keyword fallback, date search, row parents, sources +
whole page, catalog, What's new, verified answers, freshness, glossary, vocabulary built as a
member); all `text()` SQL uses bound parameters, `any_word_query` quotes lexemes; XFF taken
right-most-untrusted with a fixed Caddy IP; SSE data JSON-encoded; CSV injection guarded; storage
keys random and regex-checked; JWT algorithm pinned, `typ` separates access and 2FA-pending tokens,
`sid` checked against a live row on every request; log masking.

### 6. QA / SDET lead

Test counts: API 1392 `def test_` in 108 files (2482 collected with parametrize), about half
Postgres-backed, about half pure; web 226 passing unit/component tests in 28 files (after this review); Playwright 42 tests x
4 projects (Chromium/WebKit x phone/desktop) = about 158 runs. ACCEPTANCE.md: 158 rows, 294 test
references, **0 missing** (script check), 4 rows with no test by design (deploy, rollback, backup,
outage drill).

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| QA-1 | High | `apps/api/tests/test_prod_files.py:156` | The deploy-script syntax check could never fail: `.returncode == 0` sat inside the `# noqa` comment, so the assert checked a `CompletedProcess` object (always true). Proved: with a broken `rollback.sh` the old test passed, the new one fails. | Assert the return code. | **Fixed** P-QA1, 0ed8963 |
| QA-2 | Medium | `pyproject.toml`, `vite.config.ts`, CI | No coverage measurement or threshold anywhere. | pytest-cov and @vitest/coverage-v8 with a floor at today's value. | Rec |
| QA-3 | Medium | ACCEPTANCE AC-140/145/146/147 | Deploy, rollback, backup and alerting have no executable test; first real run will be in production. | A weekly/manual CI job that deploys tag A, forces an unhealthy tag B and checks rollback. | Rec |
| QA-4 | Medium | eval reports (`app/evals/run.py`) | Reports record model and prompt version only: no git SHA, corpus hash, embed model or temperature; the 90.9% run was resumed across days. n=22 gives a 95% interval of about 72-97%, so v4 vs v5 (20 vs 16 of 22) is suggestive, not proof. | Write SHA/checksums/temperature into the header; show n and an interval next to each percentage. | Rec |
| QA-5 | Low | `apps/web/playwright.config.ts:13` | `retries: 1` in CI hides flaky tests (exit 0 with "flaky"). | Fail or warn when the report shows flaky > 0. | Rec |
| QA-6 | Low | `core/ratelimit.py:167-169`; `tests/conftest.py:237-244` | Daily-limit tests use the wall clock; a run crossing midnight India time flakes. | Freeze the day too. | Rec |
| QA-7 | Low | `Documents.test.tsx:208`, `chat9d.test.tsx:178`, `unread.test.tsx:44`, `Insights.test.tsx:70` | Fixed sleeps before asserting absence. | Fake timers or wait for the request queue. | Rec |
| QA-8 | Low | `tests/conftest.py:91-104` | Every run drops and recreates the same `askdesk_test` DB: two runs at once kill each other. | PID/xdist suffix when TEST_DATABASE_URL is unset. | Rec |
| QA-9 | Low | `pyproject.toml` | No per-test timeout (only the 15-minute job timeout). | pytest-timeout, 60 s. | Rec |
| QA-10 | Low | — | Nothing checks ACCEPTANCE.md test names automatically (all correct today). | `tests/test_acceptance_refs.py`. | Rec |

Strengths: the role matrix discovers routes from OpenAPI and the raw router (hidden or unlisted
routes fail); every test runs in a rolled-back transaction; CI turns "not mounted" skips into
failures; 595 negative-style tests, dedicated IDOR/CSRF/XSS/canary/injection suites; eval test set
frozen by SHA-256; and since 9G every new test is seen failing on the old code (this review kept
that rule: 9 of 9 new tests failed on the old code).

### 7. DevOps / SRE

| ID | Sev | Where | Finding | Fix | Status |
|---|---|---|---|---|---|
| OPS-1 | High | `infra/deploy/` (no file); RUNBOOK "Not yet"; AC-146 | **No backups.** No pg_dump, no uploads archive, no restore; `rollback.sh` itself says a breaking release "needs a restore from backup". | Nightly `pg_dump -Fc` + uploads tar, encrypted (age), copied off the VM, keep 7; a pre-migration dump in deploy.sh; a restore drill. | Rec (Prompt 11, before real users) |
| OPS-2 | High | `docker-compose.prod.yml` mem limits; RUNBOOK "What runs" | Limits add up to ~6.3 GB while the RUNBOOK says "4 GB works"; no swap advice; on a 1-2 GB free VM the host OOM killer picks a victim (often Postgres or Ollama). | State the real minimum (4 GB + 2 GB swap) or shrink Ollama/worker; a test that the sum fits the documented size. | Rec |
| OPS-3 | Medium | `deploy.sh:35-36`; `api/health.py:15` | The deploy gate is liveness only: `/health` never touches DB/Redis and the worker has no healthcheck, so a release with a broken DB/Redis/Celery connection is marked deployed and never rolled back. | `/ready` (SELECT 1 + PING) for the healthcheck and deploy; `celery inspect ping` for the worker. (New endpoint -> role matrix.) | Rec |
| OPS-4 | Medium | `docker-compose.prod.yml` (no `logging:`) | Docker json-file logs grow forever; a full disk stops Postgres. | 3 x 10 MB per service + test. | **Fixed** P-OPS1 |
| OPS-5 | Medium | `docker-compose.prod.yml:85,108,132`; RUNBOOK "Every day" | Only deploy.sh exports `ASKDESK_VERSION`; the RUNBOOK's `$C up -d api worker` would look for `askdesk-api:local` and build it from whatever is checked out, without migrations. | RUNBOOK exports it from `.deployed-version`. | **Fixed** P-OPS2 |
| OPS-6 | Medium | `docs/MAINTENANCE.md` "back from zero"; compose header | Recovery steps started the **dev** compose on a server (reload servers, no HTTPS); the prod compose header named files that don't exist. | Point to the RUNBOOK production steps; correct header. | **Fixed** P-OPS2 |
| OPS-7 | Medium | `config.py:274` | Sentry not wired (`SENTRY_DSN` unused); no UptimeRobot; nobody is told about an outage. | `sentry-sdk` gated on the DSN with PII masking in `before_send`; UptimeRobot on `/api/ready`. | Rec (J5) |
| OPS-8 | Medium | `.github/workflows/ci.yml:9-11`; `security.yml:10-16` | The production Caddyfile lives under `docs/`, which CI ignores; nothing runs `caddy validate` or `compose -f docker-compose.prod.yml config`. | Trigger on `docs/deploy/**`; add a validate step. | Rec |
| OPS-9 | Medium | `security.yml:111,122-123` | The weekly Trivy image scan builds and scans the **dev** images, never the production Caddy/API images. | Scan the `Dockerfile.prod` images. | Rec |
| OPS-10 | Medium | `deploy.sh` | Nothing stops deploying a tag whose CI is red (the RUNBOOK says "wait for green" by hand). | Check the tag's CI conclusion with `gh run list --commit`. | Rec |
| OPS-11 | Medium | `rollback.sh:5-7`; migrations | Rollback assumes "migrations only add"; nothing enforces it. | A test that flags drop/rename/NOT NULL in `upgrade()` without a `# breaking:` marker. | Rec |
| OPS-12 | Low | `Dockerfile:5`, `Dockerfile.prod:8`; `security.yml:29-30` | `COPY --from=ghcr.io/astral-sh/uv:0.13.6` and the scanner images are pinned by tag, not digest; the pin test's regex misses `COPY --from=`. | Pin by digest; widen the regex. | Rec |
| OPS-13 | Low | `docs/deploy/Caddyfile:45-50` | A missing `/assets/*` file falls back to index.html with a one-year `immutable` cache. | `try_files` only for page routes. | Rec |

Strengths: only Caddy publishes ports (tested); non-root images, pip removed, base images and
Actions pinned; migrations run in one transaction before the swap, images kept per tag, automatic
rollback on an unhealthy release; trusted-proxy handling with a fixed Caddy IP; a broad security
workflow (gitleaks full history, Bandit, pip-audit with hashes, npm audit, Semgrep, Trivy) with
expiring ignores; Celery with acks_late, reject_on_worker_lost, a poison-message cap and time limits.

### 8. Technical Recruiter + Hiring Manager

| ID | Sev | Finding | Advice |
|---|---|---|---|
| HR-1 | Medium | Not deployed yet: a recruiter cannot click a link. | Prompt 10 first; a live demo URL beats any bullet. |
| HR-2 | Medium | The headline accuracy number (90.9%) rests on 22 rows; an interviewer who knows statistics will ask. | Say "20 of 22 held-out questions" and the method; keep the hit@5/MRR numbers (larger n) next to it. |
| HR-3 | Low | Commit history is very long and documentation-heavy; the story is easy to lose. | README: a 6-line "what I built / what I measured / what I learned" at the top, plus one architecture image. |
| HR-4 | Info | Strong signals for a fresher: tests that are seen failing first, a permission filter proved by canaries, citations checked by code rather than trusted from the model, real eval numbers with a frozen test set, a decision log. | Lead interviews with these. |

---

## Phase 4: fix plan by severity

| Priority | Item | Plan | Why this way |
|---|---|---|---|
| High | QA-1 broken deploy-script check | fix now (test only) | a safeguard that silently did nothing |
| High | OPS-1 backups, OPS-2 memory sizing | owner, Prompt 10/11 | needs the chosen host and off-site storage |
| High | DB-1 transaction across LLM calls | decision D76 | core answer flow; needs a load test and the owner's OK |
| Medium | FE-1 user switch, BE-1 preview label, OPS-4 logs, OPS-5/6 docs | fix now | small, local, testable |
| Medium | SEC-1 demo budget | decision D75 | a product choice (how many per visitor) on the answer path |
| Medium | DB-2/DB-7 indexes and constraint | decision D77 | schema change |
| Medium | SEC-2/3/4, BE-3, DB-3..6, OPS-3/7..11, FE-2..5, QA-2..4 | recommendations below | each is a design change or needs the owner's accounts |
| Low | FE-6/7/8, BE-2 | fix now | tiny and testable |
| Low | the rest | recommendations | |

## Phase 5: what was fixed (each test failed on the old code first)

| Fix | Commit | Change | Test (failed on old code) |
|---|---|---|---|
| P-FE1 | 3d11834 | `http.ts`: no csrf cookie means no session, so no `POST /auth/refresh` | `http.test.ts` "a visitor without a session cookie sends no refresh" (yes) |
| P-FE2 | 3d11834 | `AppShell key={me.id}`: a user switch in another tab resets every page | `Chat.test.tsx` "another tab logs in as someone else" (yes) |
| P-FE3 | 3d11834 | SourceViewer: `useQuery` before the early return | `SourceViewer.test.tsx` (yes: "Rendered more hooks than during the previous render") |
| P-FE4 | 3d11834 | EscalateDialog "sent" view keyed, focus moves into it | `trust.test.tsx` focus assertion (yes) |
| P-BE1 | bee4f65 | `ask.py`: `preview_drafts` only for staff | `test_insights.py::test_a_member_cannot_hide_a_question_from_insights_with_preview_drafts` (yes) |
| P-BE2 | bee4f65 | `files.py`: damaged DOCX -> 422; control characters out of file names | `test_files.py` (3 new cases, all failed) |
| P-QA1 | 0ed8963 | the deploy-script check asserts the return code | mutation: broken `rollback.sh` -> old test 3 passed, new test 1 failed |
| P-OPS1 | 0ed8963 | log rotation on all 6 production services | `test_prod_files.py::test_every_service_rotates_its_logs`; `compose config` renders it |
| P-OPS2 | 0ed8963 | RUNBOOK exports `ASKDESK_VERSION`; MAINTENANCE recovery uses production files; compose header | docs |

Two existing tests in `session.test.ts` called `refreshSession()` without the csrf cookie a
logged-in browser always has; they now set it (the behaviour they test is unchanged).

---

## Phase 6: final report

### Scorecard

| Area | Score /10 | One line |
|---|---|---|
| Architecture | 7.5 | clean layers, one permission filter, provider abstraction; two god-files and a DB session held across LLM calls |
| Frontend + UI/UX | 7.5 | secure fetch layer, accessible tokens, tested on phone and PC; no code splitting, per-token re-render and scroll, generic page titles |
| Backend | 8.0 | careful locking and idempotency, production config guards; approve/publish lock order and a few unlocked admin paths |
| Database | 7.0 | right indexes for search, constraints the code relies on, clean migrations; unindexed FKs, no lock_timeout, untuned Postgres |
| Security (OWASP) | 8.0 | no IDOR, injection or XSS found; demo budget drain, 2FA guessing without a per-account cap, lockout abuse |
| QA / testing | 8.5 | 2.5k API tests, role matrix that finds routes itself, mutation-checked tests; no coverage numbers, small eval n |
| DevOps / SRE | 5.0 | good images, scripts and rollback; no backups, no monitoring, memory sizing unclear, not deployed |
| Product / AI quality | 7.5 | citations and numbers checked in code, honest "not found"; 90.9% on only 22 rows; Diwali-type date questions (D73) |
| **Overall** | **7.4** | a strong fresher project with senior habits; operations are the gap |

### Plan vs reality

| Plan (SPEC / CLAUDE.md) | Reality |
|---|---|
| A-I features | built and tested; E5 numbers differ by decision (D39); I2 CSP enforce waits for week one |
| J deploy on Azure for Students | host not chosen (Azure gone, D62); prod compose, Caddy and scripts ready and smoke-tested locally |
| J4 nightly encrypted backups, tested restore | **missing** |
| J5 Sentry, UptimeRobot, outage drill | **missing** (setting exists, not wired) |
| K phone + PC, installable | done; real-phone checks wait for HTTPS (AC-137..139) |
| "Every feature has tests, incl. negative" | yes; 158 acceptance rows each name a test (0 missing) |
| "Every retrieval path uses the one permission filter" | yes, re-checked by two reviewers |
| "Every new endpoint in the role matrix" | yes; enforced automatically |
| "Everything stays free" | yes; the Groq free tier (~40 answers/day) is the binding limit, see D39/D75 |

### Files changed in this review

| File | Why |
|---|---|
| `apps/web/src/api/http.ts`, `http.test.ts` | P-FE1 |
| `apps/web/src/components/AppShell.tsx`, `src/pages/Chat.test.tsx` | P-FE2 |
| `apps/web/src/chat/SourceViewer.tsx`, `SourceViewer.test.tsx` (new) | P-FE3 |
| `apps/web/src/chat/EscalateDialog.tsx`, `src/pages/trust.test.tsx` | P-FE4 |
| `apps/web/src/auth/session.test.ts` | test setup: a logged-in browser has the csrf cookie |
| `apps/api/app/api/ask.py`, `tests/test_insights.py` | P-BE1 |
| `apps/api/app/services/files.py`, `tests/test_files.py` | P-BE2 |
| `apps/api/tests/test_prod_files.py` | P-QA1, P-OPS1 test |
| `docker-compose.prod.yml` | P-OPS1, header |
| `docs/RUNBOOK.md`, `docs/MAINTENANCE.md` | P-OPS2 |
| `docs/DECISIONS.md` (D75-D78), `docs/STATUS.md`, `docs/handbook/notes.md`, this file | paperwork |

### What is left for the owner

1. Approve or change D75-D78 (and the older D47-D74) in the table at the top of DECISIONS.md.
2. Before any real student uses it: backups with a tested restore (OPS-1) and monitoring (OPS-7).
3. Choose a host with at least 4 GB RAM (+2 GB swap) for the current limits, or ask for a smaller
   profile (OPS-2).
4. Hand check (docs/HUMAN-CHECKS.md), then Prompt 10.
5. Recommendations worth doing next, in order: D76 (transaction), D75 (demo budget), OPS-3 `/ready`,
   SEC-2/SEC-3 (2FA cap, device-cookie lockout), FE-3 (code splitting), FE-5 (page titles),
   QA-2 (coverage), QA-4 (eval report metadata).

### Deployment checklist (from docs/RUNBOOK.md)

On the laptop (PowerShell), after CI is green:
```powershell
git tag v1.0.0
git push origin v1.0.0
```
On the server (bash, Ubuntu 24.04, 4 GB+ RAM):
```bash
# once: Docker from docs.docker.com, then
sudo usermod -aG docker $USER            # log out and in again
git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
python3 apps/api/scripts/make_env.py --example infra/deploy/env.production.example
nano .env                                 # domain, Groq key, Gmail app password: typed by you
chmod 600 .env
infra/deploy/deploy.sh v1.0.0             # build, migrate, start, /health, auto-rollback
infra/deploy/first-run.sh                 # bge-m3 + demo workspace; ends "ok: the demo answered"
# every day
export ASKDESK_VERSION="$(cat .deployed-version)"
C="docker compose -f docker-compose.prod.yml"
$C ps && $C logs --tail 100 api worker web
# roll back
infra/deploy/rollback.sh v1.0.0
```
Firewall: TCP 80, 443 and UDP 443 open; SSH only from your IP. DuckDNS name -> the server's IP.
After one week: `CSP_MODE=enforce`, `$C up -d web`.

### Verdict

Would a top-company interviewer be impressed? **Yes, for an SDE-1 / GenAI role, with one
caveat.** The impressive part is not the feature list; it is the habits: a single permission
filter proved by canary tests, citations and numbers checked by code instead of trusted from the
model, a frozen eval set, a decision log, and tests that are shown failing before the fix. The
caveat is operations: it is not deployed, has no backups and no monitoring, and the headline
accuracy rests on 22 questions. Ship it (Prompt 10), add backups and Sentry, and say "20 of 22"
out loud before anyone asks.

### Resume bullets (numbers from the reports)

- Built AskDesk, a RAG helpdesk (FastAPI, PostgreSQL + pgvector hybrid search with RRF, Celery,
  React/TypeScript) that answers students only from published college circulars, with every
  citation and number checked by code; 20 of 22 held-out pilot questions answered correctly on a
  free-tier LLM (README, pilot report).
- Designed one permission filter used by every retrieval path; canary documents (4/4) and 8/8
  unanswerable questions never leaked, and demo search reached hit@5 100% / MRR 0.954 over 88
  scored questions (docs/STATUS.md).
- Wrote about 2,500 API tests, ~230 web unit tests and a Playwright matrix (158 runs on Chromium
  and WebKit, phone and desktop); an automatic role-matrix test covers every endpoint for five roles.
- Secured accounts with Argon2id, rotating refresh tokens with reuse detection, TOTP 2FA,
  double-submit CSRF and per-IP/per-account rate limits; CI runs gitleaks, Bandit, pip-audit,
  npm audit, Semgrep and Trivy.

### 30-second pitch

"Students ask the same questions every semester, and the answers are buried in PDFs. AskDesk
lets them ask in their own words, in English or Hinglish, and answers only from the college's
published circulars, with a link to the exact page. The model never has the last word: my code
checks every citation and every number, and if the documents don't say it, it says so and sends
the question to a coordinator, whose answer becomes a verified answer. It knows when a circular
was replaced, keeps staff-only documents away from students, and on a real department's
documents it answered 20 of 22 held-out questions correctly on a free model."
