# AskDesk Status

## Current
Prompt 2 (foundation): done. Human checks passed (2026-12-16). CI green: https://github.com/shaikazaz/askdesk/actions/runs/49648711787
- [x] 2.1 API skeleton: settings, JSON logs, request IDs, error format, /health
- [x] 2.2 Database: 14 tables, pgvector HNSW + GIN, migration 0001 (tests run in the api container)
- [x] 2.3 Test setup: test DB, rollback per test, FakeLLM/FakeEmbedder/FakeEmailSender, production guard
- [x] 2.4 Web skeleton: Vite + React + TS + Tailwind, /api proxy, Vitest
- [x] 2.5 Dev Docker Compose: postgres, redis, mailpit, api, worker, web (about 410 MB in total)
- [x] 2.6 Local .env made by `apps/api/scripts/make_env.py` (done early: the database needs its password)
- [x] 2.7 `python -m app.export_openapi` writes apps/api/openapi.json; role-matrix test started
- [x] 2.8 GitHub Actions CI: ruff, pytest (postgres + redis), Vitest, web build

## Done
- Prompt 1: CLAUDE.md, SPEC, DECISIONS, folders, .gitignore, .gitattributes, .env.example.
- Computer check passed: Docker, uv, Node, Ollama (bge-m3 gives 1024 numbers, qwen2.5:3b answers), gh logged in, ports 5432/6379/5173/8000/8025 free.
- Private GitHub repo created: https://github.com/shaikazaz/askdesk

## Known issues
- Windows Smart App Control blocks SQLAlchemy's compiled files on the laptop: run API tests in Docker (`docker compose run --rm api python -m pytest`).
- AVG HTTPS scanning: Docker builds need `infra/certs/*.crt` (see infra/certs/README.md).
- One Vitest run failed once right after `npm install` (not reproducible in 6 reruns or in CI).

## Next
- Prompt 3.
