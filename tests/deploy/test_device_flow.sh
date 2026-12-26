#!/usr/bin/env bash
# Deploys the cloud image with --device and checks that the enrolled login delivers
# telemetry to the dashboard over TLS, and that no one else can write to the broker.
# medtech-device-os CI covers the same path from the real device image.
# Uses its own Compose project, but needs the stack's names, ports and device-access/ free.
set -euo pipefail
cd "$(dirname "$0")/../.."
export CLOUD_IMAGE="${1:?usage: test_device_flow.sh <image>}"
export COMPOSE_PROJECT_NAME=cloud-device-test
[[ ! -e device-access ]] || { echo "device-access/ exists; move it away first" >&2; exit 1; }
# shellcheck disable=SC2329  # called by the trap
cleanup() {
  status=$?
  [[ $status -eq 0 ]] || docker compose logs --tail=30 mqtt api || true
  docker compose down -v
  rm -rf device-access
}
trap cleanup EXIT

sql() { docker compose exec -T postgres psql -U medtech -d telemetry -Atc "$1"; }
fail() { echo "FAIL: $1" >&2; exit 1; }

version="$(jq -r '.tag | ltrimstr("v")' "contracts/contract-pin.json")"
reading() { jq -c --arg p "$1" --arg v "$version" '.patient_id = $p | .version = $v' "$(python3 scripts/contract_files.py examples/vitals/vitals.example.json)"; }

scripts/deploy.sh --device

# shellcheck disable=SC1091
source device-access/device/cloud.env
image="$(docker compose config --format json | jq -r .services.mqtt.image)"
# device_pub <password> <ca file> <message>
device_pub() {
  docker run --rm --network host -v "$PWD/device-access/device:/access:ro" "$image" \
    mosquitto_pub -h 127.0.0.1 -p "$CLOUD_PORT" --cafile "$2" \
    -u "$CLOUD_USERNAME" -P "$1" -q 1 -t medtech/vitals/latest -m "$3"
}

if device_pub wrong /access/ca.crt "$(reading wrong-password)"; then fail "a wrong password was accepted"; fi
echo "ok: wrong password refused"
if device_pub "$CLOUD_PASSWORD" /etc/ssl/cert.pem "$(reading wrong-ca)"; then fail "the certificate is not checked"; fi
echo "ok: a client that does not trust the certificate cannot connect"
if (exec 3<> /dev/tcp/127.0.0.1/1883) 2> /dev/null; then fail "the unencrypted listener is reachable from the host"; fi
echo "ok: the unencrypted listener is not published"
if docker compose exec -T mqtt mosquitto_pub -q 1 -t medtech/vitals/latest -m "$(reading anonymous)"; then
  fail "an anonymous client could connect"
fi
# The broker accepts and drops a denied publish, so prove it by what is stored below.
api_password="$(sed -n 's/^MQTT_PASSWORD=//p' device-access/api.env)"
docker compose exec -T mqtt mosquitto_pub -u medtech-api -P "$api_password" -q 1 -t medtech/vitals/latest -m "$(reading api)"

device_pub "$CLOUD_PASSWORD" /access/ca.crt "$(reading device)"
for _ in $(seq 1 15); do
  [[ "$(sql "SELECT count(*) FROM vitals")" != 0 ]] && break
  sleep 1
done
stored="$(sql "SELECT string_agg(patient_id, ',') FROM vitals")"
[[ "$stored" == device ]] || fail "expected only the device's reading, stored: '${stored}'"
echo "ok: the device's reading is stored; anonymous clients and the API cannot write"

docker run --rm --network host -v "$PWD/device-access/device:/access:ro" "$image" \
  mosquitto_pub -h 127.0.0.1 -p "$CLOUD_PORT" --cafile /access/ca.crt -u "$CLOUD_USERNAME" -P "$CLOUD_PASSWORD" \
  -q 1 -t medtech/alarms/events -m "$(jq -c . "$(python3 scripts/contract_files.py examples/alarms/alarm-event.example.json)")"
for _ in $(seq 1 15); do
  [[ "$(sql "SELECT count(*) FROM alarm_events")" == 1 ]] && break
  sleep 1
done
[[ "$(sql "SELECT event FROM alarm_events")" == ACKNOWLEDGED ]] || fail "the device's alarm event is not stored"
echo "ok: the device's alarm event is stored"

served="$(docker compose exec -T dashboard wget -qO- http://localhost/api/v1/vitals/latest)"
[[ "$served" == *'"device"'* ]] || fail "dashboard serves: ${served}"
echo "ok: the reading is served through the dashboard"

# After a broker restart the device can be back before the API. Freeze the API so that it is.
docker compose pause api
docker compose restart mqtt
for _ in $(seq 1 15); do
  device_pub "$CLOUD_PASSWORD" /access/ca.crt "$(reading backlog)" && break
  sleep 1
done
docker compose unpause api
for _ in $(seq 1 60); do
  [[ "$(sql "SELECT count(*) FROM vitals WHERE patient_id = 'backlog'")" == 1 ]] && break
  sleep 1
done
[[ "$(sql "SELECT count(*) FROM vitals WHERE patient_id = 'backlog'")" == 1 ]] || fail "a reading sent before the API was back is lost"
echo "ok: a reading sent before the API reconnects is stored"
