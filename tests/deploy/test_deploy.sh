#!/usr/bin/env bash
# Deploys an image twice on a clean stack and checks that data survives and that
# the backup restores. Uses its own Compose project and deletes its volumes, but
# needs the stack's container names and ports free.
set -euo pipefail
cd "$(dirname "$0")/../.."
export CLOUD_IMAGE="${1:?usage: test_deploy.sh <image>}"
export COMPOSE_PROJECT_NAME=cloud-deploy-test
trap 'docker compose down -v' EXIT

sql() { docker compose exec -T postgres psql -U medtech -d telemetry -Atc "$1"; }
expect() {
  [[ "$2" == "$3" ]] || { echo "FAIL: $1: expected '$3', got '$2'" >&2; exit 1; }
  echo "ok: $1"
}

# The API drops a payload whose version does not match the pinned contract MAJOR.
fixtures=tests/fixtures/contracts
reading="$(jq -c --slurpfile pin "$fixtures/contract-pin.json" \
  '.patient_id = "deploy-test" | .version = ($pin[0].pins.vitals.tag | ltrimstr("v"))' \
  "$fixtures/vitals.example.json")"

scripts/deploy.sh
expect "stylesheet type" "$(curl -fsS -o /dev/null -w '%{content_type}' http://127.0.0.1:3000/static/style.css)" text/css
docker compose exec -T mqtt mosquitto_pub -t medtech/vitals/latest -m "$reading"
for _ in $(seq 1 15); do
  [[ "$(sql "SELECT count(*) FROM vitals")" == 1 ]] && break
  sleep 1
done
expect "reading stored" "$(sql "SELECT count(*) FROM vitals WHERE patient_id = 'deploy-test'")" 1

# A volume from before 3.0.0 has the old default password.
sql "ALTER ROLE medtech PASSWORD 'medtech123'" > /dev/null
scripts/deploy.sh
expect "reading survives a redeploy with the old password" "$(sql "SELECT count(*) FROM vitals")" 1
if docker compose exec -T -e PGPASSWORD=medtech123 postgres psql -h postgres -U medtech -d telemetry -c "SELECT 1" > /dev/null 2>&1; then
  echo "FAIL: the old default password still works" >&2
  exit 1
fi
echo "ok: the old default password is refused"

backup="$(find backups -name '*.dump' | sort | tail -1)"
sql "TRUNCATE vitals CASCADE" > /dev/null
scripts/restore.sh "$backup"
expect "reading restored from the backup" "$(sql "SELECT count(*) FROM vitals")" 1
