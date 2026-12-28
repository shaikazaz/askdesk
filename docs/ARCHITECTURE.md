# AskDesk architecture

What runs, how one document and one question travel through it, and where the code is.
Why things are this way: [DECISIONS.md](DECISIONS.md). How to put it on a server:
[RUNBOOK.md](RUNBOOK.md). What to build: [SPEC.md](SPEC.md).

## Parts

```mermaid
flowchart LR
  B[Browser<br/>React + Vite] -->|HTTPS| C[Caddy<br/>static web app + /api]
  C --> A[FastAPI]
  A --> P[(PostgreSQL 16<br/>pgvector + full text)]
  A --> R[(Redis 7<br/>limits, queue)]
  A --> L{{AI for answers<br/>Groq models, local Ollama}}
  A --> E{{Embeddings<br/>bge-m3 in Ollama}}
  W[Celery worker + Beat] --> P
  W --> R
  W --> E
  A -.->|uploaded file| W
```

| Part | Job | Code |
|---|---|---|
| Web app | screens for students, staff and admins | `frontend/src` (`pages/`, `chat/`, `documents/`, `components/`); one menu of four pages, staff pages load only for staff |
| API | login, permissions, documents, answers | `backend/app/api` (one file per area), `backend/app/services` (the logic) |
| Worker | reads files, makes embeddings, sends mail, deletes old data | `backend/app/tasks`, `backend/app/ingest` |
| AI clients | the order of providers, retries, fakes for tests | `backend/app/providers` |
| Database | tables and migrations | `backend/app/models`, `backend/migrations` |

## A document: from upload to answers

1. **Upload** (`api/documents.py`, `services/documents/files.py`): PDF or DOCX, checked by content, size and
   pages; the category is guessed from the title (`services/documents/categories.py`).
2. **Read** (`services/rag/extraction/parsing.py`, `layout.py`, `ocr.py`): columns, tables with and without lines,
   tables that go on over several pages, scans and pictures with text (Tesseract, on our server).
3. **Cut into pieces** (`services/rag/chunking/chunking.py`): a row keeps its column names and its table's title.
4. **Personal data check** (`services/rag/preprocessing/pii.py`): a person must confirm before publishing.
5. **Draft -> published** (`services/documents/publishing.py`): staff decide. A new version replaces the old
   one when it is published. "Changes a part of" links a circular to the document it amends.
   Failed files show the reason; "Reprocess" reads the file again.

## A question: from text to a checked answer (`services/rag/generation/answer.py`)

One question is one AI call. Everything else is plain Python.

```
question -> search -> what the AI reads -> ONE AI call -> Python: calculate, check -> answer
```

1. **Fixed replies**: questions about one's own marks or fees get a fixed reply without AI
   (`personal_records.py`). Personal data in the question is masked.
2. **Follow-up**: "and when?" becomes a full question (`rewrite.py`). Only this step can cost a second
   small AI call, and only when the question points back at the chat (`stands_alone`).
3. An approved **verified answer** that matches is shown first (`verified.py`).
4. **Search** (`retrieve.py`, `search.py`): by meaning (pgvector) and by words (full text), joined by
   rank, through the one permission filter. Relative dates are resolved in code (`dates.py`).
   An older edition leaves when the amended one is published too (`editions.py`).
5. **What the AI reads** (`reading.py`): short documents completely; of long ones the closest pieces and
   table rows, best first, then rows of the months it names. `row_filter.py` picks the rows that the
   question describes: a group of a table ("Department of Physics"), a "quoted word", a printed
   label ("(Tentative)", in a row or in the title of the table), days or months. Tables are
   written short: the column names once, then the values. At most about 4,000 tokens.
   **Python alone** (`table_answers.py`) answers "which dates or totals are wrong?"
   (`date_audit.py`) and "how many days from ... to ...?": no AI call.
6. **The AI call** (`prompts/answer_v11.txt`): it understands the question, chooses the facts, handles
   conditions and conflicts, and marks every sentence with its source [S1]. It never calculates: it
   writes a tag such as `{{days: 2026-08-03, 2026-11-30}}`.
7. **Calculate** (`calculate.py`): Python puts the result in the place of the tag.
8. **Check** (`citations.py`, `grounding.py`, `datecheck.py`): a sentence leaves when its source does
   not exist, or does not have its numbers and dates, or when it joins a date with a department or
   semester of another row. A wrong weekday in a document gets a note. When the question asks for a
   list, Python puts the rows that the AI forgot into it, or says how many are missing.
9. **Save** (`answer_record.py`): the answer, its sources and the checks. Nothing left: "not found" with
   the closest documents and the advice to ask the department office.

The staff page "Check an answer" shows these steps for one question.
`python -m app.trace_document FILE.pdf` shows how a file was read, without AI.

## Who sees what

One filter for every way to a document's text: `services/authentication/permissions.py`. Members and demo guests:
published documents for everyone. Staff and admins: also staff-only ones, and drafts in the preview.
Nobody: replaced, unpublished, failed documents, or another college. Search, answers, the source
viewer, the library and old chats all use it; an old answer whose source may no longer be read is
hidden. `tests/test_role_matrix.py` checks every endpoint for every role, `test_attacks.py` other
people's ids, and "canary" texts prove that hidden documents never reach a student.

## Main tables

`workspaces`, `users`, `refresh_tokens` (devices), `documents` (versions share `version_group_id`;
since migration 0018 also `category`, `department`, `amends_id`; since 0019 `extraction`, how well each page was read), `chunks` (text, embedding, page),
`conversations`, `messages` (answer, sources, checks), `escalations`, `verified_answers`,
`feedback`, `glossary_terms`, `audit_logs` (rows are only added).

## API

Base path `/api`. Machine-readable: `backend/openapi.json`; pages to try it: http://localhost:8000/docs
(development only). The web app's types are generated from it (`npm run gen:api`).

Since D101 these have no screen, only the API: escalations, verified answers, glossary, insights,
overview, and the admin area.

**An answer that did not come.** `POST /ask` saves the question first. The `error` event then says why:
`llm_daily_limit`, `llm_rate_limited`, `llm_timeout`, `llm_unavailable` or `llm_error`, with
`retry_after` (seconds) only when the AI service named a time. The browser sends its own
`question_id`: the same id again is the same question, so "Try again" never stores it twice. Stop
closes the request; the server closes its connection to the AI and saves "stopped".

| Area | Who | Endpoints |
|---|---|---|
| health | everyone | `GET /health` |
| auth | everyone (login, signup, reset); the logged-in person for `/me` | `GET /w/{slug}/public`, `POST /w/{slug}/auth/signup`, `POST /auth/verify-email`, `POST /w/{slug}/auth/login`, `POST /auth/2fa/verify`, `POST /auth/refresh`, `POST /auth/logout`, `POST /w/{slug}/auth/password-reset`, `POST /auth/password-reset/confirm`, `POST /auth/guest`, `GET /me`, `PATCH /me/profile` |
| account | the logged-in person, own account only | `DELETE /me`, `GET /me/sessions`, `DELETE /me/sessions/{session_id}`, `POST /me/sessions/revoke-others`, `POST /me/password`, `GET /me/2fa`, `POST /me/2fa/setup`, `POST /me/2fa/enable`, `POST /me/2fa/disable`, `POST /me/2fa/backup-codes`, `POST /me/reauth` |
| admin | admins | `GET /admin/users`, `PATCH /admin/users/{user_id}`, `DELETE /admin/users/{user_id}/2fa`, `GET /admin/workspace`, `PATCH /admin/workspace`, `GET /admin/audit-logs`, `GET /admin/feature-flags`, `PUT /admin/feature-flags/{key}`, `DELETE /admin/users/{user_id}/data` |
| documents | staff and admins; reading a published document again: admins only | `POST /documents`, `GET /documents`, `POST /documents/{document_id}/versions`, `GET /documents/{document_id}`, `PATCH /documents/{document_id}`, `DELETE /documents/{document_id}`, `GET /documents/{document_id}/chunks`, `POST /documents/{document_id}/reprocess`, `POST /documents/{document_id}/reprocess-published`, `POST /documents/{document_id}/confirm-personal-data`, `POST /documents/{document_id}/publish`, `POST /documents/{document_id}/unpublish` |
| ask | members, staff, admins, demo guests; own chats only | `POST /ask`, `GET /search`, `GET /sources/{chunk_id}`, `GET /sources/{chunk_id}/page`, `GET /whats-new`, `GET /conversations`, `GET /conversations/{conversation_id}`, `DELETE /conversations/{conversation_id}` |
| library | members, staff, admins, demo guests; through the permission filter | `GET /library`, `GET /library/{document_id}`, `GET /library/{document_id}/parts/{part}` |
| escalations | members (own questions), staff and admins (queue) | `POST /escalations`, `GET /escalations`, `GET /me/escalations`, `GET /escalations/{escalation_id}`, `POST /escalations/{escalation_id}/take`, `POST /escalations/{escalation_id}/answer` |
| feedback | the person who got the answer | `PUT /messages/{message_id}/feedback` |
| insights | staff and admins | `GET /insights`, `GET /reviews`, `POST /reviews`, `GET /reviews/{review_id}/answers.csv`, `GET /reviews/{review_id}/key.csv`, `GET /overview` |
| debug | staff and admins; off in production unless `RAG_DEBUG=true` | `POST /debug/ask` |
| verified answers | staff and admins; approval by a second person | `GET /verified-answers`, `POST /verified-answers`, `GET /verified-answers/{answer_id}`, `POST /verified-answers/{answer_id}/revisions`, `POST /verified-answers/{answer_id}/approve`, `POST /verified-answers/{answer_id}/reject`, `POST /verified-answers/{answer_id}/archive` |
| glossary | staff and admins | `GET /glossary`, `POST /glossary`, `PATCH /glossary/{term_id}`, `DELETE /glossary/{term_id}` |
| security | browsers (rate limited) | `POST /csp-report` |

## Settings that change answers

`LLM_PROVIDERS` (the first one answers), `GROQ_MODEL`, `LLM_FALLBACK` (try the next providers when the
first is down; off), `ANSWER_PROMPT_VERSION`, `CONTEXT_TOKEN_BUDGET` (how much the AI reads), `RAG_DEBUG`
(staff check page in production).
All settings with their defaults: `backend/app/core/config.py`; for a server:
`infrastructure/deployment/env.production.example`.

## Tests

API (pytest, fakes, offline), web (Vitest), browser (Playwright: phone and PC, Chromium and WebKit),
answer quality (`evaluation/README.md`). To run the API suite in half the time, run two halves side by
side, each with its own `TEST_DATABASE_URL` (a name with `_test`) and `TEST_REDIS_DB` (1-15).
