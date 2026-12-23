# Release and deploy

Releases are cut in GitHub. Deployment is to the machine you run it on; there is no remote host yet.

## Release

Run the [Release workflow](https://github.com/chaithubk/medtech-telemetry-cloud/actions/workflows/release.yml) from `main` with a version such as `2.0.0`. It builds the image, deploys it on the runner, checks that a reading survives a redeploy and a restore and that telemetry arrives from the platform stack, and only then publishes:

- `ghcr.io/chaithubk/medtech-telemetry-cloud:v2.0.0` and `:latest`
- the `v2.0.0` tag and GitHub release, with the pinned contract version in the notes

A contract MAJOR change needs a service MAJOR bump (ADR 0003).

GitHub may create the package as private on the first release. If `scripts/deploy.sh` cannot pull the image, make the package public in its settings or run `docker login ghcr.io`.

## Deploy

Needs Docker Compose 2.24.4 or later.

```bash
git fetch --tags
git checkout v2.0.0
scripts/deploy.sh
```

The script pulls the image, stops the API, writes `backups/telemetry-<time>-before-<version>.dump`, starts the stack and waits until `/health` reports `healthy` through the dashboard. Readings sent while the API is stopped are not stored.

- It uses the same containers and volumes as `docker compose up` in the same folder, so existing data is kept.
- PostgreSQL, InfluxDB and Redis listen on `127.0.0.1` only. The dashboard, API and MQTT broker stay reachable from the network, and the broker is anonymous: use a trusted network.
- To use another database password, set `POSTGRES_PASSWORD` in `.env` before the first start. PostgreSQL keeps the password of an existing volume.
- Backups are not deleted automatically.

To try a local build: `docker build -t medtech-telemetry-cloud:dev -f Dockerfile.api . && CLOUD_IMAGE=medtech-telemetry-cloud:dev scripts/deploy.sh`

## Next to the platform stack

On its own, the cloud stack has a separate broker and receives nothing from medtech-platform. To store and show the platform's vitals and predictions on the same machine:

```bash
(cd ../medtech-platform && docker compose up -d)
scripts/deploy.sh --platform
```

The API then reads the platform's broker on port 1883 of this machine, and the cloud's own broker moves to `127.0.0.1:11883`. Pass `--platform` on every deploy: without it the API goes back to its own broker, and port 1883 clashes with the platform.

To check the flow, compare the patient and values on http://localhost:3000 (cloud) and http://localhost:8080 (bedside). The timestamps in http://localhost:8000/api/v1/vitals/latest and http://localhost:8000/api/v1/predictions/latest advance about every 10 seconds.

## Roll back

An older version cannot write to a schema that a newer one upgraded, so restore the backup made before the upgrade. Readings stored since then are lost.

```bash
scripts/restore.sh backups/telemetry-<time>-before-v2.1.0.dump
git checkout v2.0.0
scripts/deploy.sh   # add --platform if you deployed with it
```

If the schema did not change between the two versions, skip the restore.
