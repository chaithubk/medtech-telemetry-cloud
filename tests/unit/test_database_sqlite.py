"""Exercise the SQL in api/services/database.py against an in-memory SQLite schema."""

import time
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.services import database as db
from api.services.alert_engine import check_vital_alerts

_SCHEMA = [
    """CREATE TABLE vitals (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp BIGINT NOT NULL,
       patient_id VARCHAR(64), hr FLOAT, bp_sys FLOAT, bp_dia FLOAT, o2_sat FLOAT,
       temperature FLOAT, quality VARCHAR(16), source VARCHAR(255))""",
    """CREATE TABLE predictions (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp BIGINT NOT NULL,
       patient_id VARCHAR(64), vitals_timestamp BIGINT, risk_score FLOAT NOT NULL, risk_level VARCHAR(50) NOT NULL, confidence FLOAT NOT NULL,
       model_latency_ms FLOAT)""",
    """CREATE TABLE alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, vital_id INT, prediction_id INT,
       patient_id TEXT, sample_timestamp BIGINT,
       alert_type VARCHAR(100) NOT NULL, message TEXT, severity VARCHAR(50),
       acknowledged BOOLEAN DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
       acknowledged_at TIMESTAMP)""",
    "CREATE UNIQUE INDEX uv ON vitals (COALESCE(patient_id, ''), timestamp)",
    "CREATE UNIQUE INDEX up ON predictions (COALESCE(patient_id, ''), timestamp)",
]


@pytest.fixture
def sqlite_db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _now(dbapi_conn, _):
        dbapi_conn.create_function("NOW", 0, lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

    with engine.begin() as conn:
        for stmt in _SCHEMA:
            conn.execute(text(stmt))
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine))
    return engine


def _vital(ts, hr=80.0):
    return {
        "timestamp": ts,
        "hr": hr,
        "bp_sys": 120.0,
        "bp_dia": 80.0,
        "o2_sat": 97.0,
        "temperature": 37.0,
        "quality": "good",
        "source": "test",
    }


def _prediction(ts, level="LOW"):
    return {
        "timestamp": ts,
        "risk_score": 80.0 if level == "HIGH" else 10.0,
        "risk_level": level,
        "confidence": 0.9,
        "model_latency_ms": 2.0,
    }


async def test_vital_round_trip(sqlite_db):
    now = int(time.time() * 1000)
    first = await db.insert_vital(_vital(now - 1000, hr=70.0))
    await db.insert_vital(_vital(now, hr=90.0))
    assert await db.insert_vital(_vital(now)) is None  # duplicate timestamp

    assert (await db.get_latest_vital())["hr"] == 90.0
    assert len(await db.get_vitals(limit=10)) == 2
    assert len(await db.get_vitals(limit=10, hours=1)) == 2
    assert (await db.get_vital_by_id(first))["hr"] == 70.0
    assert await db.get_vital_by_id(999) is None


async def test_prediction_round_trip_and_summary(sqlite_db):
    now = int(time.time() * 1000)
    await db.insert_vital(_vital(now))
    await db.insert_prediction(_prediction(now - 1, "HIGH"))
    await db.insert_prediction(_prediction(now, "LOW"))
    assert await db.insert_prediction(_prediction(now)) is None

    assert (await db.get_latest_prediction())["risk_level"] == "LOW"
    assert len(await db.get_predictions(limit=5)) == 2
    assert len(await db.get_predictions(limit=5, hours=1)) == 2

    summary = await db.get_analytics_summary(hours=1)
    assert summary["vital_count"] == 1
    assert summary["prediction_count"] == 2
    assert summary["high_risk_count"] == 1
    assert summary["avg_hr"] == 80.0


async def test_empty_summary(sqlite_db):
    summary = await db.get_analytics_summary(hours=1)
    assert summary["vital_count"] == 0
    assert summary["avg_hr"] is None
    assert await db.get_latest_vital() is None
    assert await db.get_latest_prediction() is None


async def test_alert_lifecycle(sqlite_db):
    alert_id = await db.insert_alert(
        {
            "vital_id": None,
            "prediction_id": None,
            "alert_type": "high_risk",
            "message": "risk 80%",
            "severity": "HIGH",
        }
    )
    assert len(await db.get_alerts(limit=10, acknowledged=False)) == 1
    assert await db.acknowledge_alert(alert_id) is True
    assert await db.acknowledge_alert(999) is False
    assert len(await db.get_alerts(limit=10, acknowledged=True)) == 1
    assert len(await db.get_alerts()) == 1


async def test_write_errors_roll_back(sqlite_db):
    with pytest.raises(db.StorageError):
        await db.insert_alert({"vital_id": None})
    with pytest.raises(db.StorageError):
        await db.insert_prediction({"timestamp": 1})
    with sqlite_db.begin() as conn:
        conn.execute(text("DROP TABLE alerts"))
    assert await db.acknowledge_alert(1) is False


async def test_influx_writes_and_query(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(db, "get_influx_client", lambda: client)
    now = int(time.time() * 1000)
    assert await db.write_vital_to_influx(_vital(now)) is True
    assert await db.write_prediction_to_influx(_prediction(now, "HIGH")) is True
    assert client.write_api.return_value.write.call_count == 2

    record = MagicMock()
    record.get_time.return_value.timestamp.return_value = now / 1000
    record.get_value.return_value = 81.0
    client.query_api.return_value.query.return_value = [MagicMock(records=[record])]
    assert await db.query_vitals_trends("hr", 1) == [{"timestamp": now, "value": 81.0}]

    with pytest.raises(ValueError):
        await db.query_vitals_trends("drop table", 1)

    client.write_api.side_effect = RuntimeError("influx down")
    client.query_api.side_effect = RuntimeError("influx down")
    assert await db.write_vital_to_influx(_vital(now)) is False
    assert await db.write_prediction_to_influx(_prediction(now)) is False
    assert await db.query_vitals_trends("hr", 1) == []


def test_get_influx_client_is_cached(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(db, "InfluxDBClient", factory)
    monkeypatch.setattr(db, "_influx_client", None)
    assert db.get_influx_client() is db.get_influx_client()
    factory.assert_called_once()


async def test_is_available(sqlite_db, monkeypatch):
    monkeypatch.setattr(db, "engine", sqlite_db)
    assert await db.is_available() is True
    broken = MagicMock()
    broken.connect.side_effect = RuntimeError("down")
    monkeypatch.setattr(db, "engine", broken)
    assert await db.is_available() is False


async def test_two_patients_can_share_a_timestamp(sqlite_db):
    for insert, row in ((db.insert_vital, _vital(5)), (db.insert_prediction, _prediction(5))):
        assert await insert({**row, "patient_id": "A"})
        assert await insert({**row, "patient_id": "B"})
        assert await insert({**row, "patient_id": "B"}) is None
    assert (await db.get_latest_prediction())["patient_id"] in ("A", "B")


async def test_prediction_keeps_its_patient_and_vitals_timestamp(sqlite_db):
    await db.insert_prediction({**_prediction(5), "patient_id": "A", "vitals_timestamp": 4})
    stored = await db.get_latest_prediction()
    assert (stored["patient_id"], stored["vitals_timestamp"]) == ("A", 4)


async def test_reading_and_alerts_are_stored_together_and_once(sqlite_db):
    vital = {**_vital(5, hr=130.0), "patient_id": "A"}
    alerts = check_vital_alerts(vital)
    row_id = await db.insert_vital(vital, alerts)
    assert await db.insert_vital(vital, alerts) is None  # redelivery
    (alert,) = await db.get_alerts()
    assert alert["vital_id"] == row_id
    assert (alert["patient_id"], alert["sample_timestamp"]) == ("A", 5)


async def test_reading_is_not_kept_without_its_alert(sqlite_db):
    with pytest.raises(db.StorageError):
        await db.insert_vital(_vital(5), [{"alert_type": None}])
    assert await db.get_latest_vital() is None
