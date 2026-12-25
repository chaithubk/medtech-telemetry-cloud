# Dashboard and device integration

Moved from the root README.

## Web Dashboard

```
Visit: http://localhost:3000

Displays:
- Real-time vital readings (updates via WebSocket) with the patient, sample time and age
- Latest sepsis risk prediction for that patient
- Alarm history from the device, each event marked "not stored yet" until it is in PostgreSQL
- Broker and database state
- Historical trend charts
- Summary statistics
```

Readings older than 30 s are greyed out and marked stale, and the risk is hidden. The age is based on the server clock, so a wrong browser clock does not hide old data.

The alarm history is a record, not an alarm display: the device raises alarms and they are acknowledged on its bedside screen.

### Live Changing Demo Data

Use the bundled simulator publisher to continuously send changing vitals.

```bash
# Continuous stream (Ctrl+C to stop)
bash scripts/publish_live_vitals.sh

# Example: send 30 messages, one every second
COUNT=30 INTERVAL=1 SOURCE=demo bash scripts/publish_live_vitals.sh
```

Optional environment variables:

- `HOST` (default: `localhost`)
- `PORT` (default: `1883`)
- `TOPIC` (default: `medtech/vitals/latest`)
- `INTERVAL` in seconds (default: `1`)
- `SOURCE` (default: `live-sim`)
- `COUNT` (default: `0`, meaning continuous)

## Integration with Devices

### The device image (medtech-device-os)

Deploy with `scripts/deploy.sh --device` and connect the device once: [release and deploy](release-and-deploy.md#with-a-device-qemu-on-the-same-machine).

### Publish by hand from any host

Works with the development stack and a plain deploy, whose broker is anonymous.

```bash
# Publish a vital reading
mosquitto_pub -h <cloud-ip> -p 1883 \
  -t medtech/vitals/latest \
  -m '{"timestamp":1712973600000,"hr":92,"bp_sys":135,"bp_dia":85,"o2_sat":98,"temperature":37.2,"quality":95,"source":"device-001"}'

# Publish a prediction
mosquitto_pub -h <cloud-ip> -p 1883 \
  -t medtech/predictions/sepsis \
  -m '{"timestamp":1712973600000,"risk_score":45,"risk_level":"LOW","confidence":0.75,"model_latency_ms":87.5}'
```

### From another Docker Compose project

Set the MQTT broker host to the cloud IP and publish to the topics above; vitals and predictions sync automatically.

