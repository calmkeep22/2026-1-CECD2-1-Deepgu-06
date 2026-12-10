import json

import httpx
import pytest

from app.clients.backend_callback_client import BackendCallbackClient
from app.clients.mediamtx_client import MediaMtxClient, MediaMTXProbeError


def test_mediamtx_client_uses_online_status():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v3/paths/get/live/stream-test")
        return httpx.Response(
            200,
            json={"online": True, "ready": False},
            request=request,
        )

    client = MediaMtxClient(transport=httpx.MockTransport(handler))

    assert client.is_path_active("stream-test") is True


def test_mediamtx_client_rejects_authentication_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, request=request)

    client = MediaMtxClient(transport=httpx.MockTransport(handler))

    with pytest.raises(MediaMTXProbeError, match="HTTP 401"):
        client.is_path_active("stream-test")


def test_mediamtx_client_returns_false_for_missing_path():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, request=request)

    client = MediaMtxClient(transport=httpx.MockTransport(handler))

    assert client.is_path_active("stream-test") is False


def test_backend_callback_client_sends_signed_operation_payload():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200, request=request)

    client = BackendCallbackClient(transport=httpx.MockTransport(handler))

    delivered = client.send_stream_status(
        callback_url="http://backend/internal/streams/callback",
        camera_id="camera-01",
        status="RUNNING",
        hls_url="/live/stream-01/index.m3u8",
        operation_id="operation-01",
        operation_version=3,
    )

    request = captured["request"]
    payload = json.loads(request.content)
    assert delivered is True
    assert payload["operation_id"] == "operation-01"
    assert payload["operation_version"] == 3
    assert request.headers["X-Internal-Signature"]


def test_backend_callback_client_returns_false_for_backend_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request)

    client = BackendCallbackClient(transport=httpx.MockTransport(handler))

    delivered = client.send_stream_status(
        callback_url="http://backend/internal/streams/callback",
        camera_id="camera-01",
        status="RUNNING",
        hls_url="/live/stream-01/index.m3u8",
    )

    assert delivered is False
