# AskDesk: Autopilot Build Instructions

## Mode
I'm giving you the full build. Work through each prompt's tasks in order without stopping after every small task.
Stop and wait for me ONLY when:
- A step needs me (accounts, passwords, API keys, DNS, browser or phone checks, real people). Print "🔔 HUMAN NEEDED:" with exact steps, then wait.
- A failure you can't fix after 2 attempts.
- A decision that isn't covered by docs/SPEC.md or docs/DECISIONS.md.

## Sources of truth
docs/SPEC.md (what to build), docs/DECISIONS.md (choices already made), docs/STATUS.md (progress).

## My computer
Windows, 8 GB RAM, VS Code with Claude Code, PowerShell. Keep memory use low: no extra containers, and only one chat model loaded at a time.
Docker Desktop and Ollama run on my laptop. Containers reach Ollama at http://host.docker.internal:11434.

## Stack (all free; don't change it without asking me)
- Backend: Python 3.13, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2 (async), Alembic, uv, ruff, pytest, argon2-cffi, PyJWT
- Data: PostgreSQL 16 + pgvector (HNSW) + Postgres full-text search; Redis 7; Celery worker + Beat
- Parsing: pdfplumber, python-docx
- AI: an OpenAI-compatible LLM client with providers in the order set by LLM_PROVIDERS: Ollama (local; chat qwen2.5:3b, judge llama3.2:3b),
  Groq free tier (server), Gemini free tier (only for the public demo workspace, never for private data).
  Embeddings: bge-m3 through Ollama (1024 dimensions). Citations: [S1]..[Sn] markers, parsed and checked by our code.
  Claude can be added later through config.
- Frontend: React + Vite + TypeScript, React Router, TanStack Query, Tailwind, openapi-typescript + openapi-fetch,
  react-markdown (no raw HTML, no images), Vitest, Playwright. Works on phone and PC; installable to the home screen.
- Infra: Docker Compose, Caddy, GitHub Actions, Azure for Students VM (images built on the server), DuckDNS, Gmail SMTP, files on the server disk
- Monitoring: structlog, Sentry, UptimeRobot
- Cost rule: everything stays free. Warn me before anything could cost money.

## Quality rules
1. Every feature has tests, including negative tests. Run them and show the real output. Never claim something works without running it.
2. Tests use FakeLLM, FakeEmbedder and a fake email sender, and run offline. The app refuses fake providers when ENV=production.
3. Every retrieval path uses the one permission filter. Members and guests never see drafts, staff-only documents or replaced versions.
4. Every new endpoint goes into the role-matrix test.
5. No secrets in code, logs, commits or chat. I type real secrets into .env myself. Never print a secret on screen.
6. Make small, focused changes. Don't touch unrelated code. Never delete working code without asking.
7. Never commit anything from private/.
8. Every screen works on phone and PC; Playwright checks both sizes.
9. Fix method: reproduce, find the root cause, make the smallest fix, add a test, explain it in 2 sentences.

## After each task inside a prompt
Run the tests → if they pass, commit on main ("feat(<SPEC id>): ...") → append to docs/handbook/notes.md
(feature, why, how it works, files and functions, tests, 2 interview questions with answers) → update docs/STATUS.md.

## At the end of each prompt
REPORT: what's done, tests with the real output, known issues, and the main files I should read in VS Code.
HUMAN CHECKS: a numbered list of exact things I must verify by hand.
Then push to GitHub (git push).

## Talking to me and Windows notes
Simple English, short sentences. PowerShell commands. Hot reload uses polling. .gitattributes keeps LF line endings.
If containers can't reach Ollama, tell me to set the Windows environment variable OLLAMA_HOST=0.0.0.0, restart Ollama,
and allow it in Windows Firewall for private networks only.
