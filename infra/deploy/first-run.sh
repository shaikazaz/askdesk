#!/usr/bin/env bash
# Once, after the first deploy (docs/RUNBOOK.md, step 6): the embedding model and the
# public demo workspace with its fictional documents. Safe to run again (nothing doubles).
set -euo pipefail
cd "$(dirname "$0")/../.."
COMPOSE=(docker compose -f docker-compose.prod.yml)
export ASKDESK_VERSION="$(cat .deployed-version)"

echo "Downloading the embedding model (bge-m3, about 1.2 GB) ..."
"${COMPOSE[@]}" exec -T ollama ollama pull bge-m3

echo "Creating the demo workspace and loading the demo documents ..."
"${COMPOSE[@]}" exec -T api sh -c "python -m app.seed --demo-only && python -m app.seed_demo"
"${COMPOSE[@]}" exec -T api python scripts/smoke_demo.py
