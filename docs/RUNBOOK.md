# AskDesk runbook: deploy, update, roll back, fix

The public server runs only the **demo** workspace (fictional documents). The pilot college and
anything private never go online: the app refuses to start next to a private workspace when
`ENV=production` (9E E5).

Files: `docker-compose.prod.yml`, `backend/Dockerfile.prod`, `frontend/Dockerfile.prod`,
`infrastructure/deployment/caddy/Caddyfile` (+ `caddy-headers.snippet`), `infrastructure/deployment/` (scripts and the
production `.env` example). Tested by `backend/tests/test_prod_files.py` and by a full local
smoke run (2026-12-18): images built, migrations, demo seeded, the demo answered through Caddy
in a browser, security headers, the 1 MB / 21 MB request limits and the visitor's IP checked.

## What runs
| Service | What it does | Memory limit |
|---|---|---|
| web (Caddy) | HTTPS certificate, the web app, `/api` -> api; the only open ports (80, 443) | 256 MB |
| api | FastAPI (uvicorn), as user `askdesk` | 768 MB |
| worker | Celery worker + Beat (ingestion, emails, retention) | 1 GB |
| postgres | PostgreSQL 16 + pgvector | 1 GB |
| redis | queues, limits, budgets; append-only file | 192 MB |
| ollama | bge-m3 embeddings only (answers come from Groq) | 3 GB |

About 6.5 GB at most; a server with 8 GB or more is comfortable, 4 GB works if Ollama is the
only big one. Every image is available for normal (amd64) and ARM servers.

## Free hosting (no server, D112)
Live at https://askdesk-demo.onrender.com. A merge to `main` deploys by itself when CI is green.

The public demo in one small container on Render's free plan (`render.yaml`,
`infrastructure/deployment/render/`), with Neon (PostgreSQL), Upstash (Redis), Cloudflare
Workers AI (bge-m3) and Groq. The rest of this file is for a server of your own.

1. **Neon:** new project, region Singapore. Copy the connection string with *connection pooling
   off*.
2. **Upstash:** new Redis database. Copy the address that starts with `rediss://`.
3. **Cloudflare:** copy the account ID; make an API token with only the *Workers AI* permission.
4. **Render:** New > Blueprint > this repository. Type the five secrets there, nowhere else.

Every start runs the migrations, adds missing demo documents and writes the original files again
(`app/demo_server.py`). A merge to main is deployed when CI is green. Roll back: Render >
Events > Rollback.

- Measured on a laptop with Render's reported limits: 221 MB at most (512 MB allowed) in the
  first start; 81 seconds to wake up with 0.1 CPU.
- Render stops a free service after about 15 minutes without visitors.
- Limits for visitors are in `render.yaml`: 30 demo starts an hour per address and 50 AI calls a
  day for everybody (D113). Groq's free allowance is shared with other uses of the same key.
- No worker: no uploads and no emails. Old guest data is deleted by the API (`RETENTION_IN_API`).

## Steps only the owner can do
1. **A server** (Prompt 10 decides which; see `private/prompts/notes-for-prompt-10.md`):
   Ubuntu 24.04, 4 GB+ RAM, 30 GB+ disk, a public IP. In the provider's firewall open TCP 80,
   TCP 443 and UDP 443 to everyone, and SSH (22) only from your own IP if possible.
   Stay on the free tier; never accept an upgrade.
2. **A name:** on duckdns.org create `<name>.duckdns.org` and set it to the server's public IP.
3. **Keys you type yourself** into the server's `.env` (step 3 below): your Groq API key, a
   Gmail address with an app password (Google account -> Security -> App passwords).
   Or use Brevo instead of the app password (D79): set `EMAIL_PROVIDER=brevo`, `BREVO_API_KEY`
   and `EMAIL_FROM` (verified in Brevo) and remove the `SMTP_` lines.

## First deploy
Run these on the server (SSH), as a normal user that may use Docker.

1. Install Docker (official instructions for Ubuntu: docs.docker.com/engine/install/ubuntu),
   then `sudo usermod -aG docker $USER` and log in again. Check: `docker compose version`.
2. Get the code:
   ```bash
   git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
   ```
3. Make `.env` with fresh random secrets (never printed), then edit it:
   ```bash
   python3 backend/scripts/make_env.py --example infrastructure/deployment/env.production.example
   nano .env
   ```
   Replace every `your-...` value: `ASKDESK_DOMAIN` and `APP_BASE_URL` (your DuckDNS name),
   `GROQ_API_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`. The app refuses to start while
   a placeholder, a local address or a weak password is left, and says which one.
   `chmod 600 .env`.
4. On your laptop, tag the version to deploy and push the tag:
   ```powershell
   git tag v1.0.0
   git push origin v1.0.0
   ```
5. On the server:
   ```bash
   infrastructure/deployment/deploy.sh v1.0.0
   ```
   It builds the images on the server (10-20 minutes the first time), starts the database and
   Redis, runs the migrations, starts the app and checks `/health`.
6. Once: the embedding model and the demo workspace (safe to run again):
   ```bash
   infrastructure/deployment/first-run.sh
   ```
   It ends with `ok: the demo answered ...`.
7. Open `https://<name>.duckdns.org`, press **Try the demo**, press a Try-these button, open a
   source. Then the deferred phone checks (install to the home screen, log in, citation).

## Update to a new version
On the laptop: commit, wait for CI to be green, `git tag v1.0.1`, `git push origin v1.0.1`.
On the server: `infrastructure/deployment/deploy.sh v1.0.1`. If the new version is not healthy, the script
starts the previous one again by itself.

Migration 0018 (library) only adds columns and fills the category from the titles; the older version
still runs with it. After an update that reads PDFs better (see docs/STATUS.md), an admin presses
"Reprocess" on the published documents: students keep the old text until the new one is ready.

## Roll back by hand
```bash
cat .deployed-version            # what runs now
infrastructure/deployment/rollback.sh v1.0.0  # start an earlier tag again
```
The database is not rolled back: migrations only add columns and tables, so older code runs on
the newer schema. A release that removes something must say so in its notes; then a rollback
needs a restore from backup (Prompt 11).

## Every day / when something looks wrong
```bash
export ASKDESK_VERSION="$(cat .deployed-version)"  # else compose looks for askdesk-api:local
C="docker compose -f docker-compose.prod.yml"
$C ps                                   # all "healthy" / "Up"?
$C logs --tail 100 api worker web       # JSON logs; no question text, no emails (masked)
$C restart worker                       # stuck documents: the sweep re-queues them
$C exec api python scripts/perf_report.py --workspace demo --days 7   # answers, p50/p95
df -h                                   # disk; `docker system prune` removes old images
```
- **"Daily limit reached" / only verified answers:** the free Groq budget is used up for today
  (`DEMO_DAILY_CAP`, `GROQ_PER_MODEL_DAILY_CAP`); it resets at midnight India time.
- **A Groq model retired:** the app turns it off for the day and uses the next model in
  `GROQ_MODELS`; remove it from `.env`, then `$C up -d api worker` (docs/MAINTENANCE.md).
- **No HTTPS certificate:** ports 80 and 443 must reach the server, and the DuckDNS name must
  point to its IP. `$C logs web` shows Caddy's reason.
- **CSP:** `CSP_MODE=report-only` for the first week; reports arrive at `/api/csp-report`. If
  none are real problems, set `CSP_MODE=enforce` and `$C up -d web` (DECISIONS D29).
- **The app refuses to start:** `$C logs api` names the setting (e.g. "SMTP_USER or
  SMTP_PASSWORD is an example placeholder").

## Not yet
- Prompt 10 (needs the owner's accounts): Cloudflare Turnstile for the demo button; the first
  real deploy and rollback on the server (the scripts are syntax-checked and the stack was
  smoke-tested locally, but deploy.sh/rollback.sh themselves run only on the server).
- Prompt 11: nightly encrypted backups copied to the laptop and a tested restore; Sentry;
  UptimeRobot; an outage drill.
