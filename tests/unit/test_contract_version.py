"""ADR 0003 version rule on vitals ingest, plus the shared vectors."""

import json
from pathlib import Path

import pytest

from api.contract_compat import check_version
from api.contract_pin import pin_path, pin_version, vitals_pin_version
from api.services.mqtt_client import MQTTClient

VECTORS = json.loads((Path(__file__).parent.parent / "vectors" / "version-compat.json").read_text())


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: repr(c["payload"]))
def test_version_vectors(case):
    assert check_version(case["payload"], VECTORS["pin"]) == case["outcome"]


def test_pin_comes_from_the_vendored_pin():
    pin = json.loads(pin_path().read_text())
    assert vitals_pin_version() == pin["pins"]["vitals"]["tag"].lstrip("v")
    assert pin_version("alarms") == pin["pins"]["alarms"]["tag"].lstrip("v")


def test_missing_pin_stops_startup(monkeypatch, tmp_path):
    monkeypatch.setattr("api.contract_pin.PIN_CANDIDATES", (tmp_path / "none.json",))
    with pytest.raises(FileNotFoundError):
        vitals_pin_version()


@pytest.mark.parametrize(
    "version, accepted",
    [
        ("3.0.0", True),
        ("3.7.1", True),
        ("2.9.0", False),
        ("4.0.0", False),
        (None, False),
        ("3.0", False),
    ],
)
def test_ingest_version_rule(version, accepted):
    client = MQTTClient()
    assert client._version_accepted({"version": version}, "Vital", "3.0.0") is accepted
    assert client.version_rejections == (0 if accepted else 1)


@pytest.mark.asyncio
async def test_rejected_vital_is_not_persisted():
    from unittest.mock import patch

    client = MQTTClient()
    with patch("api.models.mqtt_payload.VitalPayload") as model:
        await client._handle_vital({"version": "2.9.0", "timestamp": 1, "hr": 70})
    model.assert_not_called()
