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


### Example Payload — Alarm events

```json
{
  "version": "3.1.0",
  "writer_session_id": "edge-7c1e",
  "sequence": 7,
  "timestamp_ms": 1766600040000,
  "event": "ACKNOWLEDGED",
  "alarm_id": "a-0001",
  "condition": "SEPSIS_RISK_HIGH",
  "priority": "MEDIUM",
  "patient_id": "demo-sepsis-001",
  "ack_id": "k-0001",
  "actor_id": "user-01",
  "reason": null
}
```

## Contract version rule (ADR 0003)

MQTT vitals and alarm events are checked against the pinned contract version before validation
(`api/services/mqtt_client.py`, helper `api/contract_compat.py`, copied unchanged from
`medtech-telemetry-contract/helpers/python/`; shared vectors in `tests/vectors/`):

| Payload `version` vs pin | Outcome |
|---|---|
| same MAJOR, MINOR <= pin | accepted |
| same MAJOR, newer MINOR | accepted, rate-limited warning; unknown fields ignored by the model |
| other MAJOR, missing, or not strict `M.N.P` | dropped, nothing written, rate-limited error, `version_rejections` counter |

The pin is read from `contracts/contract-pin.json` in the image (the same
`tests/fixtures/contracts/contract-pin.json` copied at build) or `CONTRACT_PIN`; a missing
or malformed pin stops startup. Build the image with `--build-arg CONTRACT_VERSION=<pin>` to
set the `org.medtech.contract.version` label. Predictions are not yet checked: edge emits its
predictions pin (2.2.0) while the vendored predictions fixtures here are 3.0.0.
