"""Other websites cannot read the API from a visitor's browser."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api.main import app

STREAM = "/api/v1/stream"


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_other_websites_get_no_cors_headers(client):
    response = client.get("/docs", headers={"Origin": "http://other.example"})
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "origin", ["http://other.example", "http://testserver.other.example", "null"]
)
def test_the_stream_refuses_other_websites(client, origin):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(STREAM, headers={"Origin": origin}):
            pass
    assert refused.value.code == 1008


@pytest.mark.parametrize("headers", [{}, {"Origin": "http://testserver:3000"}])
def test_the_stream_accepts_the_dashboard_and_other_programs(client, headers):
    with client.websocket_connect(STREAM, headers=headers) as ws:
        ws.send_text("ping")
        assert ws.receive_text() == "pong"
