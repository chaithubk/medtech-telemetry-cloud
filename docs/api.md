# REST API

Moved from the root README.

## REST API Endpoints

```
GET  /health                              - API, broker and database state (200 with status "degraded" when one is down)

GET  /api/v1/vitals                       - Recent vitals (?limit=10&hours=24)
GET  /api/v1/vitals/latest                - Most recent vital reading
GET  /api/v1/vitals/{id}                  - Vital by ID

GET  /api/v1/predictions                  - Recent predictions (?limit=10&hours=24)
GET  /api/v1/predictions/latest           - Most recent prediction

GET  /api/v1/analytics/summary            - Aggregated stats (?hours=24)
GET  /api/v1/analytics/trends             - Time-series trend (?metric=hr&hours=24)
                                            metric: hr | bp_sys | bp_dia | o2_sat | temperature

GET  /api/v1/alarms/events                - Alarm history, newest first (?limit=20&before_id=120)

WS   /api/v1/stream                       - Real-time WebSocket stream
```

Readings are ingested over MQTT only (`medtech/vitals/latest`, `medtech/predictions/sepsis`, `medtech/alarms/events`). To send test readings, run `scripts/publish_live_vitals.sh`.

Full interactive docs: **http://localhost:8000/docs**


## Changed in 3.0.0

The cloud no longer raises or acknowledges anything; the device owns its alarms.

| Removed | Use instead |
|---|---|
| `GET /api/v1/alerts` | `GET /api/v1/alarms/events` |
| `POST /api/v1/alerts/{id}/acknowledge` | Acknowledge on the bedside screen; the event appears in the history |
| `alert` messages on `/api/v1/stream` | `alarm_event` messages |
| `ALERT_RISK_THRESHOLD`, `ALERT_RISK_MEDIUM_THRESHOLD` | Alarm limits are configured on the device |
| CORS headers for any website | Open the dashboard, or put your page behind the same host name as the API |
| Default database password | `POSTGRES_PASSWORD` in `.env`, see [upgrading](release-and-deploy.md#upgrade-from-2x) |

`/api/v1/stream` refuses a browser page served from another host name. Programs that send no `Origin` header are not affected.
