# MedTech Telemetry Cloud

> Educational project for learning and practising systems engineering, built on public standards with synthetic data only. Not a clinical device.

A small cloud backend that receives device vitals and sepsis predictions over MQTT, stores them, and shows them live on a web dashboard.

```mermaid
flowchart TD
    A[Devices - QEMU/Docker/Hardware] -->|MQTT publish| B[MQTT Broker - Mosquitto]

    subgraph Cloud [MQTT Cloud Backend]
        B --> C[FastAPI Server]
        C --> D[PostgreSQL - vitals, predictions, alarm events]
        C --> E[InfluxDB - time-series trends]
        C --> F[Redis - WebSocket session store]
        C -->|WebSocket broadcast| G[Web Dashboard - HTML/JS]
    end
```

## Quick start

Needs Docker with Compose.

```bash
scripts/create-env.sh          # once: writes a random database password to .env
docker compose up --build      # add -d to run in the background
```

| Service | Address |
|---|---|
| Dashboard | http://localhost:3000 |
| API and docs | http://localhost:8000, http://localhost:8000/docs |
| MQTT (TCP / WebSocket) | localhost:1883 / localhost:9001 |
| InfluxDB, PostgreSQL, Redis | localhost:8086, 5432, 6379 |

## MQTT topics

| Topic | Direction | Description |
|-------|-----------|-------------|
| `medtech/vitals/latest` | Device → Cloud | Current vital readings |
| `medtech/predictions/sepsis` | Device → Cloud | Sepsis risk predictions |
| `medtech/alarms/events` | Device → Cloud | Alarm history: raised, cleared, acknowledged, ended |

Example payloads are in [docs/payloads.md](docs/payloads.md).

## Tests

```bash
pytest tests/unit/ tests/acceptance/ --cov=api     # no services needed
pytest tests/integration/ -m integration           # needs Postgres and Mosquitto
```

## More documentation

| Topic | Where |
|---|---|
| Features and technology stack | [docs/overview.md](docs/overview.md) |
| MQTT payload examples | [docs/payloads.md](docs/payloads.md) |
| REST API endpoints | [docs/api.md](docs/api.md) |
| Dashboard, demo data and device integration | [docs/dashboard-and-devices.md](docs/dashboard-and-devices.md) |
| All test suites | [docs/testing.md](docs/testing.md) |
| Monitoring and end-to-end check | [docs/operations.md](docs/operations.md) |
| Release, local deploy and rollback | [docs/release-and-deploy.md](docs/release-and-deploy.md) |
| Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |

## License

Apache-2.0. See [LICENSE](LICENSE).
