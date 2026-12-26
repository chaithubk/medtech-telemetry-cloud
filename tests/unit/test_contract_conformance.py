"""Producer payloads from the vitals contract and edge-analytics must be accepted."""

import pytest
from pydantic import ValidationError

from api.models.mqtt_payload import AlarmEventPayload, PredictionPayload, VitalPayload
from scripts.contract_files import load

VITALS = "examples/vitals/vitals.example.json"
PREDICTION = "examples/predictions/predictions.example.json"
PREDICTION_SCHEMA = "schemas/predictions/predictions.schema.json"
ALARM_EVENT = "examples/alarms/alarm-event.example.json"
ALARM_EVENT_SCHEMA = "schemas/alarms/alarm-event.schema.json"


class TestVitalsContract:
    def test_contract_example_accepted(self):
        example = load(VITALS)
        vital = VitalPayload(**example)
        assert vital.quality == example["quality"]
        assert vital.patient_id == example["patient_id"]
        assert vital.timestamp == example["timestamp"]

    def test_legacy_integer_quality_rejected(self):
        payload = {**load(VITALS), "quality": 95}
        with pytest.raises(ValidationError):
            VitalPayload(**payload)

    def test_unknown_quality_rejected(self):
        payload = {**load(VITALS), "quality": "excellent"}
        with pytest.raises(ValidationError):
            VitalPayload(**payload)


class TestPredictionContract:
    def test_contract_example_accepted(self):
        example = load(PREDICTION)
        pred = PredictionPayload(**example)
        assert pred.timestamp == example["timestamp_ms"]
        assert pred.risk_level == example["risk_level"]
        assert pred.version == example["version"]
        assert pred.model_dump()["timestamp"] == example["timestamp_ms"]

    def test_model_covers_every_contract_property(self):
        schema = load(PREDICTION_SCHEMA)
        names = set()
        for name, field in PredictionPayload.model_fields.items():
            names.add(name)
            alias = field.validation_alias
            names.update(getattr(alias, "choices", []) or [])
        assert set(schema["properties"]) <= names

    def test_pre_contract_payload_without_version_accepted(self):
        payload = load(PREDICTION)
        payload.pop("version")
        assert PredictionPayload(**payload).version is None

    def test_legacy_timestamp_field_accepted(self):
        payload = load(PREDICTION)
        payload["timestamp"] = payload.pop("timestamp_ms")
        assert PredictionPayload(**payload).timestamp == payload["timestamp"]

    def test_medium_tier_rejected(self):
        payload = {**load(PREDICTION), "risk_level": "MEDIUM"}
        with pytest.raises(ValidationError):
            PredictionPayload(**payload)

    @pytest.mark.parametrize("level", ["LOW", "MODERATE", "HIGH"])
    def test_edge_tiers_accepted(self, level):
        payload = {**load(PREDICTION), "risk_level": level}
        assert PredictionPayload(**payload).risk_level == level


def _alarm_event(event: str) -> dict:
    """A valid event of each kind, derived from the contract's ACKNOWLEDGED example."""
    payload = {**load(ALARM_EVENT), "event": event}
    if event == "ACK_REJECTED":
        return {**payload, "condition": None, "priority": None, "reason": "UNKNOWN_ALARM"}
    if event != "ACKNOWLEDGED":
        payload.update(ack_id=None, actor_id=None)
    return payload


class TestAlarmEventContract:
    schema = load(ALARM_EVENT_SCHEMA)

    def test_contract_example_is_kept_whole(self):
        example = load(ALARM_EVENT)
        assert AlarmEventPayload(**example).model_dump() == example

    @pytest.mark.parametrize("event", schema["properties"]["event"]["enum"])
    def test_every_contract_event_is_accepted(self, event):
        assert AlarmEventPayload(**_alarm_event(event)).event == event

    @pytest.mark.parametrize("field", schema["required"])
    def test_every_required_field_is_required(self, field):
        payload = load(ALARM_EVENT)
        del payload[field]
        with pytest.raises(ValidationError):
            AlarmEventPayload(**payload)

    def test_a_condition_the_cloud_does_not_know_is_kept(self):
        payload = {**_alarm_event("RAISED"), "condition": "SOMETHING_NEW"}
        assert AlarmEventPayload(**payload).condition == "SOMETHING_NEW"

    @pytest.mark.parametrize(
        "event,change",
        [
            ("ACKNOWLEDGED", {"actor_id": None}),
            ("ACKNOWLEDGED", {"reason": "EXPIRED"}),
            ("ACK_REJECTED", {"reason": None}),
            ("RAISED", {"actor_id": "user-01"}),
            ("RAISED", {"priority": None}),
            ("RAISED", {"priority": "URGENT"}),
        ],
    )
    def test_fields_that_do_not_fit_the_event_are_rejected(self, event, change):
        with pytest.raises(ValidationError):
            AlarmEventPayload(**{**_alarm_event(event), **change})
