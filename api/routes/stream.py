"""WebSocket streaming endpoint for real-time vital and prediction updates."""

import asyncio
import json
import logging
from typing import Set
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from api.services import mqtt_client as mqtt_service

logger = logging.getLogger(__name__)
router = APIRouter()

# Messages are processed one at a time, so a stalled browser must not hold up the rest.
SEND_TIMEOUT_S = 2.0

# Set of all currently-connected WebSocket clients
_clients: Set[WebSocket] = set()


async def broadcast(message: dict):
    """Send a JSON message to every connected WebSocket client."""
    if not _clients:
        return
    payload = json.dumps(message, default=str)
    disconnected = set()
    for ws in list(_clients):
        try:
            await asyncio.wait_for(ws.send_text(payload), timeout=SEND_TIMEOUT_S)
        except Exception:
            disconnected.add(ws)
    _clients.difference_update(disconnected)


def setup_broadcaster():
    """Register broadcast function with the MQTT client service."""
    mqtt_service.set_ws_broadcaster(broadcast)


def _is_same_host(websocket: WebSocket) -> bool:
    """Refuse other websites: browsers send Origin and do not apply CORS to WebSockets.

    Ports are not compared because the dashboard proxy forwards the host name only.
    """
    origin = websocket.headers.get("origin")
    if origin is None:
        return True  # not a browser
    return urlsplit(origin).hostname == websocket.url.hostname


@router.websocket("/stream")
async def websocket_stream(websocket: WebSocket):
    """Real-time WebSocket stream delivering vitals and predictions as they arrive via MQTT."""
    if not _is_same_host(websocket):
        logger.warning("Refused a WebSocket from another website")
        await websocket.close(code=1008)
        return
    await websocket.accept()
    _clients.add(websocket)
    logger.info(f"WebSocket client connected. Total clients: {len(_clients)}")
    try:
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                if data == "ping":
                    await websocket.send_text("pong")
            except asyncio.TimeoutError:
                if websocket not in _clients:
                    break  # dropped by broadcast(); close so that the browser reconnects
                # Send keepalive ping to detect stale connections
                try:
                    await websocket.send_text(json.dumps({"type": "ping"}))
                except Exception:
                    break
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        _clients.discard(websocket)
        logger.info(f"WebSocket client removed. Total clients: {len(_clients)}")
