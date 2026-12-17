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
| Python code (apps/api: app, scripts), medium and high severity | Bandit 1.9.4 | same |
| Python packages in `uv.lock` (production packages) | pip-audit 2.10.1 | same |
| Web packages in `package-lock.json` (production packages), high and critical | npm audit | same |
| Code patterns (Python, TypeScript, React, secrets), ERROR level | Semgrep OSS 1.189.0, `--metrics=off` | same |
| Dependencies and secrets in files; Dockerfile misconfigurations, HIGH/CRITICAL | Trivy 0.77.0 (fs, config) | same |
| The built api and web images, HIGH/CRITICAL | Trivy 0.77.0 (image) | weekly and by hand only (builds images, slow) |
| IDOR, CSRF, XSS, SQL injection, prompt injection, permission filter canaries | pytest, Vitest, Playwright | every CI run (SPEC I1, D1) |
| Security headers and CSP (zero violations with the CSP enforced) | pytest, Playwright | every CI run (SPEC I2) |

Workflow: `.github/workflows/security.yml` (all scanners in one job; each step runs even if
an earlier one failed, so one log shows everything). Docker Compose files are not a Trivy
config type; the compose rules are tested in `apps/api/tests/test_compose.py`.
Every GitHub Action is pinned to a full commit SHA (`apps/api/tests/test_ci_files.py`).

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
| gitleaks | `generic-api-key` in `apps/api/tests/test_production_guard.py:26` (commit a6853836) | Test data: base64 of the readable string "test-only-key-not-the-dev-key-!!", used to prove production accepts a real-looking key. Not a real secret; nothing to rotate. | 2027-06-30 |
| gitleaks | `generic-api-key` in `apps/api/tests/test_two_factor.py:82` (commit a6853836) | Test data: base64 of "real-looking-key-for-the-test-01". Not a real secret. | 2027-06-30 |

Allowlist files: `.gitleaksignore` (fingerprints), `.trivyignore.yaml` (id + paths +
statement + expiry). `test_ci_files.py` refuses unscoped entries.

## CI minutes (private repo, free plan)
Before Prompt 9B every push ran the API (2.6 min), web (0.7 min) and E2E (18.9 min) jobs:
about 22 job-minutes, even for a docs-only commit. Now: docs-only pushes run nothing; the
E2E job runs only when `apps/`, `docker-compose.yml`, a Dockerfile or a package/lock file
changes; the security scan runs only when code or dependencies change. uv and npm are
cached; the Playwright browsers come inside the pinned Playwright image.
