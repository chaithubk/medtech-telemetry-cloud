"""PostgreSQL behaviour that SQLite cannot stand in for: schema, upgrade and conflicts."""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from api.config import settings
from api.services import database as db
from api.services.alert_engine import check_vital_alerts

pytestmark = pytest.mark.integration

INIT_SQL = Path(__file__).resolve().parents[2] / "config" / "init.sql"

# Tables as created before patient_id and before the vitals quality enum.
OLD_SCHEMA = """
CREATE TABLE vitals (id SERIAL PRIMARY KEY, timestamp BIGINT NOT NULL UNIQUE, hr FLOAT,
    bp_sys FLOAT, bp_dia FLOAT, o2_sat FLOAT, temperature FLOAT, quality INT, source VARCHAR(255));
CREATE TABLE predictions (id SERIAL PRIMARY KEY, timestamp BIGINT NOT NULL UNIQUE,
    risk_score FLOAT NOT NULL, risk_level VARCHAR(50) NOT NULL, confidence FLOAT NOT NULL,
    model_latency_ms FLOAT);
CREATE TABLE alerts (id SERIAL PRIMARY KEY, vital_id INT REFERENCES vitals(id),
    prediction_id INT REFERENCES predictions(id), alert_type VARCHAR(100) NOT NULL, message TEXT,
    severity VARCHAR(50), acknowledged BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, acknowledged_at TIMESTAMP);
CREATE VIEW v_vitals_latest AS SELECT * FROM vitals ORDER BY timestamp DESC LIMIT 1;
CREATE VIEW v_predictions_latest AS SELECT * FROM predictions ORDER BY timestamp DESC LIMIT 1;
INSERT INTO vitals (timestamp, hr, quality) VALUES (1, 70, 97);
INSERT INTO predictions (timestamp, risk_score, risk_level, confidence) VALUES (1, 5, 'LOW', 0.1);
"""


@pytest.fixture(params=["fresh", "upgraded"])
def database(request, monkeypatch):
    """An own PostgreSQL schema, built by init.sql or upgraded from the old tables."""
    admin = create_engine(settings.DATABASE_URL)
    try:
        with admin.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS storage_test CASCADE"))
            conn.execute(text("CREATE SCHEMA storage_test"))
    except Exception:
        pytest.skip("PostgreSQL not available")
    engine = create_engine(
        settings.DATABASE_URL,
        hide_parameters=db.engine.hide_parameters,
        connect_args={"options": "-c search_path=storage_test"},
    )
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine))
    if request.param == "fresh":
        sql = INIT_SQL.read_text(encoding="utf-8").replace("SCHEMA public", "SCHEMA storage_test")
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
        assert db._upgrade_schema_sync() is False
    else:
        with engine.begin() as conn:
            conn.exec_driver_sql(OLD_SCHEMA)
        assert db._upgrade_schema_sync() is True
        assert db._upgrade_schema_sync() is False
    yield engine
    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text("DROP SCHEMA storage_test CASCADE"))
    admin.dispose()


def _vital(patient, ts=5, **kw):
    base = dict.fromkeys(("hr", "bp_sys", "bp_dia", "o2_sat", "temperature", "quality", "source"))
    return {**base, "patient_id": patient, "timestamp": ts, **kw}


def test_second_patient_in_the_same_millisecond_is_stored_with_its_alert(database):
    assert db._insert_vital_sync(_vital("A", o2_sat=97.0))
    critical = _vital("B", o2_sat=60.0)
    assert db._insert_vital_sync(critical, check_vital_alerts(critical))
    assert db._insert_vital_sync(critical, check_vital_alerts(critical)) is None
    (alert,) = db._get_alerts_sync(limit=10, acknowledged=None)
    assert (alert["patient_id"], alert["sample_timestamp"]) == ("B", 5)


def test_readings_without_a_patient_are_still_deduplicated(database):
    assert db._insert_vital_sync(_vital(None))
    assert db._insert_vital_sync(_vital(None)) is None


def test_prediction_keeps_its_patient(database):
    pred = {"timestamp": 9, "risk_score": 1.0, "risk_level": "LOW", "confidence": 0.1}
    pred.update(patient_id="A", vitals_timestamp=8, model_latency_ms=None)
    assert db._insert_prediction_sync(pred)
    stored = db._get_latest_prediction_sync()
    assert (stored["patient_id"], stored["vitals_timestamp"]) == ("A", 8)


def test_refused_reading_raises_storage_error(database):
    with pytest.raises(db.StorageError) as exc:
        db._insert_vital_sync(_vital("X" * 65))
    assert not isinstance(exc.value, db.StorageUnavailable)
    assert "XXX" not in str(exc.value)  # patient data stays out of the logs


def test_unreachable_database_is_retryable(monkeypatch):
    engine = create_engine("postgresql://x:x@127.0.0.1:1/x")
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine))
    with pytest.raises(db.StorageUnavailable):
        db._insert_vital_sync(_vital("A"))
