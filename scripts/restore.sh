#!/usr/bin/env bash
# Replace the telemetry database with a backup made by scripts/deploy.sh.
# Leaves the API stopped; run scripts/deploy.sh from the older release tag next.
#
#   scripts/restore.sh backups/<file>.dump
set -euo pipefail
backup="$(realpath "${1:?usage: scripts/restore.sh backups/<file>.dump}")"
cd "$(dirname "$0")/.."

docker compose stop api
docker compose exec -T postgres pg_restore -U medtech -d telemetry \
  --clean --if-exists --single-transaction --exit-on-error < "$backup"
echo "Restored ${backup}. The API is stopped."
