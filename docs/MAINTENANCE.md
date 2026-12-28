# Keeping AskDesk running (for years)

AskDesk is meant to stay online as a portfolio project. This page says what to check, how
often, and how to bring the demo back from nothing.

## Every month (15 minutes)

1. **CI is green.** GitHub, Actions tab: the weekly "CI" run (Monday 04:00 India time) runs
   the API and web tests, the browser tests and the "Fresh clone follows the README" job; the
   weekly "Security" run scans code, packages and images. A red run means something changed
   outside the code (a package, an image, a date): open it and fix the first error.
2. **Dependabot pull requests.** Merge the grouped minor/patch updates when CI on the pull
   request is green. A major update (a new Python, Node or Postgres version) needs a read of
   its release notes first.
3. **Groq models.** If the logs say `llm_model_off_for_today ... reason=model_gone`, Groq
   retired a model. Remove it from `GROQ_MODELS` in the server's `.env` (or add the
   replacement Groq recommends) and restart the api with the `$C` commands of
   docs/RUNBOOK.md ("Every day"): `$C up -d api worker`. Until then the
   chain skips it by itself and answers with the next model; verified answers and the demo's
   Try-these buttons never need a model.
4. **Certificates.** Caddy renews HTTPS certificates on its own. Check that the demo opens
   without a browser warning.
5. **Backups** (after Prompt 11). Check that last night's database backup exists and is not
   empty.
6. **Numbers.** `docker compose exec api python scripts/perf_report.py --workspace demo --days 30`
   prints answer times, not-found and verified shares (counts only).

## The demo's date

The demo workspace answers as if today were `DEMO_TODAY` (17 Dec 2026), the date its fictional
circulars are written around, so "is there class tomorrow?" and "upcoming holidays" stay right
forever. The banner says "Demo date: 17 Dec 2026". Colleges always use the real date (India
time). To move the demo to a new year, write new demo circulars
(`backend/scripts/make_demo_circulars.py`), change `DEMO_TODAY`, and run the demo seed again.

## Bring the demo back from zero (a new server)

Follow docs/RUNBOOK.md, "First deploy", steps 1-7, with the production files only
(`docker-compose.prod.yml`, `infrastructure/deployment/`). Never start the dev `docker-compose.yml` on a
server: it runs development servers with code reload and no HTTPS (review P-OPS2).
In short: install Docker, clone, `python3 backend/scripts/make_env.py --example
infrastructure/deployment/env.production.example`, fill in `.env` (keep `ALLOW_PRIVATE_WORKSPACES=false`),
`infrastructure/deployment/deploy.sh <tag>`, then `infrastructure/deployment/first-run.sh` (embedding model, the demo
workspace with its 13 fictional documents and 8 Try-these answers, and a check that the demo
answers).

Optional, on the laptop (dev stack): regenerate the staff-tour screenshots with
`docker compose --profile e2e run --rm --no-deps playwright npm run tour:shots`.

## If every AI provider is gone

Students still get approved verified answers (including every Try-these question), the
document catalog and "not found" with the closest documents; questions that need a model get
"AI answers are not available right now" and the Ask-a-coordinator button. Nothing breaks.
