"""Unit tests for REST API endpoints (database calls mocked)."""

import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    from api.main import app

    return TestClient(app)


class TestHealthEndpoint:
    @pytest.mark.parametrize(
        "mqtt_ok,database_ok,status",
        [
            (True, True, "healthy"),
            (False, True, "degraded"),
            (True, False, "degraded"),
            (False, False, "degraded"),
        ],
    )
    def test_health_reports_dependencies(self, client, mqtt_ok, database_ok, status):
        from api.routes.health import mqtt_client

        with (
            patch.object(mqtt_client, "_connected", mqtt_ok),
            patch("api.routes.health.database.is_available", AsyncMock(return_value=database_ok)),
        ):
            response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == status
        assert data["mqtt"] == ("connected" if mqtt_ok else "disconnected")
        assert data["database"] == ("connected" if database_ok else "unavailable")
        assert data["message"]


class TestStorageErrors:
    @patch("api.routes.alerts.database.acknowledge_alert", new_callable=AsyncMock)
    def test_failed_write_returns_503(self, mock_db, client):
        from api.services.database import StorageUnavailable

        mock_db.side_effect = StorageUnavailable("OperationalError")
        response = client.post("/api/v1/alerts/1/acknowledge")
        assert response.status_code == 503


class TestNoHttpIngest:
    """MQTT is the only ingest path: the API must not accept readings over HTTP."""

    @pytest.mark.parametrize(
        "path,insert,sample",
        [
            ("/api/v1/vitals", "insert_vital", "sample_vital"),
            ("/api/v1/predictions", "insert_prediction", "sample_prediction"),
        ],
    )
    def test_post_reading_is_refused(self, client, request, path, insert, sample):
        with (
            patch(f"api.services.database.{insert}", AsyncMock(return_value=1)) as mock_insert,
            patch("api.services.database.write_vital_to_influx", AsyncMock()),
            patch("api.services.database.write_prediction_to_influx", AsyncMock()),
        ):
            response = client.post(path, json=request.getfixturevalue(sample))
        assert response.status_code == 405
        mock_insert.assert_not_awaited()

    def test_acknowledge_is_the_only_write_route(self, client):
        writes = {
            (method, path)
            for path, operations in client.get("/openapi.json").json()["paths"].items()
            for method in operations
            if method != "get"
        }
        assert writes == {("post", "/api/v1/alerts/{alert_id}/acknowledge")}


class TestVitalsEndpoints:
    @patch("api.routes.vitals.database.get_vitals", new_callable=AsyncMock)
    def test_get_vitals_returns_list(self, mock_db, client):
        mock_db.return_value = [
            {
                "id": 1,
                "timestamp": 1_000_000,
                "hr": 75.0,
                "bp_sys": 120.0,
                "bp_dia": 80.0,
                "o2_sat": 98.0,
                "temperature": 37.0,
                "quality": "good",
                "source": "device",
            }
        ]
        response = client.get("/api/v1/vitals")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert data[0]["hr"] == 75.0

    @patch("api.routes.vitals.database.get_vitals", new_callable=AsyncMock)
    def test_get_vitals_empty_returns_empty_list(self, mock_db, client):
        mock_db.return_value = []
        response = client.get("/api/v1/vitals")
        assert response.status_code == 200
        assert response.json() == []

    @patch("api.routes.vitals.database.get_vitals", new_callable=AsyncMock)
    def test_get_vitals_limit_param(self, mock_db, client):
        mock_db.return_value = []
        client.get("/api/v1/vitals?limit=5")
        mock_db.assert_called_once_with(limit=5, hours=None)

    @patch("api.routes.vitals.database.get_latest_vital", new_callable=AsyncMock)
    def test_get_latest_vital_returns_record(self, mock_db, client):
        mock_db.return_value = {"id": 1, "timestamp": 1_000_000, "hr": 75.0}
        response = client.get("/api/v1/vitals/latest")
        assert response.status_code == 200
        assert response.json()["hr"] == 75.0

    @patch("api.routes.vitals.database.get_latest_vital", new_callable=AsyncMock)
    def test_get_latest_vital_returns_404_when_empty(self, mock_db, client):
        mock_db.return_value = None
        response = client.get("/api/v1/vitals/latest")
        assert response.status_code == 404

    @patch("api.routes.vitals.database.get_vital_by_id", new_callable=AsyncMock)
    def test_get_vital_by_id_returns_record(self, mock_db, client):
        mock_db.return_value = {"id": 5, "timestamp": 1_000_000, "hr": 80.0}
        response = client.get("/api/v1/vitals/5")
        assert response.status_code == 200
        assert response.json()["id"] == 5

    @patch("api.routes.vitals.database.get_vital_by_id", new_callable=AsyncMock)
    def test_get_vital_by_id_returns_404(self, mock_db, client):
        mock_db.return_value = None
        response = client.get("/api/v1/vitals/999")
        assert response.status_code == 404


class TestPredictionsEndpoints:
    @patch("api.routes.predictions.database.get_predictions", new_callable=AsyncMock)
    def test_get_predictions_returns_list(self, mock_db, client):
        mock_db.return_value = [
            {
                "id": 1,
                "timestamp": 1_000_000,
                "risk_score": 45.0,
                "risk_level": "LOW",
                "confidence": 0.75,
            }
        ]
        response = client.get("/api/v1/predictions")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert data[0]["risk_score"] == 45.0

    @patch("api.routes.predictions.database.get_latest_prediction", new_callable=AsyncMock)
    def test_get_latest_prediction_returns_record(self, mock_db, client):
        mock_db.return_value = {
            "id": 1,
            "timestamp": 1_000_000,
            "risk_score": 30.0,
            "risk_level": "LOW",
            "confidence": 0.8,
        }
        response = client.get("/api/v1/predictions/latest")
        assert response.status_code == 200
        assert response.json()["risk_level"] == "LOW"

    @patch("api.routes.predictions.database.get_latest_prediction", new_callable=AsyncMock)
    def test_get_latest_prediction_returns_404_when_empty(self, mock_db, client):
        mock_db.return_value = None
        response = client.get("/api/v1/predictions/latest")
        assert response.status_code == 404


class TestAnalyticsEndpoints:
    @patch("api.routes.analytics.database.get_analytics_summary", new_callable=AsyncMock)
    def test_get_summary_returns_stats(self, mock_db, client):
        mock_db.return_value = {
            "period_hours": 24,
            "vital_count": 100,
            "prediction_count": 50,
            "avg_hr": 75.5,
            "high_risk_count": 3,
        }
        response = client.get("/api/v1/analytics/summary")
        assert response.status_code == 200
        data = response.json()
        assert data["vital_count"] == 100
        assert data["avg_hr"] == 75.5

    @patch("api.routes.analytics.database.query_vitals_trends", new_callable=AsyncMock)
    def test_get_trends_returns_data(self, mock_db, client):
        mock_db.return_value = [{"timestamp": 1_000_000, "value": 75.0}]
        response = client.get("/api/v1/analytics/trends?metric=hr")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["value"] == 75.0

    def test_get_trends_invalid_metric_returns_400(self, client):
        response = client.get("/api/v1/analytics/trends?metric=invalid_metric")
        assert response.status_code == 400


class TestAlarmEvents:
    @patch("api.routes.alarms.database.get_alarm_events", new_callable=AsyncMock)
    def test_history_is_served_in_pages(self, mock_db, client):
        mock_db.return_value = [{"id": 7, "event": "RAISED"}]
        response = client.get("/api/v1/alarms/events?limit=1&before_id=8")
        assert response.json() == [{"id": 7, "event": "RAISED"}]
        mock_db.assert_awaited_once_with(limit=1, before_id=8)


class TestAlertsEndpoints:
    @patch("api.routes.alerts.database.get_alerts", new_callable=AsyncMock)
    def test_get_alerts_returns_list(self, mock_db, client):
        mock_db.return_value = [
            {"id": 1, "alert_type": "hr_high", "severity": "MEDIUM", "acknowledged": False}
        ]
        response = client.get("/api/v1/alerts")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["severity"] == "MEDIUM"

    @patch("api.routes.alerts.database.get_alerts", new_callable=AsyncMock)
    def test_get_alerts_filtered_unacknowledged(self, mock_db, client):
        mock_db.return_value = []
        client.get("/api/v1/alerts?acknowledged=false")
        mock_db.assert_called_once_with(limit=20, acknowledged=False)

    @patch("api.routes.alerts.database.acknowledge_alert", new_callable=AsyncMock)
    def test_acknowledge_alert_returns_200(self, mock_db, client):
        mock_db.return_value = True
        response = client.post("/api/v1/alerts/1/acknowledge")
        assert response.status_code == 200
        assert response.json()["status"] == "acknowledged"
        assert response.json()["id"] == 1

    @patch("api.routes.alerts.database.acknowledge_alert", new_callable=AsyncMock)
    def test_acknowledge_nonexistent_alert_returns_404(self, mock_db, client):
        mock_db.return_value = False
        response = client.post("/api/v1/alerts/999/acknowledge")
        assert response.status_code == 404
