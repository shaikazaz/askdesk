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
| Web app | screens for students, staff and admins | `apps/web/src` (`pages/`, `chat/`, `documents/`, `trust/`, `components/`) |
| API | login, permissions, documents, answers | `apps/api/app/api` (one file per area), `apps/api/app/services` (the logic) |
| Worker | reads files, makes embeddings, sends mail, deletes old data | `apps/api/app/tasks`, `apps/api/app/ingest` |
| AI clients | the order of providers, retries, fakes for tests | `apps/api/app/providers` |
| Database | tables and migrations | `apps/api/app/models`, `apps/api/migrations` |

## A document: from upload to answers

1. **Upload** (`api/documents.py`, `services/files.py`): PDF or DOCX, checked by content, size and
   pages; the category is guessed from the title (`services/categories.py`).
2. **Read** (`ingest/parsing.py`, `layout.py`, `ocr.py`): columns, tables with and without lines,
   tables that go on over several pages, scans and pictures with text (Tesseract, on our server).
3. **Cut into pieces** (`ingest/chunking.py`): a row keeps its column names and its table's title.
4. **Personal data check** (`ingest/pii.py`): a person must confirm before publishing.
5. **Draft -> published** (`services/publishing.py`): staff decide. A new version replaces the old
   one when it is published. "Changes a part of" links a circular to the document it amends.
   Failed files show the reason; "Reprocess" reads the file again.

## A question: from text to a checked answer (`services/answer.py`)

1. Personal data in the question is masked; questions about one's own marks or fees get a fixed
   reply without AI (`personal_records.py`).
2. A follow-up is rewritten as a full question (`rewrite.py`); relative dates are resolved in code.
3. An approved **verified answer** that matches is shown first (`verified.py`).
4. **Search** (`retrieve.py`, `search.py`): the question and each of its parts, by meaning
   (pgvector) and by words (full text), joined by rank. Named documents and the asked academic year
   come first; an older edition leaves when the amended one is published too.
5. **Reading** (`reading.py`): whole documents when they fit, else the best pieces with neighbours.
6. **Evidence by code** (`evidence.py`): which parts the question has (odd/even, regular/arrear ...),
   which table rows fit, which dates differ between documents. `plan.py` lists every fact the
   question needs and looks each one up in the rows; when all are found, the rows are the answer
   and steps 7 to 9 are skipped (`ANSWER_BY_CODE`). `date_audit.py` finds dates that cannot be right.
7. **The AI writes** from numbered sources only (`prompts/answer_v8.txt`).
8. **Checks** (`citations.py`, `grounding.py`, `durations.py`, `calculations.py`): a sentence without a
   source, or with a number or date its source does not have, is removed. Sums and day counts are
   computed again by code. A mid-term date is never shown as the regular examination.
9. **Complete?** A missing part is searched and asked once more; what is still missing is named and
   the answer is marked "Partial answer". Left-out rows and second dates are added from the sources.
10. "Not found" says why, and offers a coordinator (`escalations.py`).

The staff page "Check an answer" shows each of these steps for one question.

## Who sees what

One filter for every way to a document's text: `services/permissions.py`. Members and demo guests:
published documents for everyone. Staff and admins: also staff-only ones, and drafts in the preview.
Nobody: replaced, unpublished, failed documents, or another college. Search, answers, the source
viewer, the library and old chats all use it; an old answer whose source may no longer be read is
hidden. `tests/test_role_matrix.py` checks every endpoint for every role, `test_attacks.py` other
people's ids, and "canary" texts prove that hidden documents never reach a student.

## Main tables

`workspaces`, `users`, `refresh_tokens` (devices), `documents` (versions share `version_group_id`;
since migration 0018 also `category`, `department`, `amends_id`), `chunks` (text, embedding, page),
`conversations`, `messages` (answer, sources, checks), `escalations`, `verified_answers`,
`feedback`, `glossary_terms`, `audit_logs` (rows are only added).

## API

Base path `/api`. Machine-readable: `apps/api/openapi.json`; pages to try it: http://localhost:8000/docs
(development only). The web app's types are generated from it (`npm run gen:api`).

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

`LLM_PROVIDERS`, `GROQ_MODELS`, `ANSWER_PROMPT_VERSION`, `CONTEXT_TOKEN_BUDGET` (how much the AI reads),
`READ_FURTHER` (second looks), `EVIDENCE_BY_CODE` (step 6), `RAG_DEBUG` (staff check page in production).
All settings with their defaults: `apps/api/app/core/config.py`; for a server:
`infra/deploy/env.production.example`.

## Tests

API (pytest, fakes, offline), web (Vitest), browser (Playwright: phone and PC, Chromium and WebKit),
answer quality (`evals/README.md`). To run the API suite in half the time, run two halves side by
side, each with its own `TEST_DATABASE_URL` (a name with `_test`) and `TEST_REDIS_DB` (1-15).
