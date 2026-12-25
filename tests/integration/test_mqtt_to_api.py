"""Integration tests: MQTT → DB → API data flow.

These tests require PostgreSQL and an MQTT broker.
They are skipped automatically when services are unavailable.
"""

import time
import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def db_available():
    """Return True if PostgreSQL is reachable, else skip."""
    try:
        from sqlalchemy import text
        from api.services.database import SessionLocal

        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def api_client(db_available, mqtt_simulator):
    """API with its MQTT subscriber running and connected."""
    if not db_available:
        pytest.skip("PostgreSQL not available")

    from api.main import app

    with TestClient(app) as client:
        _wait_for(lambda: client.get("/health").json()["mqtt"] == "connected")
        yield client


def _wait_for(check, timeout: float = 15.0):
    """Poll until ``check`` returns something truthy, and return it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    pytest.fail(f"Condition not met within {timeout} s")


def _stored(client, path: str, timestamp: int):
    """Return the stored row with this timestamp, waiting for MQTT ingest to write it."""
    return _wait_for(
        lambda: next(
            (r for r in client.get(f"{path}?limit=100").json() if r["timestamp"] == timestamp),
            None,
        )
    )


class TestMqttIngestAndRetrieve:
    """Readings published over MQTT are stored and served by the GET routes."""

    def test_vital_publish_and_retrieve(self, api_client, mqtt_simulator):
        sent = mqtt_simulator.publish_vital(hr=82.0, source="integration-test")

        row = _stored(api_client, "/api/v1/vitals", sent["timestamp"])
        assert row["hr"] == 82.0
        assert row["source"] == "integration-test"

        by_id = api_client.get(f"/api/v1/vitals/{row['id']}")
        assert by_id.status_code == 200
        assert by_id.json()["timestamp"] == sent["timestamp"]

        assert api_client.get("/api/v1/vitals/latest").status_code == 200

    def test_prediction_publish_and_retrieve(self, api_client, mqtt_simulator):
        sent = mqtt_simulator.publish_prediction(risk_score=25.0, risk_level="LOW")

        row = _stored(api_client, "/api/v1/predictions", sent["timestamp_ms"])
        assert row["risk_score"] == 25.0
        assert row["risk_level"] == "LOW"

        assert api_client.get("/api/v1/predictions/latest").status_code == 200

    def test_alarm_events_are_kept_once_and_in_order(self, api_client, mqtt_simulator):
        session = f"test-{time.time_ns()}"
        sent = [
            mqtt_simulator.publish_alarm_event(writer_session_id=session, sequence=n)
            for n in (1, 1, 2)
        ]

        def stored():
            rows = api_client.get("/api/v1/alarms/events?limit=100").json()
            own = [r for r in rows if r["writer_session_id"] == session]
            return own if own and own[0]["sequence"] == 2 else None

        newest, oldest = _wait_for(stored)
        assert newest.items() >= sent[2].items() and oldest.items() >= sent[0].items()

    def test_analytics_summary_returns_structure(self, api_client):
        resp = api_client.get("/api/v1/analytics/summary?hours=24")
        assert resp.status_code == 200
        data = resp.json()
        assert "vital_count" in data
        assert "period_hours" in data
        assert data["period_hours"] == 24
