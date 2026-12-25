"""Producer payloads from the vitals contract and edge-analytics must be accepted."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from api.models.mqtt_payload import AlarmEventPayload, PredictionPayload, VitalPayload

CONTRACTS = Path(__file__).parent.parent / "fixtures" / "contracts"


def _load(name: str) -> dict:
    return json.loads((CONTRACTS / name).read_text())


class TestVitalsContract:
    def test_contract_example_accepted(self):
        example = _load("vitals.example.json")
        vital = VitalPayload(**example)
        assert vital.quality == example["quality"]
        assert vital.patient_id == example["patient_id"]
        assert vital.timestamp == example["timestamp"]

    def test_legacy_integer_quality_rejected(self):
        payload = {**_load("vitals.example.json"), "quality": 95}
        with pytest.raises(ValidationError):
            VitalPayload(**payload)

    def test_unknown_quality_rejected(self):
        payload = {**_load("vitals.example.json"), "quality": "excellent"}
        with pytest.raises(ValidationError):
            VitalPayload(**payload)


class TestPredictionContract:
    def test_contract_example_accepted(self):
        example = _load("prediction.example.json")
        pred = PredictionPayload(**example)
        assert pred.timestamp == example["timestamp_ms"]
        assert pred.risk_level == example["risk_level"]
        assert pred.version == example["version"]
        assert pred.model_dump()["timestamp"] == example["timestamp_ms"]

    def test_model_covers_every_contract_property(self):
        schema = _load("predictions.schema.json")
        names = set()
        for name, field in PredictionPayload.model_fields.items():
            names.add(name)
            alias = field.validation_alias
            names.update(getattr(alias, "choices", []) or [])
        assert set(schema["properties"]) <= names

    def test_pre_contract_payload_without_version_accepted(self):
        payload = _load("prediction.example.json")
        payload.pop("version")
        assert PredictionPayload(**payload).version is None

    def test_legacy_timestamp_field_accepted(self):
        payload = _load("prediction.example.json")
        payload["timestamp"] = payload.pop("timestamp_ms")
        assert PredictionPayload(**payload).timestamp == payload["timestamp"]

    def test_medium_tier_rejected(self):
        payload = {**_load("prediction.example.json"), "risk_level": "MEDIUM"}
        with pytest.raises(ValidationError):
            PredictionPayload(**payload)

    @pytest.mark.parametrize("level", ["LOW", "MODERATE", "HIGH"])
    def test_edge_tiers_accepted(self, level):
        payload = {**_load("prediction.example.json"), "risk_level": level}
        assert PredictionPayload(**payload).risk_level == level


def _alarm_event(event: str) -> dict:
    """A valid event of each kind, derived from the contract's ACKNOWLEDGED example."""
    payload = {**_load("alarm-event.example.json"), "event": event}
    if event == "ACK_REJECTED":
        return {**payload, "condition": None, "priority": None, "reason": "UNKNOWN_ALARM"}
    if event != "ACKNOWLEDGED":
        payload.update(ack_id=None, actor_id=None)
    return payload


class TestAlarmEventContract:
    schema = _load("alarm-event.schema.json")

    def test_contract_example_is_kept_whole(self):
        example = _load("alarm-event.example.json")
        assert AlarmEventPayload(**example).model_dump() == example

    @pytest.mark.parametrize("event", schema["properties"]["event"]["enum"])
    def test_every_contract_event_is_accepted(self, event):
        assert AlarmEventPayload(**_alarm_event(event)).event == event

    @pytest.mark.parametrize("field", schema["required"])
    def test_every_required_field_is_required(self, field):
        payload = _load("alarm-event.example.json")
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
