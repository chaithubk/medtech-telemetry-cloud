"""Producer payloads from the vitals contract and edge-analytics must be accepted."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from api.models.mqtt_payload import PredictionPayload, VitalPayload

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


class TestPredictionShape:
    def test_edge_prediction_accepted(self):
        example = _load("prediction.example.json")
        pred = PredictionPayload(**example)
        assert pred.timestamp == example["timestamp_ms"]
        assert pred.risk_level == "MODERATE"
        assert pred.model_dump()["timestamp"] == example["timestamp_ms"]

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
