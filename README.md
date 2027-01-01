# AskDesk: AI-Powered College Document Helpdesk

**Ask a question about college rules and dates. Get an answer with the document and page it came from.**

AskDesk is a RAG application (search first, then an AI writes the answer) for official college
documents. It has a React frontend, a FastAPI backend, and PostgreSQL with pgvector. Python checks
every sentence of the AI against its source. When the documents don't hold the answer, AskDesk is
built to say so instead of guessing.

### [Try the live demo](https://askdesk-demo.onrender.com)

No account needed: press **Start the demo** and ask a question. The server is free and sleeps when
nobody uses it, so the first page can take a minute or two to open. After that it is fast.

The demo is a showcase with fictional documents. There are no real users yet.

![An answer with its sources](docs/screenshots/answer.png)

> All screenshots show the built-in demo. The demo college and its documents are fictional.

**Contents:** [Problem](#the-problem) · [Solution](#the-solution) · [Features](#key-features) ·
[Stack](#technology-stack) · [Architecture](#architecture) · [RAG workflow](#rag-workflow) ·
[Structure](#project-structure) · [Run it](#run-it-locally) · [Settings](#environment-variables) ·
[API](#api) · [Evaluation](#evaluation) · [Security](#security) · [Limitations](#limitations) ·
[Documentation](#documentation)

## The problem

College information is spread over academic calendars, circulars, regulations and notices. A
student who needs one date may have to open several long PDFs, read tables that run over many
pages, and work out whether a later circular changed the rule. A general chatbot does not know
these documents and can invent a date.

## The solution

1. Staff upload PDF or DOCX files. A worker reads them, cuts them into pieces and stores a vector
   for each piece.
2. A question is searched by meaning and by words.
3. One AI call writes the answer from the best passages and marks its sources.
4. Python calculates, checks every sentence, and removes what its source does not support.

## Key features

- **Answers with sources.** Every source opens at the page it came from.
- **Checked by code, not only by the AI.** Python removes sentences without a valid source, or
  whose dates and numbers are not in the cited text. Python also does the calculations. The check
  has [known weaknesses](#limitations).
- **Tables handled as data.** Python picks the rows a question asks for (dates, department,
  printed label) and adds rows that the AI left out of a list.
- **Version-aware.** A revised document replaces the old one when staff publish it. Answers
  never use a replaced version.
- **Document management.** Staff upload PDF or DOCX files, check for personal data, preview and
  publish. Students can read every published document.
- **Conversation history** with follow-up questions, and students can delete their own data.
- **Accounts and roles.** Email verification, member, staff and admin roles, and two-factor
  sign-in for staff.
- **Honest failures.** A used-up AI limit, a busy service and a timeout each get their own
  message, and "Try again" does not store a question twice.
- **Privacy.** Phone numbers, emails and roll numbers are masked before a question is stored or
  sent to a model.

| Ask | Documents | Log in |
|---|---|---|
| ![Main chat page](docs/screenshots/chat.png) | ![Document list](docs/screenshots/documents.png) | ![Login page](docs/screenshots/login.png) |

## Technology stack

| Area | Used |
|---|---|
| Frontend | React 19, TypeScript, Vite, React Router, TanStack Query, Tailwind CSS |
| Backend | Python 3.13, FastAPI, Pydantic 2, SQLAlchemy 2 (async), Alembic |
| Data | PostgreSQL 16 with pgvector and full-text search, Redis 7 |
| Background work | Celery worker with Beat |
| AI | Groq (`openai/gpt-oss-20b`) or a local Ollama model for answers; `bge-m3` in Ollama for embeddings |
| Documents | pdfplumber, python-docx, Tesseract OCR |
| Tests | pytest, Vitest, Playwright, axe |
| Infrastructure | Docker Compose, Caddy, GitHub Actions |
| Live demo | Render, Neon (PostgreSQL), Upstash (Redis), Cloudflare Workers AI (`bge-m3`), Groq |

## Architecture

```mermaid
flowchart LR
  B[Browser<br/>React + Vite] --> A[FastAPI]
  A --> P[(PostgreSQL 16<br/>pgvector + full text)]
  A --> R[(Redis 7<br/>limits, queue)]
  A --> L{{Answers<br/>Groq or Ollama}}
  A --> E{{Embeddings<br/>bge-m3 in Ollama}}
  W[Celery worker + Beat] --> P
  W --> R
  W --> E
  A -.->|uploaded file| W
```

In the production setup, Caddy serves the web app and forwards `/api` to FastAPI.

### What happens to a question

```mermaid
flowchart TD
  Q[Student question] --> API[Backend API<br/>login, limits, personal data masked]
  API --> V{Approved answer<br/>already exists?}
  V -->|yes| F[Final answer with sources]
  V -->|no| S[Hybrid search<br/>meaning + words, permission filter]
  S --> C[Context<br/>best passages and table rows]
  C --> D{Can Python answer alone?<br/>date checks, durations}
  D -->|yes| F
  D -->|no| G[One AI call<br/>every sentence marked with a source]
  G --> K[Python calculates and checks<br/>sources, dates, numbers, missing rows]
  K -->|something is left| F
  K -->|nothing is left| N[Not found<br/>closest documents shown]
```

A follow-up such as "and when?" can cost one more small AI call, which turns it into a full
question first.

## RAG workflow

```mermaid
flowchart LR
  F[PDF or DOCX] --> X[Extract<br/>text, tables, OCR]
  X --> C[Chunk<br/>keep page and heading]
  C --> E[Embed<br/>bge-m3]
  E --> D[(PostgreSQL<br/>+ pgvector)]
  Q[Question] --> S[Hybrid search]
  D --> S
  S --> G[Generate<br/>one AI call]
  G --> V[Check<br/>every sentence]
  V --> A[Answer<br/>with pages]
```

| Stage | What it does | Code in `backend/app/services/rag/` |
|---|---|---|
| Ingestion | Runs the steps for one uploaded file | `ingestion/` |
| Extraction | Reads text, columns and tables from PDF and DOCX; OCR for scans | `extraction/` |
| Preprocessing | Finds and masks personal data | `preprocessing/` |
| Chunking | About 400 tokens a piece; a table row keeps its column names and table title | `chunking/` |
| Query | Follow-ups, relative dates, abbreviations, spelling | `query/` |
| Retrieval | Vector and full-text results joined by Reciprocal Rank Fusion, through one permission filter | `retrieval/` |
| Context | Short documents whole; from long ones the best passages and matching rows | `context/` |
| Generation | One call that must mark sentences with `[S1]`-style sources; calculations | `generation/`, `prompts/` |
| Grounding | Removes text that its source does not support | `grounding/` |
| Citations | Reads the source markers; the page comes from the database | `citations/` |

Embeddings (`bge-m3`, 1,024 numbers) are made by `backend/app/providers/`. Reranking by the AI exists in
`reranking/`, but it is switched off. Every step with its input, output and limits:
[docs/RAG_PIPELINE.md](docs/RAG_PIPELINE.md).

## Project structure

```text
askdesk/
├── frontend/                 React + TypeScript
│   ├── src/                  Pages, chat, documents, login, components, API client
│   └── e2e/                  Browser tests (Playwright)
├── backend/                  FastAPI and the Celery worker
│   ├── app/
│   │   ├── main.py           Start of the API
│   │   ├── api/              HTTP endpoints, one file per area
│   │   ├── core/             Settings, security, limits, errors
│   │   ├── models/           Database tables (SQLAlchemy)
│   │   ├── database/         Engine and session
│   │   ├── services/
│   │   │   ├── authentication/   Accounts, sessions, permission filter
│   │   │   ├── documents/        Files, publishing, library
│   │   │   └── rag/              The RAG pipeline
│   │   ├── providers/        AI, embedding and email clients
│   │   └── tasks/            Background jobs
│   └── tests/                Backend tests
├── database/                 Migrations and demo documents
├── evaluation/               Question sets, scripts and reports
├── infrastructure/           Server deployment
├── tests/fixtures/           Sample files for tests
├── docs/                     Guides, decisions, security
├── docker-compose.yml        Development
└── docker-compose.prod.yml   Production
```

| Part | In short | Guide |
|---|---|---|
| Frontend | Grouped by feature. API types are generated from the backend. Answers arrive as a stream | [Frontend guide](docs/FRONTEND_GUIDE.md) |
| Backend | One application in modules: endpoints, services, models. Slow jobs run in a worker | [Backend guide](docs/BACKEND_GUIDE.md) |
| Database | PostgreSQL keeps documents, vectors and chats. Redis keeps limits and the job queue | [Database guide](docs/DATABASE.md) |
| RAG | Ten small packages, one for each stage | [RAG pipeline](docs/RAG_PIPELINE.md) |

## Run it locally

### With Docker (recommended)

You need Docker, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com).

```sh
git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
uv run --directory backend python scripts/make_env.py
ollama pull bge-m3 && ollama pull qwen2.5:3b
docker compose up -d --build
docker compose exec api sh -c "python -m app.seed --demo-only && python -m app.seed_demo"
```

The second line creates `.env` with new random secrets. The API runs the database migrations
when it starts. Then open http://localhost:5173/demo and press **Start the demo**.

By default a small local model writes the answers. For Groq, set `GROQ_API_KEY` and
`LLM_PROVIDERS=groq` in `.env`, then run `docker compose up -d api worker`.

| Address | What |
|---|---|
| http://localhost:5173 | Web app |
| http://localhost:8000/docs | API documentation (development only) |
| http://localhost:8025 | Mailpit, which catches local emails |

To create your own college with an admin account (it asks for a password):

```sh
docker compose run --rm api python -m app.seed --slug test --name "Test College" --domain college.test --admin-email admin@college.test
```

### Without Docker for the app code

You need Python 3.13 and Node.js 24. PostgreSQL, Redis and Mailpit still run in Docker. In
`.env`, set `OLLAMA_BASE_URL=http://localhost:11434` and `STORAGE_DIR` to a local folder.
Scanned PDFs also need Tesseract.

```sh
docker compose up -d postgres redis mailpit

# Backend: creates backend/.venv and installs the locked packages
cd backend
uv sync
uv run python -m alembic upgrade head
uv run python -m uvicorn app.main:create_app --factory --port 8000

# Worker, in a second terminal in backend (on Windows add --pool=solo)
uv run python -m celery -A app.worker.celery_app worker --loglevel=INFO

# Frontend, in a third terminal
cd frontend
npm ci
npm run dev
```

### Tests

```sh
docker compose exec api python -m pytest
docker compose exec web npm test
```

The tests use fake AI, embedding and email providers, so they need no API key.

### VS Code

Run `code .` in the project folder. **Terminal > Run Task** lists tasks that start and test each part.
Details: [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md). Problems:
[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Environment variables

`make_env.py` copies [.env.example](.env.example), which explains every setting. The main ones:

| Variable | Purpose |
|---|---|
| `POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD` | Database container |
| `DATABASE_URL`, `REDIS_URL` | Connections |
| `JWT_SECRET` | Signs login tokens |
| `TOTP_ENCRYPTION_KEY` | Encrypts two-factor secrets |
| `LLM_PROVIDERS`, `LLM_FALLBACK` | Which AI answers, and whether the next one is tried when it fails |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq (optional) |
| `OLLAMA_BASE_URL`, `OLLAMA_CHAT_MODEL`, `OLLAMA_EMBED_MODEL` | Local models |
| `EMAIL_PROVIDER`, `SMTP_*`, `BREVO_API_KEY`, `EMAIL_FROM` | Email |
| `APP_BASE_URL` | Address used in email links |

Never commit `.env`. Git ignores it.

## API

With the app running, http://localhost:8000/docs lists every endpoint and lets you try it. The same
description is in [backend/openapi.json](backend/openapi.json). The most important ones:

| Endpoint | What |
|---|---|
| `POST /ask` | Ask a question; the answer comes back as a stream of events |
| `GET /search` | Search without an AI answer |
| `GET /sources/{chunk_id}/page` | The page behind a source |
| `POST /documents` | Upload a document (staff) |
| `POST /documents/{document_id}/publish` | Publish it (staff) |

## Evaluation

Each row is a separate run with other questions, and often another model and an earlier version of the
code. Don't add them up. None of them is a general accuracy figure for AskDesk.

| Date | Questions about | Correct | Kind |
|---|---|---|---|
| 2026-12-23 | Random fictional PDFs | 38 of 38 | Development sample, used while fixing |
| 2026-12-23 | Random fictional PDFs | 23 of 24 | Unseen PDFs |
| 2026-12-23 | Real college documents | 14 of 16 | Stopped early at the AI's daily limit |
| 2026-12-27 | Two sets of new questions | 29 of 35 | First try |
| December 2026 | One academic calendar | 17 of 20 | Scored by hand; not run again since |

Method, models, evidence and limits of every row: [docs/EVALUATION.md](docs/EVALUATION.md).

### Results of the automatic evaluations

| What | Result | Source |
|---|---|---|
| Demo retrieval, 109 questions (88 scored) | hit@5 100%, MRR 0.954 | [report](evaluation/reports/demo-retrieval-9f-demo-retrieval.md) |
| Demo answers, gpt-oss-120b (Groq), test split | 88.9% correct, 9 questions | [report](evaluation/reports/demo-answer-8b-test-new-v4-120b.md) |
| Demo answers, small local model qwen2.5:3b, dev split | 55.1% correct, 69 questions | [report](evaluation/reports/demo-answer-9g-after2-v4.md) |

These ran on the fictional demo documents with earlier versions of the pipeline.

### Software tests

Full run in GitHub Actions, 2027-01-01: backend 2,998 passed, 21 skipped. Frontend 204 passed.
Browser tests (Playwright, phone and desktop, Chromium and WebKit) 146 passed, 6 skipped. None failed.

## Security

Argon2id password hashes, rotating refresh tokens, two-factor sign-in, CSRF protection, a
Content Security Policy, rate limits, and a role test that covers every endpoint. A security
workflow runs gitleaks, Bandit, pip-audit, npm audit, Semgrep and Trivy. Details:
[docs/SECURITY.md](docs/SECURITY.md).

## Limitations

- **The source check compares words, numbers and codes, not meaning.** A wrong statement that uses
  the right words can pass.
- **An answer can leave out a condition.** Some answers about the FF re-examination omitted its
  weightage rule.
- The 20-question calendar benchmark has not been run on the current version.
- Quality depends on the document, on what the search finds and on how complex the question is.
  Poor scans and unusual table layouts are the hardest.
- The same question can get a differently worded answer. Python completes lists, but it cannot
  yet restore a missing field in a comparison.
- Small local models give clearly weaker answers than the Groq models.
- Groq's free tier has request and token limits, so heavy use can pause answers.
- Labels such as "Tentative" are found only when they are printed in brackets.
- The live demo has daily limits, sleeps when unused, and has no uploads or accounts.

## Future improvements

- Score the full benchmark again, and add documents from more colleges.
- Check comparisons for missing fields, as lists are checked today.
- Check that a reason or condition belongs to the rule it is given for.
- Automatic database backups.
- Show table questions as tables in the answer.

## Documentation

| Guide | About |
|---|---|
| [Codebase guide](docs/CODEBASE_GUIDE.md) | Where everything is; start here |
| [Architecture](docs/ARCHITECTURE.md) | The parts, and one question from start to end |
| [Frontend](docs/FRONTEND_GUIDE.md) · [Backend](docs/BACKEND_GUIDE.md) · [Database](docs/DATABASE.md) | How each part works and where to change it |
| [RAG pipeline](docs/RAG_PIPELINE.md) · [Evaluation](docs/EVALUATION.md) | How answers are made and measured |
| [Local setup](docs/LOCAL_SETUP.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) | Running it |
| [Security](docs/SECURITY.md) · [Runbook](docs/RUNBOOK.md) · [Decisions](docs/DECISIONS.md) | Scans, deployment, reasons |

## Credits

Built by [shaikazaz](https://github.com/shaikazaz). Licence: [MIT](LICENSE).
