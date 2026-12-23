"""MQTT client service for subscribing to medtech device messages."""

import json
import logging
import asyncio
import time
from typing import Dict, Optional

import paho.mqtt.client as mqtt_lib

from api.config import settings
from api.contract_compat import ACCEPT_NEWER_MINOR, REJECT, check_version
from api.contract_pin import vitals_pin_version

logger = logging.getLogger(__name__)

LOG_INTERVAL_S = 60.0
_RECONNECT_DELAY_MAX_S = 30

# Global WebSocket broadcaster (set by stream router at startup)
_ws_broadcaster = None


def set_ws_broadcaster(broadcaster):
    """Register async broadcast function to be called on every MQTT message."""
    global _ws_broadcaster
    _ws_broadcaster = broadcaster


class MQTTClient:
    """MQTT client with auto-reconnect and message processing."""

    def __init__(self):
        self._client: Optional[mqtt_lib.Client] = None
        self._connected = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._inbox: Optional[asyncio.Queue] = None
        self._ingest_task: Optional[asyncio.Task] = None
        # ADR 0003: a missing or malformed pin stops the service instead of ingesting unchecked.
        self._vitals_pin = vitals_pin_version()
        self.version_rejections = 0
        self._last_logged: Dict[str, float] = {}

    def _log_limited(self, level: int, key: str, message: str) -> None:
        """First occurrence per key, then at most once a minute."""
        now = time.monotonic()
        if now - self._last_logged.get(key, -LOG_INTERVAL_S) >= LOG_INTERVAL_S:
            self._last_logged[key] = now
            logger.log(level, message)

    def _version_accepted(self, payload: dict) -> bool:
        """ADR 0003 rule for vitals; unknown newer-MINOR fields are ignored by the model."""
        received = payload.get("version")
        outcome = check_version(received, self._vitals_pin)
        if outcome == REJECT:
            self.version_rejections += 1
            self._log_limited(
                logging.ERROR,
                f"reject:{received!r}",
                f"Vital version {received!r} not accepted by pin {self._vitals_pin} "
                "(reason=version); dropped",
            )
            return False
        if outcome == ACCEPT_NEWER_MINOR:
            self._log_limited(
                logging.WARNING,
                f"newer:{received}",
                f"Vital version {received} is newer than pin {self._vitals_pin}; "
                "unknown fields ignored",
            )
        return True

    def start(self, loop: asyncio.AbstractEventLoop):
        """Start the ingest task and the MQTT network thread.

        The network thread retries the first connection too, so the API may start
        before the broker.
        """
        self._loop = loop
        self._inbox = asyncio.Queue()
        self._ingest_task = loop.create_task(self._ingest())

        self._client = mqtt_lib.Client(clean_session=True)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_message = self._on_message
        self._client.reconnect_delay_set(min_delay=1, max_delay=_RECONNECT_DELAY_MAX_S)
        self._client.connect_async(settings.MQTT_BROKER, settings.MQTT_PORT, keepalive=60)
        self._client.loop_start()
        logger.info("MQTT client started")

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self._connected = True
            logger.info(f"MQTT connected to {settings.MQTT_BROKER}:{settings.MQTT_PORT}")
            r1, mid1 = client.subscribe(settings.MQTT_TOPIC_VITALS)
            r2, mid2 = client.subscribe(settings.MQTT_TOPIC_PREDICTIONS)
            logger.info(
                f"Subscribed to {settings.MQTT_TOPIC_VITALS} (rc={r1},mid={mid1}) and {settings.MQTT_TOPIC_PREDICTIONS} (rc={r2},mid={mid2})"
            )
        else:
            logger.error(f"MQTT connection failed with code {rc}")

    def _on_disconnect(self, client, userdata, rc):
        self._connected = False
        if rc != 0:
            logger.warning(f"MQTT unexpected disconnect (rc={rc}), will reconnect...")

    def _on_subscribe(self, client, userdata, mid, granted_qos):
        logger.info(f"MQTT subscription ACKed by broker: mid={mid}, granted_qos={granted_qos}")

    def _on_message(self, client, userdata, msg):
        """Decode an MQTT message and queue it (runs in the network thread)."""
        logger.info("MQTT message received on %s: %d bytes", msg.topic, len(msg.payload))
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except ValueError as e:
            logger.error(f"MQTT message JSON decode error: {e}")
            return
        if not isinstance(payload, dict):
            logger.error("MQTT message on %s is not a JSON object", msg.topic)
            return
        self._loop.call_soon_threadsafe(self._inbox.put_nowait, (msg.topic, payload))

    async def _ingest(self):
        """Process messages one at a time, in the order the broker delivered them."""
        while True:
            topic, payload = await self._inbox.get()
            try:
                if topic == settings.MQTT_TOPIC_VITALS:
                    await self._handle_vital(payload)
                elif topic == settings.MQTT_TOPIC_PREDICTIONS:
                    await self._handle_prediction(payload)
            except Exception:
                logger.exception("MQTT handler failed on %s", topic)
            finally:
                self._inbox.task_done()

    async def _handle_vital(self, payload: dict):
        """Validate, persist, check alerts, and broadcast a vital payload."""
        if not self._version_accepted(payload):
            return

        from api.models.mqtt_payload import VitalPayload
        from api.services import database
        from api.services.alert_engine import check_vital_alerts

        try:
            vital = VitalPayload(**payload)
        except Exception as e:
            logger.error(f"Invalid vital payload: {e}")
            return

        vital_dict = vital.model_dump()
        vital_id = await database.insert_vital(vital_dict)
        if vital_id is None:
            # Duplicate timestamp or DB error – skip InfluxDB write and alert
            # creation to avoid time-series duplicates and orphaned alerts.
            logger.info(
                "Vital insert returned None (duplicate or DB error); skipping InfluxDB/alerts"
            )
        else:
            await database.write_vital_to_influx(vital_dict)
            alerts = check_vital_alerts(vital_dict, vital_id)
            for alert in alerts:
                await database.insert_alert(alert)

        if _ws_broadcaster:
            await _ws_broadcaster({"type": "vital", "data": vital_dict})

    async def _handle_prediction(self, payload: dict):
        """Validate, persist, check alerts, and broadcast a prediction payload."""
        from api.models.mqtt_payload import PredictionPayload
        from api.services import database
        from api.services.alert_engine import check_prediction_alerts

        try:
            pred = PredictionPayload(**payload)
        except Exception as e:
            logger.error(f"Invalid prediction payload: {e}")
            return

        pred_dict = pred.model_dump()
        pred_id = await database.insert_prediction(pred_dict)
        if pred_id is None:
            # Duplicate timestamp or DB error – skip InfluxDB write and alert
            # creation to avoid time-series duplicates and orphaned alerts.
            logger.debug(
                "Prediction insert returned None (duplicate or error); skipping InfluxDB/alerts"
            )
        else:
            await database.write_prediction_to_influx(pred_dict)
            alerts = check_prediction_alerts(pred_dict, pred_id)
            for alert in alerts:
                await database.insert_alert(alert)

        if _ws_broadcaster:
            await _ws_broadcaster({"type": "prediction", "data": pred_dict})

    @property
    def is_connected(self) -> bool:
        return self._connected

    def stop(self):
        """Gracefully stop the MQTT client."""
        if self._ingest_task:
            self._ingest_task.cancel()
        if self._client:
            self._client.disconnect()
            self._client.loop_stop()


# Singleton MQTT client instance
mqtt_client = MQTTClient()
