# AskDesk Status

## Current
Prompt 3 (accounts and access, SPEC A1–A9): done. Waiting for the Prompt 3 human checks.
- [x] 3.1 Seed command (`python -m app.seed`): pilot workspace + admin + public demo workspace (A1)
- [x] 3.2 Email through Celery + SMTP (Mailpit now, Gmail later) (A2, A5)
- [x] 3.3 Signup at /w/{slug}/auth/signup + email verification (A2)
- [x] 3.4 Login, refresh rotation with reuse detection, logout, GET /me (A3)
- [x] 3.5 Double-submit CSRF middleware (A4)
- [x] 3.6 Password reset, logs out every session (A5)
- [x] 3.7 Redis rate limits and 15-minute lockout (A6)
- [x] 3.8 Roles and role changes, last admin protected (A7)
- [x] 3.9 Guest demo sessions, 2 hours, per-IP limit (A8)
- [x] 3.10 Audit log + GET /admin/audit-logs (A9)
- [x] 3.11 IDOR tests and the full role matrix (A1, A7)
- [x] Seeded (2026-12-16): workspace `cse` (CSE Department, sign-up domain @srmap.edu.in), admin = owner's personal email, demo workspace `demo`
- [x] Live check: signup → email in Mailpit (sent by the Celery worker) → verify → login; test account removed afterwards
- [x] 293 API tests pass in Docker; CI green

## Prompt 2 (foundation): done. Human checks passed (2026-12-16).
- 2.1 API skeleton · 2.2 Database (14 tables, migration 0001) · 2.3 Test setup with fakes · 2.4 Web skeleton
- 2.5 Dev Docker Compose · 2.6 Local .env script · 2.7 OpenAPI export + role matrix · 2.8 GitHub Actions CI

## Done
- Prompt 1: CLAUDE.md, SPEC, DECISIONS, folders, .gitignore, .gitattributes, .env.example.
- Computer check passed: Docker, uv, Node, Ollama (bge-m3 gives 1024 numbers, qwen2.5:3b answers), gh logged in, ports 5432/6379/5173/8000/8025 free.
- Private GitHub repo created: https://github.com/shaikazaz/askdesk

## Known issues
- Client IP comes from the direct connection. Behind the Vite proxy (dev) and Caddy (prod) every visitor looks like one IP, so per-IP limits are shared. Fix with the trusted proxy header in SPEC J1, before going live.
- Web pages for /verify-email and /reset-password do not exist yet (SPEC K1). The links in emails point there.
- Two refreshes at the same moment with the same refresh token (for example two tabs) count as reuse and log the user out. A short grace period can be added if this happens in practice.
- `users.failed_login_count` and `users.locked_until` are unused: the lockout lives in Redis so it also covers emails with no account.
- Guest user rows are not cleaned up yet (retention job, SPEC I4).
- Windows Smart App Control blocks SQLAlchemy's compiled files on the laptop: run API tests in Docker (`docker compose run --rm api python -m pytest`).
- AVG HTTPS scanning: Docker builds need `infra/certs/*.crt` (see infra/certs/README.md).
- One Vitest run failed once right after `npm install` (not reproducible in 6 reruns or in CI).

## Next
- Finish the Prompt 3 human checks, then Prompt 4.
