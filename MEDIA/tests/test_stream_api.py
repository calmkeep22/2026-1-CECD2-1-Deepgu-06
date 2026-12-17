from app.api import stream as stream_api
from app.registry.operation_result_store import IdempotencyConflict
from app.registry.stream_registry import StreamRegistryUnavailable


def test_start_stream_builds_rtmp_url(client, monkeypatch):
    received = {}

    def fake_start(camera_id, input_url, callback_url):
        received.update(
            camera_id=camera_id,
            input_url=input_url,
            callback_url=callback_url,
        )
        return {
            "camera_id": camera_id,
            "status": "STARTING",
            "running": False,
            "hls_url": "/live/stream-01/index.m3u8",
        }

    monkeypatch.setattr(stream_api, "start_hls_stream", fake_start)

    response = client.post(
        "/streams/camera-01/start",
        json={
            "stream_key": "stream-01",
            "callback_url": "http://backend/internal/streams/callback",
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "STARTING"
    assert received["camera_id"] == "camera-01"
    assert received["input_url"].endswith("/stream/stream-01")
    assert received["callback_url"] == "http://backend/internal/streams/callback"


def test_stop_stream_returns_service_result(client, monkeypatch):
    monkeypatch.setattr(
        stream_api,
        "stop_hls_stream",
        lambda camera_id: {
            "camera_id": camera_id,
            "status": "STOPPED",
            "running": False,
        },
    )

    response = client.post("/streams/camera-01/stop")

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "STOPPED"


def test_start_stream_maps_value_error_to_bad_request(client, monkeypatch):
    def raise_invalid(*args, **kwargs):
        raise ValueError("invalid stream key")

    monkeypatch.setattr(stream_api, "start_hls_stream", raise_invalid)

    response = client.post(
        "/streams/camera-01/start",
        json={"stream_key": "invalid"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid stream key"


def test_start_stream_maps_registry_failure_to_service_unavailable(client, monkeypatch):
    def raise_unavailable(*args, **kwargs):
        raise StreamRegistryUnavailable("shared stream registry is unavailable")

    monkeypatch.setattr(stream_api, "start_hls_stream", raise_unavailable)

    response = client.post(
        "/streams/camera-01/start",
        json={"stream_key": "stream-01"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "shared stream registry is unavailable"


def test_start_stream_maps_idempotency_conflict(client, monkeypatch):
    def raise_conflict(*args, **kwargs):
        raise IdempotencyConflict(
            "operation_id was already used for a different request"
        )

    monkeypatch.setattr(stream_api, "start_hls_stream", raise_conflict)

    response = client.post(
        "/streams/camera-01/start",
        json={
            "stream_key": "stream-01",
            "operation_id": "operation-01",
            "operation_version": 1,
        },
    )

    assert response.status_code == 409
    assert "different request" in response.json()["detail"]


def test_demo_start_launches_on_demand_publisher(monkeypatch):
    launched = []
    monkeypatch.setattr(stream_api, "is_demo_camera", lambda camera_id: True)
    monkeypatch.setattr(stream_api.settings, "demo_stream_key", "demo-key")
    monkeypatch.setattr(stream_api, "ensure_demo_publisher", lambda camera_id: launched.append(camera_id))
    monkeypatch.setattr(
        stream_api,
        "start_hls_stream",
        lambda **kwargs: {
            "camera_id": kwargs["camera_id"],
            "status": "STARTING",
            "running": False,
            "hls_url": "/live/demo-key/index.m3u8",
        },
    )

    response = stream_api.start_stream(
        "demo",
        stream_api.StartStreamRequest(
            stream_key="demo-key",
            callback_url="http://backend/callback",
        ),
    )

    assert response.data["status"] == "STARTING"
    assert launched == ["demo"]


def test_demo_heartbeat_keeps_publisher_alive(monkeypatch):
    monkeypatch.setattr(stream_api, "is_demo_camera", lambda camera_id: True)
    monkeypatch.setattr(
        stream_api,
        "heartbeat_demo_publisher",
        lambda camera_id: {"managed": True, "running": True, "pid": 123},
    )

    response = stream_api.demo_heartbeat("demo")

    assert response.data["running"] is True
