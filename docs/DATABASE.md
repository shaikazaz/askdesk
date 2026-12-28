# Database and Redis

PostgreSQL keeps everything that must not be lost. Redis keeps counters and the job queue.

## Where the code is

| What | Where |
|---|---|
| Tables (SQLAlchemy models) | `backend/app/models/` |
| Base class, engine, session | `backend/app/database/base.py`, `session.py` |
| Migrations (Alembic) | `database/migrations/versions/` |
| Alembic settings | `backend/alembic.ini`, `database/migrations/env.py` |
| Demo documents | `database/seeds/demo_docs/` |
| Seed programs | `backend/app/seed.py`, `seed_demo.py`, `seed_glossary.py` |

The models exist once, in the backend. `database/` has no copy of them.

## PostgreSQL

PostgreSQL 16 with the pgvector extension. The address comes from `DATABASE_URL`. The app connects
asynchronously with asyncpg.

`create_app()` makes one engine with a small pool. Each request gets its own session through `SessionDep`.
Queries stand in the services. There is no repository layer.

### Tables

| Table | Holds | Model file |
|---|---|---|
| `workspaces`, `feature_flags` | one row per college, and its switches | `workspace.py` |
| `users`, `user_sessions`, `refresh_tokens`, `backup_codes`, `email_tokens` | accounts and logins | `user.py` |
| `documents` | one row per version of a document | `document.py` |
| `chunks` | searchable pieces: text, page, vector, word index | `document.py` |
| `conversations`, `messages`, `feedback` | chats, answers with their sources, thumbs | `chat.py` |
| `escalations`, `review_batches` | questions to a coordinator, answer reviews | `chat.py` |
| `verified_answers`, `verified_answer_sources` | answers approved by staff | `verified.py` |
| `search_terms`, `glossary_terms` | words for spelling, abbreviations | `search.py` |
| `audit_logs` | who did what | `audit.py` |

```mermaid
erDiagram
  workspaces ||--o{ users : has
  workspaces ||--o{ documents : has
  documents ||--o{ chunks : "is cut into"
  documents |o--o{ documents : amends
  users ||--o{ conversations : starts
  conversations ||--o{ messages : contains
  messages ||--o{ feedback : gets
  users ||--o{ user_sessions : "logs in with"
  verified_answers ||--o{ verified_answer_sources : cites
  documents ||--o{ verified_answer_sources : "is cited by"
```

Rules the database keeps itself:

- almost every table has a `workspace_id`, so colleges stay apart;
- versions of one document share `version_group_id`, and only one of them can be published;
- the same file cannot be uploaded twice in one college;
- deleting a document deletes its chunks.

Search uses two indexes on `chunks`: HNSW for the vectors and GIN for the words.

### Migrations

`backend/alembic.ini` points to `database/migrations`. In Docker that folder is mounted at
`/database/migrations`, so the same relative path works in both places.

```sh
docker compose exec api alembic current     # which version the database has
docker compose exec api alembic history     # all migrations
docker compose exec api alembic upgrade head
```

The API runs `upgrade head` each time its container starts.

To change a table:

1. change the model in `backend/app/models/`;
2. copy the style of the newest file in `database/migrations/versions/` and give it the next number;
3. run `docker compose run --rm api python -m pytest tests/test_migrations.py`. It builds a database from the
   migrations and compares it with the models.

Only add columns and tables where possible: a rollback of the app does not roll the database back.

### First data

```sh
docker compose exec api sh -c "python -m app.seed --demo-only && python -m app.seed_demo"
```

This creates the demo college and loads the 13 fictional documents. Running it again doubles nothing. For your own
college, see [LOCAL_SETUP.md](LOCAL_SETUP.md#create-your-own-college).

## Redis

Redis 7. The address comes from `REDIS_URL`. The API keeps one client on `app.state.redis`.

| Use | Lifetime | Code in `backend/app/` |
|---|---|---|
| Job queue for Celery | until the job is done | `worker.py` |
| Requests per minute | the length of the window | `core/ratelimit.py` |
| Requests, emails and AI calls per day | 2 days | `core/ratelimit.py`, `services/ask_limits.py` |
| Lock after failed logins | set by `LOCKOUT_MINUTES` | `core/ratelimit.py` |
| Used two-factor logins | a few minutes | `api/auth.py` |
| Calls per AI model, and models that are paused | up to 2 days | `services/rag/generation/model_budget.py` |
| Starts of one document job | 1 day | `tasks/ingest.py` |

**Redis is not an answer cache.** AskDesk does not cache answers, search results or embeddings in Redis. Similar
questions can reuse an approved answer, but that one is in PostgreSQL.

Keys expire alone. A successful login or a password reset also deletes the login locks. Emails are stored as hashes
in the keys. Redis writes an append-only file, so counters and jobs survive a restart, and it never throws keys away
when it is full.

## Backups

There is no automatic backup yet. Database dumps are ignored by Git: they contain personal data.
