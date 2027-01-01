#!/usr/bin/env bash
# Starts the public demo in one container: the API, then Caddy in front of it. The public port
# opens only when the API answers, so a visitor who wakes the server waits instead of seeing
# an error. If either program stops, the container stops and the host starts it again.
set -euo pipefail
python -m app.demo_server &
api=$!
trap 'kill -TERM $(jobs -p) 2>/dev/null || true' TERM INT EXIT
until (exec 3<>/dev/tcp/127.0.0.1/8000) 2>/dev/null; do
  kill -0 "$api" 2>/dev/null || { wait "$api"; exit 1; }
  sleep 0.5
done
caddy run --config /etc/caddy/Caddyfile --adapter caddyfile &
wait -n
