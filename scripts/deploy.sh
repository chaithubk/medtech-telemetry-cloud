#!/usr/bin/env bash
# Deploy a released version on this machine: back up PostgreSQL, start the
# released image, check that it receives and stores telemetry.
#
#   git checkout v2.0.0 && scripts/deploy.sh [--platform | --device]
#
# --platform reads vitals and predictions from a medtech-platform stack running on
# this machine instead of the cloud's own broker.
# --device takes them from one medtech-device-os device (QEMU on this machine), over
# TLS with a login. The two cannot be combined: each topic has a single writer.
#
# The dashboard and the service config come from the checkout, so the checkout
# must be the release tag. CLOUD_IMAGE=<image> deploys another image from any
# checkout, without pulling it.
set -euo pipefail
cd "$(dirname "$0")/.."

files=(-f docker-compose.yml -f docker-compose.deploy.yml)
case "${1:-}" in
  "") ;;
  --platform) files+=(-f docker-compose.platform.yml) ;;
  --device) files+=(-f docker-compose.device.yml) ;;
  *) echo "usage: scripts/deploy.sh [--platform | --device]" >&2; exit 2 ;;
esac

if [[ -n "${CLOUD_IMAGE:-}" ]]; then
  version="${CLOUD_IMAGE##*:}"
  pull=false
else
  version="$(git describe --tags --exact-match --match 'v[0-9]*' 2>/dev/null)" || {
    echo "Check out a release tag first, for example: git checkout v2.0.0" >&2
    exit 1
  }
  git diff --quiet HEAD || {
    echo "Tracked files differ from ${version}; commit or stash them first." >&2
    exit 1
  }
  CLOUD_IMAGE="ghcr.io/chaithubk/medtech-telemetry-cloud:${version}"
  pull=true
fi
export CLOUD_IMAGE

scripts/create-env.sh

compose() { docker compose "${files[@]}" "$@"; }

if [[ "$pull" == true ]]; then
  compose pull api
fi

if [[ "${1:-}" == --device && ! -d device-access ]]; then
  scripts/create-device-access.sh
fi
# Written by versions before the API had a login.
if [[ "${1:-}" == --device && ! -f device-access/api.env ]]; then
  echo "device-access/ is from an older version: delete it, deploy again and reconnect the device." >&2
  exit 1
fi

# The API upgrades the schema at startup and older versions cannot write to the
# upgraded one. Stop it before the backup so that no reading lands after it.
trap 'echo "Backup failed; nothing was upgraded. Restarting the previous API." >&2; compose start api || true' ERR
compose stop api
compose up -d --wait postgres
mkdir -p backups
backup="backups/telemetry-$(date -u +%Y%m%dT%H%M%SZ)-before-${version}.dump"
(umask 077 && compose exec -T postgres pg_dump -U medtech -d telemetry -Fc > "${backup}.partial")
mv "${backup}.partial" "$backup"
trap - ERR
echo "Backup: ${backup}"

# PostgreSQL keeps the password its volume was created with. Before 3.0.0 that was a
# published default, so set the one from .env.
compose exec -T postgres sh -c \
  'psql -qU medtech -d telemetry -v ON_ERROR_STOP=1 -v pw="$POSTGRES_PASSWORD"' \
  <<< "ALTER ROLE medtech PASSWORD :'pw'" || {
  echo "Could not set the database password. The API is stopped; fix the error and deploy again." >&2
  exit 1
}

# Recreate everything: Compose does not notice edits to mounted config files, and
# nginx keeps the old API address until it restarts.
if ! compose up -d --force-recreate --wait --wait-timeout 180; then
  compose logs --tail=50 api >&2
  echo "Deploy of ${version} failed. To go back, see docs/release-and-deploy.md." >&2
  exit 1
fi

# /health answers 200 when degraded, so read the status. Ask through the dashboard
# to cover the proxy too.
for _ in $(seq 1 30); do
  health="$(compose exec -T dashboard wget -qO- http://localhost/health || true)"
  if [[ "$health" == *'"status":"healthy"'* ]]; then
    echo "Deployed ${version}: http://localhost:3000"
    exit 0
  fi
  sleep 2
done
echo "Deploy of ${version} is not healthy: ${health:-no answer}" >&2
echo "To go back, see docs/release-and-deploy.md." >&2
exit 1
