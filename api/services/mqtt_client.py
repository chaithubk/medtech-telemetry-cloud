"""MQTT client service for subscribing to medtech device messages."""

import json
import logging
import asyncio
import time
from functools import partial
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

import paho.mqtt.client as mqtt_lib
from pydantic import ValidationError

from api.config import settings
from api.contract_compat import ACCEPT_NEWER_MINOR, REJECT, check_version
from api.contract_pin import pin_version, vitals_pin_version

logger = logging.getLogger(__name__)

LOG_INTERVAL_S = 60.0
_RECONNECT_DELAY_MAX_S = 30
_STORAGE_RETRY_MIN_S = 1.0
_STORAGE_RETRY_MAX_S = 30.0
# Readings kept in memory while PostgreSQL is down: over a day for one patient at 10 s.
STORAGE_BACKLOG_MAX = 20_000

# (kind, reading, alerts); kind is "vital", "prediction" or "alarm_event"
StorageItem = Tuple[str, dict, List[dict]]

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
        self._storage_queue: "asyncio.Queue[StorageItem]" = asyncio.Queue(STORAGE_BACKLOG_MAX)
        self._storing = 0
        self.storage_dropped = 0
        self._tasks: List[asyncio.Task] = []
        # ADR 0003: a missing or malformed pin stops the service instead of ingesting unchecked.
        self._vitals_pin = vitals_pin_version()
        self._alarms_pin = pin_version("alarms")
        self.version_rejections = 0
        self._last_logged: Dict[str, float] = {}

    def _log_limited(self, level: int, key: str, message: str) -> None:
        """First occurrence per key, then at most once a minute."""
        now = time.monotonic()
        if now - self._last_logged.get(key, -LOG_INTERVAL_S) >= LOG_INTERVAL_S:
            self._last_logged[key] = now
            logger.log(level, message)

    def _version_accepted(self, payload: dict, kind: str, pin: str) -> bool:
        """ADR 0003 rule; unknown newer-MINOR fields are ignored by the model."""
        received = payload.get("version")
        outcome = check_version(received, pin)
        if outcome == REJECT:
            self.version_rejections += 1
            self._log_limited(
                logging.ERROR,
                f"reject:{kind}:{received!r}",
                f"{kind} version {received!r} not accepted by pin {pin} "
                "(reason=version); dropped",
            )
            return False
        if outcome == ACCEPT_NEWER_MINOR:
            self._log_limited(
                logging.WARNING,
                f"newer:{kind}:{received}",
                f"{kind} version {received} is newer than pin {pin}; unknown fields ignored",
            )
        return True

    def start(self, loop: asyncio.AbstractEventLoop):
        """Start the ingest task and the MQTT network thread.

        The network thread retries the first connection too, so the API may start
        before the broker.
        """
        self._loop = loop
        self._inbox = asyncio.Queue()
        self._tasks = [loop.create_task(self._ingest()), loop.create_task(self._store())]

        # A persistent session and QoS 1: the broker queues readings while the API is away.
        # After a broker restart a device can reconnect and resend its backlog first.
        self._client = mqtt_lib.Client(client_id=settings.MQTT_CLIENT_ID, clean_session=False)
        if settings.MQTT_USERNAME:
            self._client.username_pw_set(settings.MQTT_USERNAME, settings.MQTT_PASSWORD)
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
            for topic in (
                settings.MQTT_TOPIC_VITALS,
                settings.MQTT_TOPIC_PREDICTIONS,
                settings.MQTT_TOPIC_ALARM_EVENTS,
            ):
                rc, mid = client.subscribe(topic, qos=1)
                logger.info(f"Subscribed to {topic} (rc={rc},mid={mid})")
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
                elif topic == settings.MQTT_TOPIC_ALARM_EVENTS:
                    await self._handle_alarm_event(payload)
            except Exception:
                logger.exception("MQTT handler failed on %s", topic)
            finally:
                self._inbox.task_done()

    async def _handle_vital(self, payload: dict):
        """Validate a vital payload, check alerts, and pass both on."""
        if not self._version_accepted(payload, "Vital", self._vitals_pin):
            return

        from api.models.mqtt_payload import VitalPayload
        from api.services.alert_engine import check_vital_alerts

        try:
            vital = VitalPayload(**payload)
        except Exception as e:
            logger.error(f"Invalid vital payload: {e}")
            return

        vital_dict = vital.model_dump()
        await self._publish_reading("vital", vital_dict, check_vital_alerts(vital_dict))

    async def _handle_prediction(self, payload: dict):
        """Validate a prediction payload, check alerts, and pass both on."""
        from api.models.mqtt_payload import PredictionPayload
        from api.services.alert_engine import check_prediction_alerts

        try:
            pred = PredictionPayload(**payload)
        except Exception as e:
            logger.error(f"Invalid prediction payload: {e}")
            return

        pred_dict = pred.model_dump()
        await self._publish_reading("prediction", pred_dict, check_prediction_alerts(pred_dict))

    async def _handle_alarm_event(self, payload: dict):
        """Record an alarm transition the device reports. The cloud decides nothing here."""
        if not self._version_accepted(payload, "Alarm event", self._alarms_pin):
            return

        from api.models.mqtt_payload import AlarmEventPayload

        try:
            event = AlarmEventPayload(**payload)
        except ValidationError as e:
            # Not the error itself: it quotes the payload.
            problems = [(*error["loc"], error["type"]) for error in e.errors()]
            logger.error("Invalid alarm event dropped: %s", problems)
            return

        await self._publish_reading("alarm_event", event.model_dump(), [])

    async def _publish_reading(self, kind: str, reading: dict, alerts: List[dict]) -> None:
        """Show a reading and its alerts at once; storage follows and may take its time."""
        self._queue_for_storage((kind, reading, alerts))
        if _ws_broadcaster:
            await _ws_broadcaster({"type": kind, "data": reading})
            for alert in alerts:
                await _ws_broadcaster({"type": "alert", "data": alert})

    def _queue_for_storage(self, item: StorageItem) -> None:
        if self._storage_queue.full():
            self._storage_queue.get_nowait()
            self._storage_queue.task_done()
            self.storage_dropped += 1
            self._log_limited(
                logging.ERROR,
                "storage-full",
                f"Storage backlog is full; dropped the oldest reading ({self.storage_dropped} so far)",
            )
        self._storage_queue.put_nowait(item)

    async def _store(self):
        """Write readings in order, waiting out a database outage."""
        from api.services import database

        await self._until_available(database.upgrade_schema)
        while True:
            kind, reading, alerts = await self._storage_queue.get()
            self._storing = 1
            try:
                await self._until_available(partial(self._store_reading, kind, reading, alerts))
            finally:
                self._storing = 0
                self._storage_queue.task_done()

    async def _until_available(self, write: Callable[[], Awaitable]) -> None:
        """Retry ``write`` while PostgreSQL is unreachable. Any other failure is logged."""
        from api.services import database

        delay = _STORAGE_RETRY_MIN_S
        while True:
            try:
                await write()
                return
            except database.StorageUnavailable as e:
                self._log_limited(
                    logging.ERROR, "storage-down", f"PostgreSQL unreachable ({e}); will retry"
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, _STORAGE_RETRY_MAX_S)
            except Exception:
                logger.exception("Storage write failed; not retried")
                return

    async def _store_reading(self, kind: str, reading: dict, alerts: List[dict]) -> None:
        from api.services import database

        if kind == "alarm_event":
            if await database.insert_alarm_event(reading) is None:
                logger.info("Duplicate alarm_event ignored")
            return
        if kind == "vital":
            insert, write_to_influx = database.insert_vital, database.write_vital_to_influx
        else:
            insert, write_to_influx = (
                database.insert_prediction,
                database.write_prediction_to_influx,
            )
        try:
            row_id = await insert(reading, alerts)
        except database.StorageUnavailable:
            raise
        except database.StorageError as e:
            # The reading is lost, but what it warned about must not be.
            logger.error("Could not store %s, storing its alerts alone: %s", kind, e)
            for alert in alerts:
                await self._until_available(partial(database.insert_alert, alert))
            return
        if row_id is None:
            logger.info("Duplicate %s ignored", kind)
            return
        await write_to_influx(reading)

    @property
    def storage_backlog(self) -> int:
        """Readings received but not yet stored."""
        return self._storage_queue.qsize() + self._storing

    @property
    def is_connected(self) -> bool:
        return self._connected

    def stop(self):
        """Gracefully stop the MQTT client."""
        for task in self._tasks:
            task.cancel()
        if self._client:
            self._client.disconnect()
            self._client.loop_stop()


# Singleton MQTT client instance
mqtt_client = MQTTClient()
