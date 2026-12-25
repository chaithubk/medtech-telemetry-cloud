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

GET  /api/v1/alerts                       - List alerts (?limit=20&acknowledged=false)
POST /api/v1/alerts/{id}/acknowledge      - Acknowledge an alert

WS   /api/v1/stream                       - Real-time WebSocket stream
```

Readings are ingested over MQTT only (`medtech/vitals/latest`, `medtech/predictions/sepsis`, `medtech/alarms/events`). To send test readings, run `scripts/publish_live_vitals.sh`.

Full interactive docs: **http://localhost:8000/docs**

