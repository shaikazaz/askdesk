# AskDesk: AI-Powered College Document Helpdesk

AskDesk lets students ask questions in their own words and answers them from the college's
published documents. Each answer shows the document, date and page it came from. When the
documents don't hold the answer, AskDesk says so instead of guessing.

![An answer with its sources](docs/screenshots/answer.png)

> All screenshots show the built-in demo. The demo college and its documents are fictional.

**Contents:** [Problem](#the-problem) · [Features](#key-features) · [Stack](#technology-stack) ·
[Architecture](#architecture) · [RAG workflow](#rag-workflow) · [Structure](#project-structure) ·
[Run it](#run-it-locally) · [Settings](#environment-variables) · [Evaluation](#evaluation) ·
[Limitations](#limitations)

## The problem

College information is spread over academic calendars, circulars, regulations and notices. A
student who needs one date may have to open several long PDFs, read tables that run over many
pages, and work out whether a later circular changed the rule. A general chatbot does not know
these documents and can invent a date. AskDesk answers only from what the college published,
and shows where to check it.

## Key features

- **Answers with sources.** Every source opens at the page it came from.
- **Checked by code, not only by the AI.** Python removes sentences without a valid source, or
  whose dates and numbers are not in the cited text. Python also does the calculations.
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

| Stage | What it does | Code in `apps/api/app` |
|---|---|---|
| Ingestion | Checks the type, size and content of the file; the worker processes it | `api/documents.py`, `tasks/` |
| Extraction | Reads text, columns and tables from PDF and DOCX; OCR for scans | `ingest/parsing.py`, `layout.py`, `ocr.py` |
| Chunking | About 400 tokens a piece; a table row keeps its column names and table title | `ingest/chunking.py` |
| Embeddings | `bge-m3`, 1,024 dimensions, stored in pgvector | `providers/` |
| Retrieval | Vector and full-text results joined by Reciprocal Rank Fusion, through one permission filter | `services/search.py`, `retrieve.py` |
| Context | Short documents whole; from long ones the best passages and matching rows | `services/reading.py`, `row_filter.py` |
| Generation | One call that must mark sentences with `[S1]`-style sources | `services/answer.py`, `prompts/` |
| Validation | Removes text that its source does not support; completes lists | `services/citations.py`, `grounding.py`, `table_answers.py` |
| Abstention | Says "not found" and shows the closest documents | `services/answer.py` |

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Reasons for each choice:
[docs/DECISIONS.md](docs/DECISIONS.md).

## Project structure

```text
askdesk/
├── apps/
│   ├── api/                  Backend (FastAPI)
│   │   ├── app/
│   │   │   ├── api/          HTTP endpoints, one file per area
│   │   │   ├── services/     Logic: search, answers, checks, accounts
│   │   │   ├── ingest/       Parsing, OCR, chunking, personal data check
│   │   │   ├── providers/    AI and embedding clients, fakes for tests
│   │   │   ├── prompts/      Prompt files with version numbers
│   │   │   ├── models/       Database tables
│   │   │   ├── tasks/        Celery jobs
│   │   │   └── evals/        Evaluation runner
│   │   ├── migrations/       Alembic migrations
│   │   └── tests/            API tests
│   └── web/                  Frontend (React)
│       ├── src/              Pages, chat, documents, components
│       └── e2e/              Playwright tests
├── demo_docs/                Fictional college documents for the demo
├── docs/                     Architecture, decisions, security, runbook
├── evals/                    Public evaluation questions and reports
├── infra/                    Deployment scripts
├── tests/fixtures/           Sample files for tests
├── docker-compose.yml        Development
└── docker-compose.prod.yml   Production
```

## Run it locally

### With Docker (recommended)

You need Docker, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com).

```sh
git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
uv run --directory apps/api python scripts/make_env.py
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

# Backend: creates apps/api/.venv and installs the locked packages
cd apps/api
uv sync
uv run python -m alembic upgrade head
uv run python -m uvicorn app.main:create_app --factory --port 8000

# Worker, in a second terminal in apps/api (on Windows add --pool=solo)
uv run python -m celery -A app.worker.celery_app worker --loglevel=INFO

# Frontend, in a third terminal
cd apps/web
npm ci
npm run dev
```

### Tests

```sh
docker compose exec api python -m pytest
docker compose exec web npm test
```

The tests use fake AI, embedding and email providers, so they need no API key.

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

## Evaluation

### Hand-scored questions on one academic calendar

| Evaluation | Score |
|---|---|
| Academic-calendar benchmark | 17/20 (85%) |
| Targeted regression evaluation | 5/6 (83.3%) |

These are two separate evaluations, scored by the author on one specific academic-calendar
document. They are small and are not a general accuracy figure for AskDesk or for RAG. The
questions that failed in the benchmark led to fixes, and the full benchmark has not been
scored again since. The document is not published here.

### Results of the automatic evaluations

| What | Result | Source |
|---|---|---|
| Demo retrieval, 109 questions (88 scored) | hit@5 100%, MRR 0.954 | [report](evals/reports/demo-retrieval-9f-demo-retrieval.md) |
| Demo answers, gpt-oss-120b (Groq), test split | 88.9% correct, 9 questions | [report](evals/reports/demo-answer-8b-test-new-v4-120b.md) |
| Demo answers, small local model qwen2.5:3b, dev split | 55.1% correct, 69 questions | [report](evals/reports/demo-answer-9g-after2-v4.md) |

These ran on the fictional demo documents with earlier versions of the pipeline. There are
no real users yet.

The latest full run of the API tests had 2,871 passed, 0 failed and 40 skipped. See
[docs/STATUS.md](docs/STATUS.md).

## Security

Argon2id password hashes, rotating refresh tokens, two-factor sign-in, CSRF protection, a
Content Security Policy, rate limits, and a role test that covers every endpoint. A security
workflow runs gitleaks, Bandit, pip-audit, npm audit, Semgrep and Trivy. Details:
[docs/SECURITY.md](docs/SECURITY.md).

## Limitations

- Quality depends on the document, on what the search finds and on how complex the question is.
  Poor scans and unusual table layouts are the hardest.
- The same question can get a differently worded answer. Python completes lists, but it cannot
  yet restore a missing field in a comparison.
- Small local models give clearly weaker answers than the Groq models.
- Groq's free tier has request and token limits, so heavy use can pause answers.
- Labels such as "Tentative" are found only when they are printed in brackets.
- The app is not publicly deployed yet.

## Future improvements

- Deploy the public demo.
- Score the full benchmark again, and add documents from more colleges.
- Check comparisons for missing fields, as lists are checked today.
- Show table questions as tables in the answer.

## Credits

Built by [shaikazaz](https://github.com/shaikazaz) with AI-assisted development (Claude Code),
reviewed and directed by the author. Licence: [MIT](LICENSE).
