"""Unit tests for MQTTClient message handlers."""

import asyncio
import json

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestHandleVitalShortCircuit:
    """When insert_vital returns None (duplicate/error), InfluxDB write and
    alert creation must be skipped to prevent orphaned data."""

    @pytest.mark.asyncio
    async def test_influx_and_alerts_skipped_when_insert_returns_none(self):
        from api.services.mqtt_client import MQTTClient

        client = MQTTClient()
        payload = {
            "version": "3.0.0",
            "timestamp": 1_000_000,
            "hr": 75.0,
            "bp_sys": 120.0,
            "bp_dia": 80.0,
            "o2_sat": 98.0,
            "temperature": 37.0,
            "quality": "good",
            "source": "test",
        }

        with (
            patch("api.services.database.insert_vital", new_callable=AsyncMock, return_value=None),
            patch(
                "api.services.database.write_vital_to_influx", new_callable=AsyncMock
            ) as mock_influx,
            patch("api.services.database.insert_alert", new_callable=AsyncMock) as mock_alert,
        ):
            await client._handle_vital(payload)

        mock_influx.assert_not_called()
        mock_alert.assert_not_called()

    @pytest.mark.asyncio
    async def test_influx_and_alerts_written_when_insert_succeeds(self):
        from api.services.mqtt_client import MQTTClient

        client = MQTTClient()
        payload = {
            "version": "3.0.0",
            "timestamp": 1_000_000,
            "hr": 75.0,
            "bp_sys": 120.0,
            "bp_dia": 80.0,
            "o2_sat": 98.0,
            "temperature": 37.0,
            "quality": "good",
            "source": "test",
        }

        with (
            patch("api.services.database.insert_vital", new_callable=AsyncMock, return_value=42),
            patch(
                "api.services.database.write_vital_to_influx", new_callable=AsyncMock
            ) as mock_influx,
            patch("api.services.database.insert_alert", new_callable=AsyncMock),
        ):
            await client._handle_vital(payload)

        mock_influx.assert_called_once()

    @pytest.mark.asyncio
    async def test_websocket_broadcast_still_fires_on_duplicate(self):
        """Real-time display should still receive the data even if it's a duplicate."""
        from api.services.mqtt_client import MQTTClient, set_ws_broadcaster

        client = MQTTClient()
        payload = {
            "version": "3.0.0",
            "timestamp": 1_000_000,
            "hr": 75.0,
            "bp_sys": 120.0,
            "bp_dia": 80.0,
            "o2_sat": 98.0,
            "temperature": 37.0,
            "quality": "good",
            "source": "test",
        }
        broadcaster = AsyncMock()
        set_ws_broadcaster(broadcaster)

        try:
            with (
                patch(
                    "api.services.database.insert_vital", new_callable=AsyncMock, return_value=None
                ),
                patch("api.services.database.write_vital_to_influx", new_callable=AsyncMock),
                patch("api.services.database.insert_alert", new_callable=AsyncMock),
            ):
                await client._handle_vital(payload)

            broadcaster.assert_called_once()
            assert broadcaster.call_args[0][0]["type"] == "vital"
        finally:
            set_ws_broadcaster(None)  # restore global state


class TestHandlePredictionShortCircuit:
    @pytest.mark.asyncio
    async def test_influx_and_alerts_skipped_when_insert_returns_none(self):
        from api.services.mqtt_client import MQTTClient

        client = MQTTClient()
        payload = {
            "timestamp": 2_000_000,
            "risk_score": 30.0,
            "risk_level": "LOW",
            "confidence": 0.8,
        }

        with (
            patch(
                "api.services.database.insert_prediction", new_callable=AsyncMock, return_value=None
            ),
            patch(
                "api.services.database.write_prediction_to_influx", new_callable=AsyncMock
            ) as mock_influx,
            patch("api.services.database.insert_alert", new_callable=AsyncMock) as mock_alert,
        ):
            await client._handle_prediction(payload)

        mock_influx.assert_not_called()
        mock_alert.assert_not_called()


@pytest.fixture
async def running_client():
    """A started client whose paho client is replaced by a mock."""
    from api.services import mqtt_client as module

    with patch.object(module.mqtt_lib, "Client") as paho:
        client = module.MQTTClient()
        client.start(asyncio.get_running_loop())
        yield client, paho.return_value
        client.stop()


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
