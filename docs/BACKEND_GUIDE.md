# Backend guide

Python 3.13 and FastAPI, in `backend/`. One application, split into modules. A second process, the
Celery worker, uses the same code for slow jobs. All paths below start at `backend/app/`.

## The parts

| Folder or file | Job |
|---|---|
| `main.py` | builds the app: settings, middleware, routers |
| `worker.py` | the Celery app and its timetable |
| `api/` | HTTP endpoints, one file per area, with their request and response models |
| `core/` | settings, passwords and tokens, rate limits, errors, logging, security headers |
| `models/` | database tables (SQLAlchemy) |
| `database/` | the base class, the engine and the session |
| `services/authentication/` | accounts, login sessions, two-factor codes, the permission filter |
| `services/documents/` | upload checks, file storage, document states, publishing, library |
| `services/rag/` | the RAG pipeline: [RAG_PIPELINE.md](RAG_PIPELINE.md) |
| `services/*.py` | the rest: mail, limits, audit log, insights, data deletion |
| `providers/` | clients for the AI, the embeddings and email, and fakes for tests |
| `tasks/` | background jobs: reading documents, email, deleting old data |
| `seed.py`, `seed_demo.py`, `retention.py`, `trace_document.py`, ... | command-line tools (`python -m app.<name>`) |

Request and response models stand in the endpoint file that uses them. There is no separate
`schemas/` folder, and no repository layer: services query the database with SQLAlchemy directly.

## How the API starts

`uvicorn app.main:create_app --factory` calls `create_app()` in `main.py`:

1. reads the settings (`core/config.py`); a missing required value stops the start;
2. refuses fake providers in production, and loads the answer prompt;
3. creates the database engine, Redis client, file storage, AI chain and embedder, and keeps them on
   `app.state`;
4. adds the error handlers and the middleware;
5. adds one router per file in `api/`.

In Docker, `alembic upgrade head` runs before the API starts.

## The way of a request

```mermaid
flowchart LR
  R[Request] --> M[Middleware<br/>real IP, security headers, request id, CSRF]
  M --> D[Dependencies<br/>session, user, role]
  D --> E[Endpoint in api/]
  E --> S[Function in services/]
  S --> DB[(PostgreSQL)]
  S --> RD[(Redis)]
  E --> J[JSON or event stream]
```

Endpoints get what they need from `api/deps.py`:

| Dependency | Gives |
|---|---|
| `SessionDep` | one database session for this request |
| `RedisDep`, `SettingsDep` | the Redis client and the settings |
| `CurrentUserDep` | the logged-in user and their college, or 401 |
| `require_roles("staff", "admin")` | the same, or 403 for other roles |
| `ReauthDep` | the same, only when the password was entered a short time ago |

## Login and permissions

- Passwords are hashed with Argon2id (`core/security.py`).
- A login gives an access token (15 minutes) and a refresh token (7 days), both in httpOnly
  cookies. A refresh token works once. An old one that is used again ends that login
  (`services/authentication/sessions.py`).
- Roles are member, staff and admin, plus demo guests. The role is read from the database on every
  request. Staff and admins need two-factor codes.
- Requests that change something need the CSRF header (`core/csrf.py`).
- **One filter decides who may read a document:** `services/authentication/permissions.py`. Search, answers,
  sources and the library use it. Never write your own `WHERE` clause for this.

## Errors

Raise `AppError(status, code, message)` from `core/errors.py`. Every error has the same form:

```json
{"error": {"code": "not_found", "message": "Glossary term not found.", "request_id": "..."}}
```

Unexpected errors are logged with their stack trace. The client gets a general message and the
request id.

## Database, Redis and background jobs

See [DATABASE.md](DATABASE.md) for the tables and for what Redis keeps.

`worker.py` runs these jobs. Celery Beat runs inside the same worker.

| Job | When | File |
|---|---|---|
| read an uploaded document | after an upload | `tasks/ingest.py` |
| send an email | when the API asks for it | `tasks/email.py` |
| find documents stuck in "processing" | every 15 minutes | `tasks/ingest.py` |
| send coordinator replies again | every hour | `tasks/email.py` |
| delete old personal data | every night, 03:00 India time | `tasks/retention.py` |
| delete old demo guests | every hour | `tasks/retention.py` |

## How to add an endpoint

`api/glossary.py` is a small complete example.

1. Put the logic in a service, for example `services/documents/my_feature.py`.
2. Add the endpoint to the file of its area in `api/`, with Pydantic models for input and output.
3. Choose the role with `require_roles(...)`, and filter every query by `workspace_id`.
4. For a new file, add its router in `main.py`.
5. Add a row to `tests/test_role_matrix.py`. That test fails for an endpoint without one.
6. Write tests, also for what must fail.
7. Write the API description again and update the frontend types:

```sh
docker compose exec api python -m app.export_openapi
cd frontend && npm run gen:api
```

A new column or table also needs a migration: [DATABASE.md](DATABASE.md#migrations).

## Tests

```sh
docker compose run --rm api python -m pytest                       # everything
docker compose run --rm api python -m pytest tests/test_search.py  # one file
```

The tests use fake AI, embedding and email providers, and their own database (its name ends with
`_test`). About 40 tests are skipped inside the container, most of them because they need files from
the repository root. They run in CI.
