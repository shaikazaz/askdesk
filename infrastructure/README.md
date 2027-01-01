# Infrastructure

| Path | What |
|---|---|
| `deployment/deploy.sh`, `rollback.sh`, `first-run.sh` | scripts for the server |
| `deployment/env.production.example` | the settings a server needs, with placeholders |
| `deployment/caddy/` | Caddy configuration and security headers |
| `certs/` | optional extra CA certificates for the Docker builds; ignored by Git |

Not in this folder, on purpose:

- `docker-compose.yml` (development) and `docker-compose.prod.yml` (server) are in the root folder, where
  `docker compose` looks for them.
- The Dockerfiles are in `backend/` and `frontend/`, beside the code they pack.

How to deploy: [docs/RUNBOOK.md](../docs/RUNBOOK.md). The live demo: https://askdesk-demo.onrender.com
