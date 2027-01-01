# Codebase guide

Where everything is, and why it is there. Start here when you open the project for the first time.

## The folders

```text
askdesk/
├── frontend/          React + TypeScript web app, its unit tests and browser tests
├── backend/           FastAPI app, Celery worker, backend tests, Python packages
│   └── app/services/rag/   the whole RAG pipeline
├── database/          Alembic migrations and the demo documents used as seed data
├── evaluation/        Question sets, evaluation scripts and reports
├── infrastructure/    Server deployment, Caddy, extra CA certificates
├── tests/fixtures/    Sample PDF and DOCX files for the backend tests
├── notebooks/         One notebook that walks through the pipeline (see "Known gaps")
├── docs/              All documentation
├── .github/           CI, security scans, Dependabot
├── .vscode/           Editor settings and tasks
├── docker-compose.yml       Development
└── docker-compose.prod.yml  Production
```

`private/` exists only on the owner's laptop. Git ignores it.

## Which guide to read

| I want to ... | Read |
|---|---|
| see the parts and how they talk to each other | [ARCHITECTURE.md](ARCHITECTURE.md) |
| change a screen | [FRONTEND_GUIDE.md](FRONTEND_GUIDE.md) |
| change or add an endpoint | [BACKEND_GUIDE.md](BACKEND_GUIDE.md) |
| understand how an answer is made | [RAG_PIPELINE.md](RAG_PIPELINE.md) |
| change a table, or see what Redis keeps | [DATABASE.md](DATABASE.md) |
| measure answer quality | [EVALUATION.md](EVALUATION.md) |
| start the project | [LOCAL_SETUP.md](LOCAL_SETUP.md) |
| fix a problem | [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |
| put it on a server | [RUNBOOK.md](RUNBOOK.md) |
| know why something was decided | [DECISIONS.md](DECISIONS.md) |

## Entry points

| What starts | File |
|---|---|
| API | `backend/app/main.py`, `create_app()` |
| Background worker | `backend/app/worker.py`, `celery_app` |
| Web app | `frontend/src/main.tsx`, then `frontend/src/App.tsx` |
| Migrations | `backend/alembic.ini`, `database/migrations/env.py` |
| First college and demo data | `backend/app/seed.py`, `backend/app/seed_demo.py` |
| Evaluation | `evaluation/scripts/run.py` |

## Rules for new files

1. Frontend code goes to `frontend/`, Python app code to `backend/app/`. They share only
   `backend/openapi.json`: the frontend's API types are generated from it.
2. Everything between "a file was uploaded" and "a checked answer" belongs to
   `backend/app/services/rag/`.
3. Models, sessions and queries stay in the backend. `database/` holds migrations and seed files,
   never a second copy of a model.
4. `evaluation/` may import the backend. The backend app never imports `evaluation/`.
5. A new migration goes to `database/migrations/versions/`.

## Choices that differ from a textbook layout

- **Dockerfiles stay in `backend/` and `frontend/`.** Each one is built from its own folder, and
  Dependabot looks for them there. Both compose files stay at the root.
- **Embedding clients are in `backend/app/providers/`**, beside the AI clients. They share the same
  interface file, factory and test fakes.
- **Browser tests are in `frontend/e2e/`.** They test the whole system, but they need the
  frontend's `node_modules`.
- **`backend/tests/` is one flat folder.** Each file name says what it tests.
- **The tests of the evaluation scripts are in `backend/tests/`**, because they use its fixtures.
- **There is no `storage/` folder.** Uploads live in the Docker volume `uploads`.

## Old and new paths

The folders were reorganised on 2026-12-29 (decision D110). Older entries in `DECISIONS.md`,
`STATUS.md`, the handbook and the reviews keep the paths of their time.

| Before | Now |
|---|---|
| `apps/api` | `backend` |
| `apps/web` | `frontend` |
| `apps/api/migrations` | `database/migrations` |
| `apps/api/app/db` | `backend/app/database` |
| `apps/api/app/ingest` | `backend/app/services/rag/` (`extraction`, `preprocessing`, `chunking`) |
| `apps/api/app/prompts` | `backend/app/services/rag/prompts` |
| `apps/api/app/services/answer.py`, `search.py`, ... | `backend/app/services/rag/<stage>/` |
| `apps/api/app/services/sessions.py`, `permissions.py`, ... | `backend/app/services/authentication/` |
| `apps/api/app/services/storage.py`, `publishing.py`, ... | `backend/app/services/documents/` |
| `apps/api/app/evals` (`python -m app.evals.run`) | `evaluation/scripts` (`python -m evaluation.scripts.run`) |
| `evals/*.jsonl` | `evaluation/datasets/` |
| `demo_docs` | `database/seeds/demo_docs` |
| `infra/deploy`, `docs/deploy` | `infrastructure/deployment` |
| `infra/certs` | `infrastructure/certs` |

`git log --follow <file>` shows the history of a moved file.

## Known gaps

- `notebooks/askdesk_pipeline.ipynb` was written before the pipeline was simplified (D100). Its
  paths are updated, but cells 17, 18 and 21 import modules that no longer exist
  (`plan`, `meaning`, `record_check`).
- Screens for escalations, verified answers, glossary and insights were removed (D101). Their
  endpoints and tests remain.
