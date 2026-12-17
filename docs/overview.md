# Features and technology stack

Moved from the root README.

## Features

- **MQTT Ingestion** — Receives vitals and predictions from devices via Mosquitto
- **Time-Series Storage** — InfluxDB for trend queries
- **Relational Storage** — PostgreSQL for vitals, predictions, and alerts
- **REST API** — FastAPI with full OpenAPI docs at `/docs`
- **Real-Time Streaming** — WebSocket endpoint pushes live updates to the dashboard
- **Alert Engine** — Automatic threshold alerts stored in PostgreSQL. Thresholds in `api/services/alert_engine.py` are illustrative demo values, not NEWS2 or any clinical guideline
- **Web Dashboard** — Live visualization served by Nginx
- **Docker Compose** — Single-command startup
- **Zero Cost** — All open-source components, fully self-hosted

## Technology Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| Message Broker | Mosquitto (MQTT) | Device data ingestion |
| Time-Series DB | InfluxDB 2.7 | Vital-sign trend queries |
| Relational DB | PostgreSQL 15 | Vitals, predictions, alerts |
| Cache / Session | Redis 7 | WebSocket session store |
| API Server | Python 3.10 / FastAPI | REST + WebSocket endpoints |
| Frontend | HTML / CSS / JavaScript | Web dashboard |
| Orchestration | Docker Compose | Local deployment |

