# MQTT payload examples

Moved from the root README. The payload format itself is owned by the telemetry contract repo.

### Example Payload — Vitals

```json
{
  "timestamp": 1712973600000,
  "hr": 92,
  "bp_sys": 135,
  "bp_dia": 85,
  "o2_sat": 98,
  "temperature": 37.2,
  "quality": 95,
  "source": "device-001"
}
```

### Example Payload — Predictions

```json
{
  "timestamp": 1712973600000,
  "risk_score": 45,
  "risk_level": "LOW",
  "confidence": 0.75,
  "model_latency_ms": 87.5
}
```

