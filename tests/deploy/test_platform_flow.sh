#!/usr/bin/env bash
# Runs the medtech-platform stack and the cloud image side by side and checks that
# the platform's own vitals and predictions reach the cloud database and dashboard.
# Uses its own Compose projects, but needs both stacks' names and ports free.
set -euo pipefail
usage="usage: test_platform_flow.sh <image> <platform docker-compose.yml>"
export CLOUD_IMAGE="${1:?$usage}"
platform_file="$(realpath "${2:?$usage}")"
cd "$(dirname "$0")/../.."
export COMPOSE_PROJECT_NAME=cloud-flow-test

platform() { docker compose -p platform-flow-test -f "$platform_file" "$@"; }
sql() { docker compose exec -T postgres psql -U medtech -d telemetry -Atc "$1"; }
# shellcheck disable=SC2329  # called by the trap
cleanup() {
  status=$?
  if [[ $status -ne 0 ]]; then
    platform logs --tail=30 || true
    docker compose logs --tail=30 api || true
  fi
  docker compose down -v
  platform down -v
}
trap cleanup EXIT

platform up -d
scripts/deploy.sh --platform

# A prediction that matches a stored reading went publisher -> edge -> cloud.
scored="SELECT count(*) FROM predictions p JOIN vitals v
  ON v.timestamp = p.vitals_timestamp AND v.patient_id = p.patient_id"
for _ in $(seq 1 60); do
  readings="$(sql "SELECT count(*) FROM vitals")"
  matches="$(sql "$scored")"
  if (( readings >= 2 && matches >= 1 )); then
    echo "ok: ${readings} readings stored, ${matches} with their prediction"
    for path in vitals predictions; do
      docker compose exec -T dashboard wget -qO- "http://localhost/api/v1/${path}/latest"
      echo
    done
    echo "ok: both are served through the dashboard"
    exit 0
  fi
  sleep 2
done
echo "FAIL: ${readings} readings, ${matches} with their prediction after 2 minutes" >&2
exit 1
