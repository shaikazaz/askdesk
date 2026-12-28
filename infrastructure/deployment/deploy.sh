#!/usr/bin/env bash
# Deploy one version tag on the server (SPEC J4). Run from the repo folder on the server:
#   infrastructure/deployment/deploy.sh v1.0.0
# Steps: check out the tag, build the images on the server, start the data services, run the
# database migrations, start the app, check /health. If the new version is not healthy, the
# previous version (from .deployed-version) is started again: infrastructure/deployment/rollback.sh.
set -euo pipefail
cd "$(dirname "$0")/../.."

TAG="${1:?usage: infrastructure/deployment/deploy.sh <version tag, e.g. v1.0.0>}"
COMPOSE=(docker compose -f docker-compose.prod.yml)

[[ -f .env ]] || { echo "No .env here: create it first (docs/RUNBOOK.md, step 3)." >&2; exit 1; }
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "The checkout has local changes: deploy only tagged, committed code." >&2
  exit 1
fi

PREVIOUS="$(cat .deployed-version 2>/dev/null || true)"
git fetch --tags --quiet
git -c advice.detachedHead=false checkout --quiet "refs/tags/${TAG}"
export ASKDESK_VERSION="${TAG}"

echo "Building ${TAG} ..."
"${COMPOSE[@]}" build api web

echo "Starting the data services ..."
"${COMPOSE[@]}" up -d --wait postgres redis
"${COMPOSE[@]}" up -d ollama

echo "Database migrations ..."
"${COMPOSE[@]}" run --rm --no-deps api alembic upgrade head

echo "Starting ${TAG} ..."
if "${COMPOSE[@]}" up -d --wait --wait-timeout 300 api worker web \
  && "${COMPOSE[@]}" exec -T web wget -q -O /dev/null http://api:8000/health; then
  echo "${TAG}" > .deployed-version
  echo "Deployed ${TAG} (before: ${PREVIOUS:-none})."
else
  echo "${TAG} is not healthy." >&2
  "${COMPOSE[@]}" logs --no-color --tail 80 api worker web >&2 || true
  if [[ -n "${PREVIOUS}" ]]; then
    echo "Going back to ${PREVIOUS} ..." >&2
    infrastructure/deployment/rollback.sh "${PREVIOUS}"
  fi
  exit 1
fi
