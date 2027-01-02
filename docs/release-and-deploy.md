# Release and deploy

Releases are cut in GitHub. Deployment is to the machine you run it on; there is no remote host yet.

## Release

Run the [Release workflow](https://github.com/chaithubk/medtech-telemetry-cloud/actions/workflows/release.yml) from `main` with a version such as `2.0.0`. It builds the image, deploys it on the runner, checks that a reading survives a redeploy and a restore and that telemetry arrives from the platform stack and from an enrolled device, and only then publishes:

- `ghcr.io/chaithubk/medtech-telemetry-cloud:v2.0.0` and `:latest`
- the `v2.0.0` tag and GitHub release, with the pinned contract version in the notes
- `medtech-telemetry-cloud-v2.0.0.spdx.json` on the release: an SPDX 2.2 list of every package in the image, with the image digest, for audit tools and scanners
- `medtech-telemetry-cloud-v2.0.0.packages.txt` on the release: the same list for people

If the SBOM cannot be written, `:latest` does not move and no release is created. CI writes one on every pull request too (**Deploy test**, artifact `sbom`).

CI then checks the SBOM for known vulnerabilities with Grype (`.github/actions/scan-sbom`), including
the Debian packages that pip-audit does not see. A release does the same for the published image.
The fixes to make are listed on the **Summary** page of the run, and in the artifact `vulnerability-report`
of a release. It reports only and blocks nothing. To change that, see `vulnerability-report` in `release.yml`.

A contract MAJOR change needs a service MAJOR bump (ADR 0003).

GitHub may create the package as private on the first release. If `scripts/deploy.sh` cannot pull the image, make the package public in its settings or run `docker login ghcr.io`.

## Deploy

Needs Docker Compose 2.24.4 or later.

```bash
git fetch --tags
git checkout v2.0.0
scripts/deploy.sh
```

The script pulls the image, stops the API, writes `backups/telemetry-<time>-before-<version>.dump`, starts the stack and waits until `/health` reports `healthy` through the dashboard. The broker keeps readings sent while the API is stopped and delivers them when it is back (1,000 messages, 10,000 with `--device`).

- It uses the same containers and volumes as `docker compose up` in the same folder, so existing data is kept.
- PostgreSQL, InfluxDB and Redis listen on `127.0.0.1` only. The dashboard, API and MQTT broker stay reachable from the network, and the broker is anonymous: use a trusted network.
- The database password is `POSTGRES_PASSWORD` in `.env`. The script creates a random one if there is none, and gives it to an existing database too. To change it, edit `.env` and deploy again.
- Backups are not deleted automatically.

To try a local build: `docker build -t medtech-telemetry-cloud:dev -f Dockerfile.api . && CLOUD_IMAGE=medtech-telemetry-cloud:dev scripts/deploy.sh`

## Upgrade from 2.x

3.0.0 has no default database password. What to do depends on how you start the stack:

| You use | What to do |
|---|---|
| `scripts/deploy.sh` | Nothing. It writes a random password to `.env` and changes the existing database to it, after the backup |
| `scripts/deploy.sh` with your own `POSTGRES_PASSWORD` in `.env` | Nothing. Your password stays |
| `docker compose up` with existing data | Run the commands below once |
| `docker compose up` on a new checkout | Run `scripts/create-env.sh` once |
| The API without Compose | Set `POSTGRES_PASSWORD` or `DATABASE_URL`; the API does not start without one |

```bash
scripts/create-env.sh
docker compose up -d --wait postgres
docker compose exec -T postgres sh -c 'psql -U medtech -d telemetry -v pw="$POSTGRES_PASSWORD"' \
  <<< "ALTER ROLE medtech PASSWORD :'pw'"
docker compose up -d --build
```

Other programs that log in to PostgreSQL with the old password need the new one from `.env`. Keep `.env` when you roll back: 2.x reads the same file.

## Next to the platform stack

On its own, the cloud stack has a separate broker and receives nothing from medtech-platform. To store and show the platform's vitals and predictions on the same machine:

```bash
(cd ../medtech-platform && docker compose up -d)
scripts/deploy.sh --platform
```

The API then reads the platform's broker on port 1883 of this machine, and the cloud's own broker moves to `127.0.0.1:11883`. Pass `--platform` on every deploy: without it the API goes back to its own broker, and port 1883 clashes with the platform.

To check the flow, compare the patient and values on http://localhost:3000 (cloud) and http://localhost:8080 (bedside). The timestamps in http://localhost:8000/api/v1/vitals/latest and http://localhost:8000/api/v1/predictions/latest advance about every 10 seconds.

## With a device (QEMU on the same machine)

To store and show what a medtech-device-os device measures and predicts:

```bash
scripts/deploy.sh --device
# in medtech-device-os, with the image running in QEMU:
bash scripts/connect-cloud.sh ../medtech-telemetry-cloud/device-access/device
```

```
QEMU guest: device broker -> medtech-cloud-bridge ==TLS, login==> 127.0.0.1:8883 cloud broker -> API -> dashboard
```

The first deploy creates `device-access/`: the broker's certificate and key, the API's login, and `device-access/device/` with the login and certificate for the device. Git ignores the folder; treat it as a secret.

- **One source at a time.** `--device` and `--platform` cannot be combined, and there is one device login, so each topic keeps a single writer. Switching modes keeps the stored readings.
- **Only the device can write**, and only `medtech/vitals/latest`, `medtech/predictions/sepsis` and `medtech/alarms/events`. The API reads over the Compose network with its own login, and anonymous clients are refused. Port 1883 is not published, so `scripts/publish_live_vitals.sh` does not work in this mode.
- **Port 8883 listens on 127.0.0.1**, which a QEMU guest reaches as `10.0.2.2`. A device on the network needs another address in the certificate and the port mapping.
- **Outages.** Readings taken while the cloud is down wait on the device and arrive when it returns. If the device is back before the API, the broker holds them.
- **To replace the login or the certificate** (valid for 825 days), delete `device-access/`, deploy again and run `connect-cloud.sh` again.

To check the flow, compare the patient and values on http://localhost:3000 (cloud) and http://localhost:8080 (bedside dashboard on the device).

## Roll back

An older version cannot write to a schema that a newer one upgraded, so restore the backup made before the upgrade. Readings stored since then are lost.

```bash
scripts/restore.sh backups/telemetry-<time>-before-v2.1.0.dump
git checkout v2.0.0
scripts/deploy.sh   # add --platform or --device if you deployed with it
```

If the schema did not change between the two versions, skip the restore.
