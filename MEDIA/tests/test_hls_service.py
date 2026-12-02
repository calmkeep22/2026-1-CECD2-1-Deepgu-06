import pytest

from app.services import hls_service


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self.payload = payload or {}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = hls_service.httpx.Request("GET", "http://mediamtx:9997")
            response = hls_service.httpx.Response(self.status_code, request=request)
            raise hls_service.httpx.HTTPStatusError(
                "request failed",
                request=request,
                response=response,
            )

    def json(self):
        return self.payload


def test_check_active_uses_online_status(monkeypatch):
    monkeypatch.setattr(
        hls_service.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse({"online": True, "ready": False}),
    )

    assert hls_service._check_active("stream-test") is True


def test_check_active_raises_on_authentication_error(monkeypatch):
    monkeypatch.setattr(
        hls_service.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=401),
    )

    with pytest.raises(hls_service.MediaMTXProbeError, match="HTTP 401"):
        hls_service._check_active("stream-test")


def test_check_active_returns_false_when_path_does_not_exist(monkeypatch):
    monkeypatch.setattr(
        hls_service.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=404),
    )

    assert hls_service._check_active("stream-test") is False


def test_start_hls_stream_registers_starting_stream(monkeypatch):
    camera_id = "camera-test-01"
    stream_key = "stream-test-01"

    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)

    result = hls_service.start_hls_stream(
        camera_id=camera_id,
        input_url=f"rtmp://localhost/live/{stream_key}",
    )
    status = hls_service.get_stream_status(camera_id)

    assert result["camera_id"] == camera_id
    assert result["status"] == "STARTING"
    assert result["running"] is False
    assert result["hls_url"] == f"/live/{stream_key}/index.m3u8"

    assert status["camera_id"] == camera_id
    assert status["status"] == "STARTING"
    assert status["running"] is False


def test_start_hls_stream_returns_running_for_active_path(monkeypatch):
    monkeypatch.setattr(hls_service, "_check_active", lambda _: True)

    result = hls_service.start_hls_stream(
        camera_id="camera-02",
        input_url="rtmp://localhost/live/stream-02",
    )

    assert result["status"] == "RUNNING"
    assert result["running"] is True


def test_status_uses_stream_key_hint_after_registry_loss(monkeypatch):
    checked = []
    monkeypatch.setattr(
        hls_service,
        "_check_active",
        lambda stream_key: checked.append(stream_key) or True,
    )

    status = hls_service.get_stream_status(
        "camera-id",
        stream_key_hint="different-stream-key",
    )

    assert checked == ["different-stream-key"]
    assert status["status"] == "RUNNING"
    assert status["hls_url"] == "/live/different-stream-key/index.m3u8"


def test_stop_hls_stream_removes_entry_and_sends_callback(monkeypatch):
    callbacks = []
    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args),
    )
    hls_service.start_hls_stream(
        camera_id="camera-03",
        input_url="rtmp://localhost/live/stream-03",
        callback_url="http://backend/internal/streams/callback",
    )

    result = hls_service.stop_hls_stream("camera-03")
    status = hls_service.get_stream_status("camera-03")

    assert result["status"] == "STOPPED"
    assert status["status"] == "STOPPED"
    assert callbacks == [
        (
            "http://backend/internal/streams/callback",
            "camera-03",
            "STOPPED",
            "/live/stream-03/index.m3u8",
        )
    ]


def test_hook_event_updates_once_and_is_idempotent(monkeypatch):
    callbacks = []
    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args),
    )
    hls_service.start_hls_stream(
        camera_id="camera-hook",
        input_url="rtmp://localhost/live/stream-hook",
        callback_url="http://backend/internal/streams/callback",
    )

    first = hls_service.handle_mediamtx_event("live/stream-hook", "online")
    duplicate = hls_service.handle_mediamtx_event("live/stream-hook", "online")
    offline = hls_service.handle_mediamtx_event("live/stream-hook", "offline")

    assert first["matched_streams"] == 1
    assert duplicate["matched_streams"] == 0
    assert offline["matched_streams"] == 1
    assert [callback[2] for callback in callbacks] == ["RUNNING", "STARTING"]
