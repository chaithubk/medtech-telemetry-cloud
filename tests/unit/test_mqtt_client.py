"""Unit tests for MQTTClient message handlers."""

import asyncio
import json

import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from api.contract_pin import pin_version, vitals_pin_version
from api.services.database import StorageError, StorageUnavailable

PIN = vitals_pin_version()


VITAL = {"version": PIN, "patient_id": "A", "timestamp": 1_000_000, "o2_sat": 50.0}
PREDICTION = {
    "patient_id": "A",
    "timestamp_ms": 2_000_000,
    "risk_score": 90.0,
    "risk_level": "HIGH",
    "confidence": 0.9,
}


@pytest.fixture
async def running_client():
    """A started client whose paho client is replaced by a mock."""
    from api.services import mqtt_client as module

    with patch.object(module.mqtt_lib, "Client") as paho, patch(
        "api.services.database.upgrade_schema", new_callable=AsyncMock
    ):
        client = module.MQTTClient()
        client.start(asyncio.get_running_loop())
        yield client, paho.return_value
        client.stop()


@pytest.fixture
def storage(monkeypatch):
    """Mocked database writes; no retry delay."""
    from api.services import database
    from api.services import mqtt_client as module

    monkeypatch.setattr(module, "_STORAGE_RETRY_MIN_S", 0)
    mocks = SimpleNamespace(
        insert_vital=AsyncMock(return_value=42),
        insert_prediction=AsyncMock(return_value=7),
        insert_alert=AsyncMock(return_value=1),
        insert_alarm_event=AsyncMock(return_value=1),
        write_vital_to_influx=AsyncMock(),
        write_prediction_to_influx=AsyncMock(),
    )
    for name, mock in vars(mocks).items():
        monkeypatch.setattr(database, name, mock)
    return mocks


@pytest.fixture
def broadcast():
    from api.services.mqtt_client import set_ws_broadcaster

    sent = AsyncMock()
    set_ws_broadcaster(sent)
    yield sent
    set_ws_broadcaster(None)


async def _drain(client):
    await asyncio.sleep(0)
    await client._inbox.join()
    await client._storage_queue.join()


def _deliver(client, topic, payload):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    client._on_message(None, None, MagicMock(topic=topic, payload=raw))


class TestStart:
    async def test_first_connection_is_left_to_the_retrying_loop(self, running_client):
        _, paho = running_client
        paho.connect_async.assert_called_once()
        paho.loop_start.assert_called_once_with()
        paho.connect.assert_not_called()

    async def test_connects_to_a_broker_that_starts_later(self, monkeypatch):
        """Real paho client: connections are refused until the socket listens."""
        import socket

        from api.services import mqtt_client as module

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        monkeypatch.setattr(module.settings, "MQTT_BROKER", "127.0.0.1")
        monkeypatch.setattr(module.settings, "MQTT_PORT", listener.getsockname()[1])
        client = module.MQTTClient()
        client.start(asyncio.get_running_loop())
        try:
            await asyncio.sleep(0.3)
            assert not client.is_connected
            listener.listen(1)
            listener.settimeout(10)
            conn, _ = await asyncio.to_thread(listener.accept)
            conn.sendall(b"\x20\x02\x00\x00")  # CONNACK, accepted
            for _ in range(50):
                if client.is_connected:
                    break
                await asyncio.sleep(0.1)
            assert client.is_connected
        finally:
            client.stop()
            listener.close()


class TestIngest:
    async def test_messages_are_handled_in_arrival_order(self, running_client):
        client, _ = running_client
        handled = []

        async def slow_first(payload):
            await asyncio.sleep(0.05 if payload["n"] == 0 else 0)
            handled.append(payload["n"])

        with patch.object(client, "_handle_vital", side_effect=slow_first):
            for n in range(5):
                _deliver(client, "medtech/vitals/latest", {"n": n})
            await asyncio.sleep(0)
            await client._inbox.join()
        assert handled == [0, 1, 2, 3, 4]

    async def test_a_failing_or_malformed_message_does_not_stop_ingest(self, running_client):
        client, _ = running_client
        with patch.object(client, "_handle_prediction", side_effect=[RuntimeError("boom"), None]):
            for payload in (b"{bad", b"[]", b"\xff", {}, {}):
                _deliver(client, "medtech/predictions/sepsis", payload)
            await asyncio.sleep(0)
            await client._inbox.join()
            assert client._handle_prediction.call_count == 2

    async def test_payload_is_not_logged(self, running_client, caplog):
        client, _ = running_client
        caplog.set_level("INFO")
        with patch.object(client, "_handle_vital", new_callable=AsyncMock):
            _deliver(client, "medtech/vitals/latest", {"patient_id": "PATIENT-X"})
            await asyncio.sleep(0)
            await client._inbox.join()
        assert "MQTT message received" in caplog.text
        assert "PATIENT-X" not in caplog.text


VITALS_TOPIC = "medtech/vitals/latest"
PREDICTIONS_TOPIC = "medtech/predictions/sepsis"
ALARM_EVENTS_TOPIC = "medtech/alarms/events"


class TestStorage:
    @pytest.mark.parametrize(
        "topic,payload,insert,influx,alert_type",
        [
            (VITALS_TOPIC, VITAL, "insert_vital", "write_vital_to_influx", "o2_sat_low"),
            (
                PREDICTIONS_TOPIC,
                PREDICTION,
                "insert_prediction",
                "write_prediction_to_influx",
                "sepsis_risk_high",
            ),
        ],
    )
    async def test_reading_is_stored_with_its_alert(
        self, running_client, storage, topic, payload, insert, influx, alert_type
    ):
        client, _ = running_client
        _deliver(client, topic, payload)
        await _drain(client)
        reading, alerts = getattr(storage, insert).await_args.args
        assert reading["patient_id"] == "A"
        assert [(a["alert_type"], a["patient_id"]) for a in alerts] == [(alert_type, "A")]
        getattr(storage, influx).assert_awaited_once()

    async def test_alert_is_stored_even_if_the_reading_cannot_be(self, running_client, storage):
        client, _ = running_client
        storage.insert_vital.side_effect = StorageError("bad row")
        _deliver(client, VITALS_TOPIC, VITAL)
        await _drain(client)
        storage.insert_alert.assert_awaited_once()
        alert = storage.insert_alert.await_args.args[0]
        assert (alert["alert_type"], alert["patient_id"]) == ("o2_sat_low", "A")
        storage.write_vital_to_influx.assert_not_awaited()

    async def test_readings_are_kept_and_stored_in_order_after_an_outage(
        self, running_client, storage
    ):
        client, _ = running_client
        down = StorageUnavailable("OperationalError")
        storage.insert_vital.side_effect = [down, down, 1, 2]
        for ts in (1, 2):
            _deliver(client, VITALS_TOPIC, {**VITAL, "timestamp": ts})
        await _drain(client)
        stored = [c.args[0]["timestamp"] for c in storage.insert_vital.await_args_list]
        assert stored == [1, 1, 1, 2]
        assert client.storage_backlog == 0

    async def test_duplicate_raises_no_second_alert(self, running_client, storage):
        client, _ = running_client
        storage.insert_vital.return_value = None
        _deliver(client, VITALS_TOPIC, VITAL)
        await _drain(client)
        storage.insert_alert.assert_not_awaited()
        storage.write_vital_to_influx.assert_not_awaited()

    async def test_live_stream_and_alerts_do_not_wait_for_storage(
        self, running_client, storage, broadcast
    ):
        client, _ = running_client
        storage_stuck = asyncio.Event()

        async def stuck(*_):
            await storage_stuck.wait()

        storage.insert_vital.side_effect = stuck
        for ts in (1, 2):
            _deliver(client, VITALS_TOPIC, {**VITAL, "timestamp": ts})
        await asyncio.sleep(0)
        await client._inbox.join()
        sent = [c.args[0]["type"] for c in broadcast.await_args_list]
        assert sent == ["vital", "alert", "vital", "alert"]
        assert client.storage_backlog == 2
        storage_stuck.set()

    async def test_backlog_is_bounded_and_keeps_the_newest(self, storage):
        from api.services.mqtt_client import MQTTClient

        client = MQTTClient()
        client._storage_queue = asyncio.Queue(2)
        for ts in (1, 2, 3):
            await client._handle_vital({**VITAL, "timestamp": ts})
        kept = [client._storage_queue.get_nowait()[1]["timestamp"] for _ in range(2)]
        assert kept == [2, 3] and client.storage_dropped == 1


class TestAlarmEvents:
    @staticmethod
    def _event(sequence=1, **changes):
        return {
            "version": pin_version("alarms"),
            "writer_session_id": "edge-1",
            "sequence": sequence,
            "timestamp_ms": 1_000 + sequence,
            "event": "RAISED",
            "alarm_id": "a-1",
            "condition": "SPO2_LOW",
            "priority": "HIGH",
            "patient_id": "PATIENT-X",
            "ack_id": None,
            "actor_id": None,
            "reason": None,
            **changes,
        }

    async def test_event_is_shown_and_stored_unchanged(self, running_client, storage, broadcast):
        client, _ = running_client
        event = self._event()
        _deliver(client, ALARM_EVENTS_TOPIC, event)
        await _drain(client)
        broadcast.assert_awaited_once_with({"type": "alarm_event", "data": event})
        storage.insert_alarm_event.assert_awaited_once_with(event)

    async def test_events_wait_out_a_database_outage_in_order(self, running_client, storage):
        client, _ = running_client
        down = StorageUnavailable("OperationalError")
        storage.insert_alarm_event.side_effect = [down, 1, 2]
        for sequence in (1, 2):
            _deliver(client, ALARM_EVENTS_TOPIC, self._event(sequence))
        await _drain(client)
        stored = [c.args[0]["sequence"] for c in storage.insert_alarm_event.await_args_list]
        assert stored == [1, 1, 2]

    @pytest.mark.parametrize("change", [{"version": "2.0.0"}, {"event": "SILENCED"}])
    async def test_invalid_event_is_dropped_without_logging_it(
        self, running_client, storage, broadcast, caplog, change
    ):
        client, _ = running_client
        _deliver(client, ALARM_EVENTS_TOPIC, self._event(**change))
        await _drain(client)
        storage.insert_alarm_event.assert_not_awaited()
        broadcast.assert_not_awaited()
        assert "dropped" in caplog.text and "PATIENT-X" not in caplog.text


class TestBroadcast:
    async def test_stalled_client_is_dropped_and_others_are_served(self, monkeypatch):
        from api.routes import stream

        async def never(_):
            await asyncio.sleep(3600)

        stalled, healthy = MagicMock(send_text=never), MagicMock(send_text=AsyncMock())
        monkeypatch.setattr(stream, "SEND_TIMEOUT_S", 0.05)
        monkeypatch.setattr(stream, "_clients", {stalled, healthy})
        await stream.broadcast({"type": "vital"})
        healthy.send_text.assert_awaited_once()
        assert stream._clients == {healthy}


async def test_broker_keeps_readings_while_the_api_is_away(running_client):
    """The broker only queues for a named, persistent session subscribed with QoS 1."""
    from api.services import mqtt_client as module

    client, paho = running_client
    paho.subscribe.return_value = (0, 1)
    client._on_connect(paho, None, {}, 0)

    module.mqtt_lib.Client.assert_called_once_with(
        client_id="medtech-telemetry-cloud", clean_session=False
    )
    assert [c.kwargs for c in paho.subscribe.call_args_list] == [{"qos": 1}] * 3
    assert "medtech/alarms/events" in [c.args[0] for c in paho.subscribe.call_args_list]
