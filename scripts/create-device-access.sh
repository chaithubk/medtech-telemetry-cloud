#!/usr/bin/env bash
# Create the logins of the one device that sends telemetry here and of the API that
# reads it, and the broker's TLS certificate.
# scripts/deploy.sh --device runs this when device-access/ does not exist.
#
#   device-access/server.key, server.crt, passwd   used by the broker
#   device-access/api.env                          used by the API
#   device-access/device/cloud.env, ca.crt         given to the device
#
# To replace them, delete device-access/, deploy again and reconnect the device.
set -euo pipefail
cd "$(dirname "$0")/.."

out=device-access
[[ ! -e "$out" ]] || { echo "${out}/ already exists" >&2; exit 1; }
work="$(mktemp -d ./.device-access.XXXXXX)"   # 0700, and stays so after the rename
trap 'rm -rf "$work"' EXIT
mkdir "$work/device"

# The device trusts exactly this certificate. 10.0.2.2 is this host seen from a QEMU guest.
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 825 \
  -subj "/CN=medtech-telemetry-cloud" -addext "subjectAltName=IP:10.0.2.2,IP:127.0.0.1" \
  -keyout "$work/server.key" -out "$work/server.crt" 2> /dev/null
cp "$work/server.crt" "$work/device/ca.crt"

password="$(openssl rand -hex 32)"
cat > "$work/device/cloud.env" <<EOF
CLOUD_ADDRESS=10.0.2.2
CLOUD_PORT=8883
CLOUD_USERNAME=medtech-device
CLOUD_PASSWORD=${password}
EOF
api_password="$(openssl rand -hex 32)"
printf 'MQTT_USERNAME=medtech-api\nMQTT_PASSWORD=%s\n' "$api_password" > "$work/api.env"

# Hash with the broker's own tool; the plain passwords go through stdin, not arguments.
image="$(sed -n 's/^ *image: *\(eclipse-mosquitto:.*\)$/\1/p' docker-compose.yml)"
printf 'medtech-device:%s\nmedtech-api:%s\n' "$password" "$api_password" | docker run --rm -i --entrypoint sh "$image" -c \
  'umask 077; cat > /tmp/passwd && mosquitto_passwd -U /tmp/passwd && cat /tmp/passwd' > "$work/passwd"
# shellcheck disable=SC2016  # $7$ is the hash type
[[ "$(grep -c ':\$7\$' "$work/passwd")" == 2 ]] || { echo "could not hash the passwords" >&2; exit 1; }

# The broker container runs as another user, so its files are world-readable. The 0700
# parent directory keeps other users of this machine out.
chmod 644 "$work/server.key" "$work/server.crt" "$work/passwd"
chmod 600 "$work/device/cloud.env" "$work/api.env"
mv "$work" "$out"
trap - EXIT
echo "Device login: ${out}/device"
