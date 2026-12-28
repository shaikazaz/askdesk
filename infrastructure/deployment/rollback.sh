#!/usr/bin/env bash
# Start an earlier version again (SPEC J4). Usage: infrastructure/deployment/rollback.sh v1.0.0
# The images of every deployed tag stay on the server (askdesk-api:<tag>, askdesk-web:<tag>),
# so a rollback starts in seconds; a missing image is built again from the tag.
# The database is NOT rolled back: migrations only add (columns, tables), so the older
# code still runs on the newer schema. If a release ever removes something, its notes say
# so and the rollback needs a restore from backup instead (docs/RUNBOOK.md).
set -euo pipefail
cd "$(dirname "$0")/../.."

TAG="${1:?usage: infrastructure/deployment/rollback.sh <earlier version tag>}"
COMPOSE=(docker compose -f docker-compose.prod.yml)

git fetch --tags --quiet
git -c advice.detachedHead=false checkout --quiet "refs/tags/${TAG}"
export ASKDESK_VERSION="${TAG}"

if ! docker image inspect "askdesk-api:${TAG}" "askdesk-web:${TAG}" >/dev/null 2>&1; then
  echo "Images for ${TAG} are not here: building them ..."
  "${COMPOSE[@]}" build api web
fi
"${COMPOSE[@]}" up -d --wait --wait-timeout 300 api worker web
"${COMPOSE[@]}" exec -T web wget -q -O /dev/null http://api:8000/health
echo "${TAG}" > .deployed-version
echo "Running ${TAG} again."
