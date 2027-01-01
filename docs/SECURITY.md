# AskDesk security

## Reporting a problem
Found a security or privacy problem? Please don't open a public issue and don't test it on
real users' data. Email the project owner (the admin contact on the AskDesk login page)
with what you found, how to see it, and what it could expose. You get an answer within
7 days. Please give us 30 days to fix it before you talk about it.

## What is checked, and when
| What | Tool | When |
|------|------|------|
| Secrets in the whole Git history | gitleaks 8.30.1 (redacted output) | every push that changes code or dependencies; weekly; by hand |
| Python code (backend: app, scripts), medium and high severity | Bandit 1.9.4 | same |
| Python packages in `uv.lock` (production packages) | pip-audit 2.10.1 | same |
| Web packages in `package-lock.json` (production packages), high and critical | npm audit | same |
| Code patterns (Python, TypeScript, React, secrets), ERROR level | Semgrep OSS 1.189.0, `--metrics=off` | same |
| Dependencies and secrets in files; Dockerfile misconfigurations, HIGH/CRITICAL | Trivy 0.77.0 (fs, config) | same |
| The built api and web images, HIGH/CRITICAL | Trivy 0.77.0 (image) | weekly and by hand only (builds images, slow) |
| IDOR, CSRF, XSS, SQL injection, prompt injection, permission filter canaries | pytest, Vitest, Playwright | every CI run (SPEC I1, D1) |
| Security headers and CSP (zero violations with the CSP enforced) | pytest, Playwright | every CI run (SPEC I2) |

Workflow: `.github/workflows/security.yml` (all scanners in one job; each step runs even if
an earlier one failed, so one log shows everything). Docker Compose files are not a Trivy
config type; the compose rules are tested in `backend/tests/test_compose.py`.
Every GitHub Action is pinned to a full commit SHA (`backend/tests/test_ci_files.py`).

## Secrets policy
- Real secrets live only in `.env` files on the machine that needs them (the laptop, the
  server). `.env` is in `.gitignore`; `.env.example` holds placeholders only.
- Never in code, tests, docs, commits, logs, chat or screenshots. Test data uses obviously
  fake values (and the tests blank any real third-party key: `tests/conftest.py`).
- Logs mask passwords, codes, tokens, secrets, device ids and personal data patterns
  (`app/core/logging.py`).
- If a secret is ever committed: rotate it first (a new key at the provider), then remove
  it from the code. Git history is not rewritten; the old finding is allowlisted by its exact
  fingerprint only after rotation.
- The app refuses to start in production with fake providers, the dev 2FA key or a short
  JWT secret.

## Accepted findings
Each entry names the exact finding, why it is accepted, and when it is looked at again.
Never a whole rule.

| Tool | Finding | Why accepted | Review by |
|------|---------|--------------|-----------|
| gitleaks | `generic-api-key` in `backend/tests/test_production_guard.py:26` (commit a6853836) | Test data: base64 of the readable string "test-only-key-not-the-dev-key-!!", used to prove production accepts a real-looking key. Not a real secret; nothing to rotate. | 2027-06-30 |
| gitleaks | `generic-api-key` in `backend/tests/test_two_factor.py:82` (commit a6853836) | Test data: base64 of "real-looking-key-for-the-test-01". Not a real secret. | 2027-06-30 |
| pip-audit | CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) in `pillow` 13.0.0 | A crash in `ImageMath` division. No fixed version exists (2027-01-02). Neither AskDesk nor its installed packages use `ImageMath`; `test_repo_hygiene.py` fails if our code starts to. The skip ends by itself in `security.yml`. Approved by the owner. | 2027-01-31 |
| Trivy config | DS-0002 "no non-root USER" in `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/e2e.Dockerfile` | Dev/test images only: the code is bind-mounted from Windows, the uploads volume is root-owned, the e2e image is Microsoft's official Playwright image. They never run on the server. The production images (Prompt 10) must run as a non-root user. Scoped in `.trivyignore.yaml` (expires 2027-01-31). | 2027-01-31 (Prompt 10) |
| Trivy image | CVE-2026-114613 and GHSA-6v7p-g79w-8964 (msgpack), CVE-2026-97687 and CVE-2026-97689 (urllib3), CVE-2025-47273 (setuptools) in `askdesk-api-dev` | All four are inside the base image's own pip (`/usr/local/lib/python3.13/site-packages/pip/_vendor`), which the app never runs: it runs from `/opt/venv`, installed by uv. Prompt 10's production image removes pip. Scoped in `.trivyignore.yaml` (expires 2027-01-31). | 2027-01-31 (Prompt 10) |
| Trivy image (scope) | npm's bundled `tar` and the Go code in the TypeScript 7 compiler in `askdesk-web-dev` | The web dev image is scanned for OS packages only: npm, node_modules and the compiler are build tools that never ship (the production web is static files); app packages are checked by npm audit. TypeScript 7.0.2 and npm 11.21.3 are the newest releases (2026-12-17). Only findings with a fix fail the scan (`--ignore-unfixed`); Debian security updates are installed when the images are built. | 2027-01-31 |
| Semgrep | `avoid-sqlalchemy-text` in `backend/scripts/e2e_setup.py` (DROP/CREATE DATABASE) | A database name can't be a bound parameter. The e2e setup only runs in the e2e test stack and only on a name matching `[a-z0-9_]+_e2e` (checked just before). Inline `nosemgrep` on those two lines only. | 2027-06-30 |

Fixed instead of accepted: Semgrep `avoid-sqlalchemy-text` in `app/services/rag/retrieval/search.py` (`SET LOCAL hnsw.ef_search` with an f-string; now `set_config(..., :value, true)` with a bound parameter).

## Scan results (first run, 2026-12-17, Security run 50008862272)
| Tool | Result |
|------|--------|
| gitleaks (114 commits) | no leaks (after the 2 test-key fingerprints above) |
| Bandit (medium+) | 0 |
| pip-audit (66 production packages) | no known vulnerabilities |
| npm audit (production, high+) | 0 vulnerabilities |
| Semgrep (115 rules, 239 files) | 3 ERROR findings: 1 fixed, 2 accepted (above) |
| Trivy fs (uv.lock, package-lock.json, secrets) | 0 |
| Trivy config (3 Dockerfiles) | DS-0002 x3: accepted for dev images (above) |
| Trivy image | weekly / by hand only (not run yet) |

Allowlist files: `.gitleaksignore` (fingerprints), `.trivyignore.yaml` (id + paths +
statement + expiry). `test_ci_files.py` refuses unscoped entries.

## CI minutes (private repo, free plan)
Before Prompt 9B every push ran the API (2.6 min), web (0.7 min) and E2E (18.9 min) jobs:
about 22 job-minutes, even for a docs-only commit. Now: docs-only pushes run nothing; the
E2E job runs only when `backend/`, `frontend/`, `database/`, `docker-compose.yml`, a Dockerfile or a package/lock file
changes; the security scan runs only when code or dependencies change. uv and npm are
cached; the Playwright browsers come inside the pinned Playwright image.
