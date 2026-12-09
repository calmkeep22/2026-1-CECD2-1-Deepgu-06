import httpx
import pytest

from app.clients.media_server_client import MediaServerClient
from app.core.exceptions import AppException
from app.schemas.stream import MediaStartRequest, MediaStopRequest


@pytest.mark.asyncio
async def test_media_client_parses_successful_start_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/streams/camera-01/start"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "status": "STARTING",
                    "hls_url": "/live/stream-01/index.m3u8",
                },
            },
            request=request,
        )

    client = MediaServerClient(transport=httpx.MockTransport(handler))

    response = await client.start_stream(
        MediaStartRequest(
            camera_id="camera-01",
            stream_key="stream-01",
            callback_url="http://backend/internal/streams/callback",
        )
    )

    assert response.success is True
    assert response.data.status == "STARTING"
    assert response.data.hls_url == "/live/stream-01/index.m3u8"


@pytest.mark.asyncio
async def test_media_client_maps_timeout_to_gateway_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("media server timeout", request=request)

    client = MediaServerClient(transport=httpx.MockTransport(handler))

    with pytest.raises(AppException) as exc_info:
        await client.start_stream(
            MediaStartRequest(camera_id="camera-01", stream_key="stream-01")
        )

    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "MEDIA_SERVER_START_FAILED"


@pytest.mark.asyncio
async def test_media_client_rejects_success_false_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": False,
                "data": {
                    "status": "FAILED",
                    "hls_url": "/live/stream-01/index.m3u8",
                },
            },
            request=request,
        )

    client = MediaServerClient(transport=httpx.MockTransport(handler))

    with pytest.raises(AppException) as exc_info:
        await client.start_stream(
            MediaStartRequest(camera_id="camera-01", stream_key="stream-01")
        )

    assert exc_info.value.code == "MEDIA_SERVER_START_FAILED"


@pytest.mark.asyncio
async def test_media_client_sends_stream_key_when_reading_status():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "status": "RUNNING",
                    "hls_url": "/live/different-key/index.m3u8",
                    "running": True,
                    "playlist_exists": True,
                    "playlist_ready": True,
                    "playlist_path": None,
                },
            },
            request=request,
        )

    client = MediaServerClient(transport=httpx.MockTransport(handler))

    response = await client.get_stream_status("camera-01", "different-key")

    assert response.data.status == "RUNNING"
    assert captured["request"].url.params["stream_key"] == "different-key"


@pytest.mark.asyncio
async def test_media_client_uses_shared_error_mapping_for_stop():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="media unavailable", request=request)

    client = MediaServerClient(transport=httpx.MockTransport(handler))

    with pytest.raises(AppException) as exc_info:
        await client.stop_stream(MediaStopRequest(camera_id="camera-01"))

    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "MEDIA_SERVER_STOP_FAILED"
    assert "503" in exc_info.value.message
