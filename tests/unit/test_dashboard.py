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


def routes(latest=None, latest_prediction=None, alarm_events=(), mqtt="connected", **extra):
    return {
        "/api/v1/vitals/latest": latest,
        "/api/v1/predictions/latest": latest_prediction,
        "/api/v1/alarms/events": list(alarm_events),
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
    assert page["alarmEvents"] == "⚠ Stored alarm history is unavailable"


def alarm_event(event="RAISED", sequence=1, **changes):
    return {
        "writer_session_id": "edge-1",
        "sequence": sequence,
        "timestamp_ms": NOW,
        "event": event,
        "condition": "SPO2_LOW",
        "priority": "HIGH",
        "patient_id": "A",
        "actor_id": None,
        "reason": None,
        **changes,
    }


def test_alarm_event_is_shown_while_storage_is_down_and_once_after_it_is_stored():
    raised = alarm_event()
    down = routes(**{"/api/v1/alarms/events": None})
    stored = routes(alarm_events=[{**raised, "id": 1}])
    _, live, repeated, back = run(
        {"load": True, "routes": down},
        message("alarm_event", raised),
        message("alarm_event", raised),
        {"routes": stored, "advance_s": 15},
    )
    text = "A: SpO₂ low: raised (high priority)"
    assert live["alarmEvents"].endswith(f"{text} (not stored yet)")
    assert repeated["alarmEvents"] == live["alarmEvents"]
    assert back["alarmEvents"].endswith(text) and back["alarmEvents"].count(text) == 1


def test_alarm_history_says_who_acknowledged_and_why_a_request_was_refused():
    events = [
        alarm_event("ENDED", 5),
        alarm_event("ACKNOWLEDGED", 4, actor_id="nurse-01"),
        alarm_event("ACK_REJECTED", 3, actor_id="nurse-02", reason="PATIENT_MISMATCH"),
        alarm_event(
            "ACK_REJECTED",
            2,
            actor_id="nurse-02",
            reason="UNKNOWN_ALARM",
            condition=None,
            priority=None,
            patient_id=None,
        ),
        alarm_event("CLEARED", 1),
    ]
    (page,) = run({"load": True, "routes": routes(alarm_events=events)})
    ended, acknowledged, mismatch, unknown, cleared = page["alarmEvents"].split("|")
    assert ended.endswith("A: SpO₂ low: ended")
    assert acknowledged.endswith("A: SpO₂ low: acknowledged by nurse-01")
    assert mismatch.endswith("acknowledgement by nurse-02 refused: patient mismatch")
    assert unknown.endswith("Unknown alarm: acknowledgement by nurse-02 refused: unknown alarm")
    assert cleared.endswith("A: SpO₂ low: condition cleared")
