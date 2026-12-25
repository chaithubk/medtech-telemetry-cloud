"""Database operations for PostgreSQL and InfluxDB."""

import logging
from pathlib import Path
from typing import Callable, List, Optional, Sequence
from sqlalchemy import create_engine, text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import sessionmaker
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS
import asyncio
import time

from api.config import settings

logger = logging.getLogger(__name__)

# Allowlist of metric field names accepted in Flux trend queries
_VALID_TREND_METRICS = frozenset({"hr", "bp_sys", "bp_dia", "o2_sat", "temperature"})

# Shorter than the container health check timeout
PING_TIMEOUT_S = 2.0
# Longest an InfluxDB write may hold up the next PostgreSQL write
INFLUX_TIMEOUT_MS = 3000
_MAX_ID = 2**63 - 1
_SCHEMA_UPGRADE = Path(__file__).with_name("schema_upgrade.sql")

# PostgreSQL setup
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    hide_parameters=True,  # keep patient data out of error logs
    pool_size=5,
    max_overflow=10,
    connect_args={"connect_timeout": 10},
)
SessionLocal = sessionmaker(bind=engine)

# InfluxDB setup
_influx_client: Optional[InfluxDBClient] = None
_influx_write_api = None
_influx_query_api = None


def get_influx_client() -> InfluxDBClient:
    global _influx_client, _influx_write_api, _influx_query_api
    if _influx_client is None:
        _influx_client = InfluxDBClient(
            url=settings.INFLUXDB_URL,
            token=settings.INFLUXDB_TOKEN,
            org=settings.INFLUXDB_ORG,
            timeout=INFLUX_TIMEOUT_MS,
        )
        _influx_write_api = _influx_client.write_api(write_options=SYNCHRONOUS)
        _influx_query_api = _influx_client.query_api()
    return _influx_client


def _ping_sync() -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


async def is_available() -> bool:
    """True if PostgreSQL answers a query within ``PING_TIMEOUT_S``."""
    try:
        await asyncio.wait_for(asyncio.to_thread(_ping_sync), timeout=PING_TIMEOUT_S)
        return True
    except Exception as e:
        logger.warning("PostgreSQL is not available: %s", type(e).__name__)
        return False


class StorageError(RuntimeError):
    """PostgreSQL refused a write."""


class StorageUnavailable(StorageError):
    """PostgreSQL cannot be reached; the same write can succeed later."""


_INSERT_VITAL = text(
    """
    INSERT INTO vitals (timestamp, patient_id, hr, bp_sys, bp_dia, o2_sat, temperature, quality, source)
    VALUES (:timestamp, :patient_id, :hr, :bp_sys, :bp_dia, :o2_sat, :temperature, :quality, :source)
    ON CONFLICT DO NOTHING
    RETURNING id
    """
)
_INSERT_PREDICTION = text(
    """
    INSERT INTO predictions
        (timestamp, patient_id, vitals_timestamp, risk_score, risk_level, confidence, model_latency_ms)
    VALUES
        (:timestamp, :patient_id, :vitals_timestamp, :risk_score, :risk_level, :confidence, :model_latency_ms)
    ON CONFLICT DO NOTHING
    RETURNING id
    """
)
_INSERT_ALERT = text(
    """
    INSERT INTO alerts
        (vital_id, prediction_id, patient_id, sample_timestamp, alert_type, message, severity)
    VALUES
        (:vital_id, :prediction_id, :patient_id, :sample_timestamp, :alert_type, :message, :severity)
    RETURNING id
    """
)
_INSERT_ALARM_EVENT = text(
    """
    INSERT INTO alarm_events
        (writer_session_id, sequence, timestamp_ms, event, alarm_id, condition, priority,
         patient_id, ack_id, actor_id, reason, version)
    VALUES
        (:writer_session_id, :sequence, :timestamp_ms, :event, :alarm_id, :condition, :priority,
         :patient_id, :ack_id, :actor_id, :reason, :version)
    ON CONFLICT (writer_session_id, sequence) DO NOTHING
    RETURNING id
    """
)
_ALERT_DEFAULTS = {"patient_id": None, "sample_timestamp": None}


def _write(session, work: Callable[[], Optional[int]]) -> Optional[int]:
    """Run ``work`` and commit, or roll back and raise StorageError."""
    try:
        result = work()
        session.commit()
        return result
    except Exception as e:
        try:
            session.rollback()
        except Exception:
            logger.debug("Rollback failed", exc_info=True)
        if isinstance(e, (OperationalError, InterfaceError)):
            raise StorageUnavailable(type(e).__name__) from e
        raise StorageError(str(e)) from e


def _insert_reading_sync(
    statement, data: dict, alerts: Sequence[dict], alert_id_field: str
) -> Optional[int]:
    """Insert a reading and the alerts it raised in one transaction.

    Returns None for a duplicate, whose alerts were stored with the first copy.
    One transaction means a retry after a lost connection can neither repeat nor
    lose an alert.
    """
    with SessionLocal() as session:

        def work() -> Optional[int]:
            row = session.execute(statement, data).fetchone()
            if row is None:
                return None
            for alert in alerts:
                session.execute(_INSERT_ALERT, {**_ALERT_DEFAULTS, **alert, alert_id_field: row[0]})
            return row[0]

        return _write(session, work)


def _insert_vital_sync(data: dict, alerts: Sequence[dict] = ()) -> Optional[int]:
    """Insert a vital and its alerts; None if this patient already has this timestamp."""
    return _insert_reading_sync(_INSERT_VITAL, {"patient_id": None, **data}, alerts, "vital_id")


def _insert_prediction_sync(data: dict, alerts: Sequence[dict] = ()) -> Optional[int]:
    """Insert a prediction and its alerts; None if this patient already has this timestamp."""
    data = {"patient_id": None, "vitals_timestamp": None, **data}
    return _insert_reading_sync(_INSERT_PREDICTION, data, alerts, "prediction_id")


def _insert_alarm_event_sync(data: dict) -> Optional[int]:
    """Append one alarm event; None if this event is already stored."""
    with SessionLocal() as session:

        def work() -> Optional[int]:
            row = session.execute(_INSERT_ALARM_EVENT, data).fetchone()
            return row[0] if row else None

        return _write(session, work)


def _get_alarm_events_sync(limit: int, before_id: Optional[int]) -> List[dict]:
    """Newest first, in the order the device reported them, whatever its clock said."""
    with SessionLocal() as session:
        result = session.execute(
            text("SELECT * FROM alarm_events WHERE id < :before_id ORDER BY id DESC LIMIT :limit"),
            {"limit": limit, "before_id": _MAX_ID if before_id is None else before_id},
        )
        return [dict(row) for row in result.mappings()]


def _upgrade_schema_sync() -> bool:
    """Bring an existing database to the current schema. Returns True if it was changed."""
    with SessionLocal() as session:

        def work() -> Optional[int]:
            # Serialise API instances that start together.
            session.execute(text("SELECT pg_advisory_xact_lock(724210)"))
            # Restoring an old backup brings back its tables but leaves alarm_events in place.
            current = session.execute(
                text(
                    "SELECT to_regclass('alarm_events') IS NOT NULL"
                    " AND to_regclass('uq_predictions_patient_timestamp') IS NOT NULL"
                )
            ).scalar()
            if current:
                return 0
            session.connection().exec_driver_sql(_SCHEMA_UPGRADE.read_text(encoding="utf-8"))
            return 1

        return _write(session, work) == 1


def _get_latest_vital_sync() -> Optional[dict]:
    with SessionLocal() as session:
        result = session.execute(text("SELECT * FROM vitals ORDER BY timestamp DESC LIMIT 1"))
        row = result.mappings().fetchone()
        return dict(row) if row else None


def _get_vitals_sync(limit: int, hours: Optional[int]) -> List[dict]:
    with SessionLocal() as session:
        if hours:
            cutoff = int(time.time() * 1000) - (hours * 3600 * 1000)
            result = session.execute(
                text(
                    "SELECT * FROM vitals WHERE timestamp >= :cutoff ORDER BY timestamp DESC LIMIT :limit"
                ),
                {"cutoff": cutoff, "limit": limit},
            )
        else:
            result = session.execute(
                text("SELECT * FROM vitals ORDER BY timestamp DESC LIMIT :limit"), {"limit": limit}
            )
        return [dict(row) for row in result.mappings()]


def _get_vital_by_id_sync(vital_id: int) -> Optional[dict]:
    with SessionLocal() as session:
        result = session.execute(text("SELECT * FROM vitals WHERE id = :id"), {"id": vital_id})
        row = result.mappings().fetchone()
        return dict(row) if row else None


def _get_latest_prediction_sync() -> Optional[dict]:
    with SessionLocal() as session:
        result = session.execute(text("SELECT * FROM predictions ORDER BY timestamp DESC LIMIT 1"))
        row = result.mappings().fetchone()
        return dict(row) if row else None


def _get_predictions_sync(limit: int, hours: Optional[int]) -> List[dict]:
    with SessionLocal() as session:
        if hours:
            cutoff = int(time.time() * 1000) - (hours * 3600 * 1000)
            result = session.execute(
                text(
                    "SELECT * FROM predictions WHERE timestamp >= :cutoff ORDER BY timestamp DESC LIMIT :limit"
                ),
                {"cutoff": cutoff, "limit": limit},
            )
        else:
            result = session.execute(
                text("SELECT * FROM predictions ORDER BY timestamp DESC LIMIT :limit"),
                {"limit": limit},
            )
        return [dict(row) for row in result.mappings()]


def _get_analytics_summary_sync(hours: int) -> dict:
    with SessionLocal() as session:
        cutoff = int(time.time() * 1000) - (hours * 3600 * 1000)
        v = (
            session.execute(
                text(
                    """
                SELECT COUNT(*) as cnt, AVG(hr) as avg_hr, AVG(bp_sys) as avg_bp_sys,
                       AVG(o2_sat) as avg_o2_sat, AVG(temperature) as avg_temp
                FROM vitals WHERE timestamp >= :cutoff
            """
                ),
                {"cutoff": cutoff},
            )
            .mappings()
            .fetchone()
        )
        p = (
            session.execute(
                text(
                    "SELECT COUNT(*) as cnt FROM predictions WHERE timestamp >= :cutoff AND risk_level = 'HIGH'"
                ),
                {"cutoff": cutoff},
            )
            .mappings()
            .fetchone()
        )
        pc = (
            session.execute(
                text("SELECT COUNT(*) as cnt FROM predictions WHERE timestamp >= :cutoff"),
                {"cutoff": cutoff},
            )
            .mappings()
            .fetchone()
        )
        return {
            "period_hours": hours,
            "vital_count": v["cnt"] or 0,
            "prediction_count": pc["cnt"] or 0,
            "avg_hr": round(v["avg_hr"], 1) if v["avg_hr"] else None,
            "avg_bp_sys": round(v["avg_bp_sys"], 1) if v["avg_bp_sys"] else None,
            "avg_o2_sat": round(v["avg_o2_sat"], 1) if v["avg_o2_sat"] else None,
            "avg_temperature": round(v["avg_temp"], 1) if v["avg_temp"] else None,
            "high_risk_count": p["cnt"] or 0,
        }


def _get_alerts_sync(limit: int, acknowledged: Optional[bool]) -> List[dict]:
    with SessionLocal() as session:
        if acknowledged is not None:
            result = session.execute(
                text(
                    "SELECT * FROM alerts WHERE acknowledged = :ack ORDER BY created_at DESC LIMIT :limit"
                ),
                {"ack": acknowledged, "limit": limit},
            )
        else:
            result = session.execute(
                text("SELECT * FROM alerts ORDER BY created_at DESC LIMIT :limit"), {"limit": limit}
            )
        return [dict(row) for row in result.mappings()]


def _insert_alert_sync(data: dict) -> Optional[int]:
    """Insert one alert on its own, for a reading that could not be stored."""
    with SessionLocal() as session:
        return _write(
            session,
            lambda: session.execute(_INSERT_ALERT, {**_ALERT_DEFAULTS, **data}).fetchone()[0],
        )


def _acknowledge_alert_sync(alert_id: int) -> bool:
    with SessionLocal() as session:
        try:
            result = session.execute(
                text(
                    """
                    UPDATE alerts SET acknowledged = TRUE, acknowledged_at = NOW()
                    WHERE id = :id RETURNING id
                """
                ),
                {"id": alert_id},
            )
            row = result.fetchone()
            session.commit()
            return row is not None
        except Exception as e:
            session.rollback()
            logger.error(f"Error acknowledging alert: {e}")
            return False


def _write_vital_influx_sync(data: dict) -> bool:
    try:
        client = get_influx_client()
        write_api = client.write_api(write_options=SYNCHRONOUS)
        # Build point conditionally to avoid None fields
        point = Point("vitals").tag("source", data.get("source", "device"))
        point = point.time(data["timestamp"] * 1_000_000)  # ms → ns
        if data.get("hr") is not None:
            point = point.field("hr", float(data["hr"]))
        if data.get("bp_sys") is not None:
            point = point.field("bp_sys", float(data["bp_sys"]))
        if data.get("bp_dia") is not None:
            point = point.field("bp_dia", float(data["bp_dia"]))
        if data.get("o2_sat") is not None:
            point = point.field("o2_sat", float(data["o2_sat"]))
        if data.get("temperature") is not None:
            point = point.field("temperature", float(data["temperature"]))
        if data.get("quality") is not None:
            point = point.field("quality", str(data["quality"]))
        write_api.write(bucket=settings.INFLUXDB_BUCKET, org=settings.INFLUXDB_ORG, record=point)
        return True
    except Exception as e:
        logger.warning(f"InfluxDB write vital failed: {e}")
        return False


def _write_prediction_influx_sync(data: dict) -> bool:
    try:
        client = get_influx_client()
        write_api = client.write_api(write_options=SYNCHRONOUS)
        point = (
            Point("predictions")
            .tag("risk_level", data.get("risk_level", "UNKNOWN"))
            .field("risk_score", float(data["risk_score"]))
            .field("confidence", float(data["confidence"]))
            .time(data["timestamp"] * 1_000_000)  # ms → ns
        )
        if data.get("model_latency_ms") is not None:
            point = point.field("model_latency_ms", float(data["model_latency_ms"]))
        write_api.write(bucket=settings.INFLUXDB_BUCKET, org=settings.INFLUXDB_ORG, record=point)
        return True
    except Exception as e:
        logger.warning(f"InfluxDB write prediction failed: {e}")
        return False


def _query_vitals_trends_sync(metric: str, hours: int) -> List[dict]:
    if metric not in _VALID_TREND_METRICS:
        raise ValueError(
            f"Invalid metric '{metric}'. Must be one of {sorted(_VALID_TREND_METRICS)}"
        )
    try:
        client = get_influx_client()
        query_api = client.query_api()
        flux = f"""
            from(bucket: "{settings.INFLUXDB_BUCKET}")
              |> range(start: -{hours}h)
              |> filter(fn: (r) => r["_measurement"] == "vitals")
              |> filter(fn: (r) => r["_field"] == "{metric}")
              |> sort(columns: ["_time"])
        """
        tables = query_api.query(flux, org=settings.INFLUXDB_ORG)
        results = []
        for table in tables:
            for record in table.records:
                results.append(
                    {
                        "timestamp": int(record.get_time().timestamp() * 1000),
                        "value": record.get_value(),
                    }
                )
        return results
    except Exception as e:
        logger.warning(f"InfluxDB query vitals trends failed: {e}")
        return []


# Async wrappers
async def upgrade_schema() -> bool:
    return await asyncio.to_thread(_upgrade_schema_sync)


async def insert_vital(data: dict, alerts: Sequence[dict] = ()) -> Optional[int]:
    return await asyncio.to_thread(_insert_vital_sync, data, alerts)


async def insert_prediction(data: dict, alerts: Sequence[dict] = ()) -> Optional[int]:
    return await asyncio.to_thread(_insert_prediction_sync, data, alerts)


async def insert_alarm_event(data: dict) -> Optional[int]:
    return await asyncio.to_thread(_insert_alarm_event_sync, data)


async def get_alarm_events(limit: int = 20, before_id: Optional[int] = None) -> List[dict]:
    return await asyncio.to_thread(_get_alarm_events_sync, limit, before_id)


async def get_latest_vital() -> Optional[dict]:
    return await asyncio.to_thread(_get_latest_vital_sync)


async def get_vitals(limit: int = 10, hours: Optional[int] = None) -> List[dict]:
    return await asyncio.to_thread(_get_vitals_sync, limit, hours)


async def get_vital_by_id(vital_id: int) -> Optional[dict]:
    return await asyncio.to_thread(_get_vital_by_id_sync, vital_id)


async def get_latest_prediction() -> Optional[dict]:
    return await asyncio.to_thread(_get_latest_prediction_sync)


async def get_predictions(limit: int = 10, hours: Optional[int] = None) -> List[dict]:
    return await asyncio.to_thread(_get_predictions_sync, limit, hours)


async def get_analytics_summary(hours: int = 24) -> dict:
    return await asyncio.to_thread(_get_analytics_summary_sync, hours)


async def get_alerts(limit: int = 20, acknowledged: Optional[bool] = None) -> List[dict]:
    return await asyncio.to_thread(_get_alerts_sync, limit, acknowledged)


async def insert_alert(data: dict) -> Optional[int]:
    return await asyncio.to_thread(_insert_alert_sync, data)


async def acknowledge_alert(alert_id: int) -> bool:
    return await asyncio.to_thread(_acknowledge_alert_sync, alert_id)


async def write_vital_to_influx(data: dict) -> bool:
    return await asyncio.to_thread(_write_vital_influx_sync, data)


async def write_prediction_to_influx(data: dict) -> bool:
    return await asyncio.to_thread(_write_prediction_influx_sync, data)


async def query_vitals_trends(metric: str, hours: int) -> List[dict]:
    return await asyncio.to_thread(_query_vitals_trends_sync, metric, hours)
