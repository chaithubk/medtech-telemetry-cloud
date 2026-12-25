# Monitoring and end-to-end check

Moved from the root README.

## Monitoring

```bash
# Tail API logs
docker compose logs -f api

# Tail all service logs
docker compose logs -f

# Watch live MQTT traffic
docker exec telemetry-mqtt mosquitto_sub -t "medtech/#" -v

# Query PostgreSQL
docker exec telemetry-postgres \
  psql -U medtech -d telemetry -c "SELECT * FROM vitals ORDER BY id DESC LIMIT 5;"

# Query InfluxDB health
curl http://localhost:8086/health

# Check Redis
docker exec telemetry-redis redis-cli ping

# Check all container status
docker compose ps
```

## Storage and database upgrades

- Readings and alarm events reach the dashboard first and are then written to PostgreSQL in order. If PostgreSQL is down, up to 20,000 readings wait in memory and are written when it returns. `storage_backlog` in `/health` shows how many are waiting; a restart of the API loses them.
- Alarm events go to `alarm_events`, which is append-only: PostgreSQL refuses to change or delete a row. An event is stored once per `writer_session_id` and `sequence`. A gap in `sequence` within a session means an event was lost.
- A database from before 3.0.0 keeps its `alerts` table. Nothing reads or writes it any more; query it with SQL or drop it.
- `config/init.sql` only runs on a new volume. The API upgrades an older database at startup with `api/services/schema_upgrade.sql`. `scripts/deploy.sh` backs up first, because an older API version cannot write to the upgraded schema ([release and deploy](release-and-deploy.md)).

## Verify End-to-End

```bash
# 1. Start services
scripts/create-env.sh
docker compose up -d --build

# 2. Wait for healthy status
docker compose ps

# 3. Health check
curl http://localhost:8000/health

# 4. Push a test vital via MQTT
mosquitto_pub -h localhost -p 1883 \
  -t medtech/vitals/latest \
  -m '{"timestamp":1712973600000,"hr":72,"bp_sys":118,"bp_dia":76,"o2_sat":99,"temperature":36.8,"quality":97,"source":"test"}'

# 5. Confirm it was stored
curl http://localhost:8000/api/v1/vitals/latest

# 6. Push a test prediction
mosquitto_pub -h localhost -p 1883 \
  -t medtech/predictions/sepsis \
  -m '{"timestamp":1712973600001,"risk_score":20,"risk_level":"LOW","confidence":0.90,"model_latency_ms":55}'

# 7. Confirm prediction and check analytics
curl http://localhost:8000/api/v1/predictions/latest
curl "http://localhost:8000/api/v1/analytics/summary?hours=1"

# 8. View the dashboard
curl http://localhost:3000

# 9. Stop services
docker compose down
```

