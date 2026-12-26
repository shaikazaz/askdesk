# AskDesk

Students ask questions in their own words; AskDesk answers from the college's published
circulars and rules, and every sentence points to the document, date and page it came from.

> 30-second demo GIF: _coming with the public deploy (Prompt 10)_
>
> **Try the demo:** _link coming with the public deploy_. The demo college and its documents
> are fictional.

## What makes it different

- **Version-aware answers.** A revised rule replaces the old one only when staff publish it;
  answers never quote a replaced version, and say when a later circular changed something.
- **One AI call, checked by code.** The AI reads the best parts of the documents once and
  writes the answer; a part of the question it can't answer is named, not guessed. Python does
  the calculating.
- **Citations and numbers checked by code.** The model must cite `[S1]`-style sources; code
  drops sentences without a valid citation and sentences whose dates or numbers are not in the
  cited text, and checks shown arithmetic ("75% of 40 = 30").
- **Honest when it fails.** A question is saved before the answer starts. A used-up AI limit, a
  busy minute and a timeout each say what they are; "Try again" never stores a question twice,
  and Stop really closes the request.
- **One permission filter, tested with canaries.** Every search path goes through the same
  filter; tests plant draft, staff-only and replaced "canary" text and fail if it ever reaches
  a student.
- **Privacy by design.** Phone numbers, emails and roll numbers are masked before a question is
  stored or sent to a model; documents are checked for personal data before publishing; data
  is deleted on a schedule; students can delete their own data.
- **Four pages.** Ask, Past chats, Documents and Account. Students read any published document
  page by page; staff upload and publish in the same place.
- **Every branch, one helpdesk.** Documents say who they are for (branch, year), nothing is
  hidden, and the answer asks for the branch when the rules differ.
- **Staff accounts use two-factor sign-in**, re-confirm the password for risky actions, and
  can see and log out their devices.

## Architecture

```mermaid
flowchart LR
  S[Student / staff browser<br/>React + Vite PWA] -->|HTTPS| C[Caddy]
  C --> W[Static web app]
  C --> A[FastAPI]
  A --> P[(PostgreSQL 16<br/>pgvector + full-text)]
  A --> R[(Redis 7<br/>limits, queue)]
  A --> L{{LLM chain<br/>Ollama / Groq models}}
  A --> E{{Embeddings<br/>bge-m3 via Ollama}}
  Q[Celery worker + Beat] --> P
  Q --> R
  Q --> E
  A -.->|upload| Q
```

A question goes: mask personal data → own-record check (no model call) → follow-up rewrite →
verified answer match → hybrid search (vectors + full text) through the permission filter →
context with numbered sources → streamed answer → citation and number checks → saved.

More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (steps, tables, every API endpoint).

## Results (from files in this repository unless marked private)

| What | Result | Source |
|---|---|---|
| Pilot answers, gpt-oss-20b (Groq), prompt answer-v4 | 90.9% correct, 78.9% right page, 22 test questions | private report `pilot-answer-8b-test-v4-20b` (real college documents, not published); [docs/STATUS.md](docs/STATUS.md) |
| Pilot retrieval | hit@5 92.3%, MRR 0.784 | private data; [docs/STATUS.md](docs/STATUS.md) |
| Demo retrieval, 109 questions (88 scored) | hit@5 100%, MRR 0.954 | [evals/reports/demo-retrieval-9f-demo-retrieval.md](evals/reports/demo-retrieval-9f-demo-retrieval.md) |
| Demo answers, gpt-oss-120b (Groq), test split | 88.9% correct, 9 questions | [evals/reports/demo-answer-8b-test-new-v4-120b.md](evals/reports/demo-answer-8b-test-new-v4-120b.md) |
| Demo answers, small local model qwen2.5:3b (laptop), dev split | 55.1% correct, 69 questions | [evals/reports/demo-answer-9g-after2-v4.md](evals/reports/demo-answer-9g-after2-v4.md) |

The pilot was evaluated offline on real documents. The public demo uses fictional documents.
There are no real users yet.

Tests: about 2,800 API tests (pytest, run in Docker), 245 web unit tests (Vitest), and
Playwright journeys at phone and desktop size in Chromium and WebKit, with an axe
accessibility check. See `docs/STATUS.md` for the latest exact numbers.

## Security

Argon2id passwords, rotating refresh tokens with reuse detection, TOTP two-factor sign-in with
backup codes, re-authentication for sensitive actions, double-submit CSRF, a strict Content
Security Policy, rate limits and lockouts, a role matrix test that every endpoint must appear
in, IDOR and injection tests, and a weekly security workflow (gitleaks, Bandit, pip-audit, npm
audit, Semgrep, Trivy). Details: `docs/SECURITY.md`.

## Run it locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com).

```sh
git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
uv run --directory apps/api python scripts/make_env.py
ollama pull bge-m3 && ollama pull qwen2.5:3b
docker compose up -d --build
docker compose exec api sh -c "python -m app.seed --demo-only && python -m app.seed_demo"
```

Then open http://localhost:5173 and press **Try the demo**. Groq and Gemini are optional; set
their keys in `.env` yourself (see `.env.example`).
One question is one AI call to the first provider in `LLM_PROVIDERS` and its first model. With
`LLM_FALLBACK=true` the next models and providers are tried when it is down (see
`docs/MAINTENANCE.md`).

## Built with

Python 3.13, FastAPI, SQLAlchemy 2, Alembic, Celery, PostgreSQL 16 with pgvector, Redis 7,
React, Vite, TypeScript, TanStack Query, Tailwind CSS, Playwright, Docker Compose, Caddy.

## Credits

Built by [shaikazaz](https://github.com/shaikazaz) with AI-assisted development (Claude Code),
reviewed and directed by the author. Licence: MIT (`LICENSE`), pending the owner's approval.
