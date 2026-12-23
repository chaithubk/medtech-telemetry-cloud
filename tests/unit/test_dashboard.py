"""Behaviour of frontend/static/dashboard.js. Needs node, which GitHub's ubuntu runners provide."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).parent / "dashboard" / "run_dashboard.js"
NODE = shutil.which("node")
NOW = 1_800_000_000_000
HOUR_MS = 3_600_000

pytestmark = pytest.mark.skipif(
    NODE is None and not os.environ.get("CI"), reason="node is not installed"
)


def run(*steps, now=NOW):
    assert NODE, "node is required in CI"
    out = subprocess.run(
        [NODE, str(RUNNER), str(ROOT / "frontend" / "static" / "dashboard.js")],
        input=json.dumps({"now": now, "steps": steps}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def vital(patient="A", ts=NOW, hr=72.0):
    return {"patient_id": patient, "timestamp": ts, "hr": hr, "o2_sat": 97.0}


def prediction(patient="A", ts=NOW, level="HIGH"):
    return {
        "patient_id": patient,
        "timestamp": ts,
        "vitals_timestamp": ts,
        "risk_score": 90.0,
        "risk_level": level,
        "confidence": 0.9,
    }


def routes(latest=None, latest_prediction=None, alerts=(), mqtt="connected", **extra):
    return {
        "/api/v1/vitals/latest": latest,
        "/api/v1/predictions/latest": latest_prediction,
        "/api/v1/alerts": list(alerts),
        "/api/v1/analytics/trends": [],
        "/health": {"status": "healthy", "mqtt": mqtt, "database": "connected"},
        **extra,
    }


def message(kind, data):
    return {"message": {"type": kind, "data": data}}


def test_live_reading_shows_patient_and_sample_age():
    page = run(
        {"load": True, "routes": routes()},
        message("vital", vital()),
        message("prediction", prediction()),
        {"advance_s": 5},
    )[-1]
    assert (page["patientId"], page["hrValue"], page["riskLevel"]) == ("A", "72", "HIGH")
    assert page["stale"] is False
    assert page["lastUpdate"].startswith("Sampled") and page["lastUpdate"].endswith("5 s ago")


def test_an_hour_without_data_is_not_shown_as_updated():
    """The poll keeps returning the last stored row; it must not refresh its age."""
    latest = routes(latest=vital(), latest_prediction=prediction())
    first, later = run({"load": True, "routes": latest}, {"advance_s": 3600})
    assert first["stale"] is False and first["riskLevel"] == "HIGH"
    assert later["stale"] is True
    assert "Stale data" in later["lastUpdate"] and later["lastUpdate"].endswith("60 min ago")
    assert (later["riskLevel"], later["riskScore"]) == ("---", "Prediction is stale")


def test_old_row_is_stale_on_load_even_with_a_wrong_browser_clock():
    old = routes(latest=vital(ts=NOW - 2 * HOUR_MS), serverTime=NOW)
    (page,) = run({"load": True, "routes": old}, now=NOW - 2 * HOUR_MS)
    assert page["stale"] is True and page["lastUpdate"].endswith("2 h ago")


def test_polling_does_not_add_repeated_points_to_the_chart():
    page = run(
        {"load": True, "routes": routes(latest=vital())},
        {"disconnect": True},
        message("vital", vital(ts=NOW + 1, hr=80.0)),
        {"routes": routes(latest=vital(ts=NOW + 1, hr=80.0)), "advance_s": 120},
    )
    assert page[-1]["hrPoints"] == page[2]["hrPoints"]


def test_risk_of_another_patient_is_hidden():
    steps = run(
        {"load": True, "routes": routes()},
        message("prediction", prediction("A", level="LOW")),
        message("vital", vital("B")),
        message("prediction", prediction("B")),
    )
    assert steps[2]["riskLevel"] == "---"
    assert steps[2]["riskScore"] == "No prediction for this patient"
    assert steps[3]["riskLevel"] == "HIGH"


@pytest.mark.parametrize(
    "mqtt,text", [("connected", "✓ Connected"), ("disconnected", "✗ Disconnected")]
)
def test_mqtt_status_comes_from_the_api(mqtt, text):
    (page,) = run({"load": True, "routes": routes(mqtt=mqtt)})
    assert page["mqttStatus"] == text and page["dbStatus"] == "✓ Connected"


def test_offline_api_claims_nothing():
    (page,) = run({"load": True, "routes": {}})
    assert page["apiStatus"] == "✗ Offline"
    assert page["mqttStatus"] == page["dbStatus"] == "Unknown"
    assert page["alertsList"] == "⚠ Stored alerts are unavailable"


def test_alert_is_shown_while_storage_is_down_and_once_after_it_is_stored():
    alert = {
        "alert_type": "o2_sat_low",
        "patient_id": "A",
        "sample_timestamp": NOW,
        "message": "Oxygen saturation low: 50.0",
        "severity": "HIGH",
    }
    down = routes(**{"/api/v1/alerts": None})
    stored = routes(alerts=[{**alert, "id": 1}])
    _, live, back = run(
        {"load": True, "routes": down},
        message("alert", alert),
        {"routes": stored, "advance_s": 15},
    )
    assert "A: Oxygen saturation low: 50.0 (not stored yet)" in live["alertsList"]
    assert live["alertCount"] == "1"
    assert back["alertCount"] == "1" and "not stored yet" not in back["alertsList"]
