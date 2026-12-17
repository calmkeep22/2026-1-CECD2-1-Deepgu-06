import pytest

from app.clients.mediamtx_client import MediaMTXProbeError
from app.registry.operation_result_store import IdempotencyConflict
from app.services import hls_service


@pytest.fixture(autouse=True)
def clear_registry():
    hls_service._stream_registry.reset()
    hls_service._operation_result_store.reset()
    yield
    hls_service._stream_registry.reset()
    hls_service._operation_result_store.reset()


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


def test_duplicate_start_operation_returns_cached_result(monkeypatch):
    probes = []
    monkeypatch.setattr(
        hls_service,
        "_check_active",
        lambda stream_key: probes.append(stream_key) or False,
    )

    first = hls_service.start_hls_stream(
        camera_id="camera-idempotent",
        input_url="rtmp://localhost/live/stream-idempotent",
        operation_id="operation-start-01",
        operation_version=1,
    )
    duplicate = hls_service.start_hls_stream(
        camera_id="camera-idempotent",
        input_url="rtmp://localhost/live/stream-idempotent",
        operation_id="operation-start-01",
        operation_version=1,
    )

    assert duplicate == first
    assert probes == ["stream-idempotent"]


def test_operation_id_reuse_with_different_request_is_rejected(monkeypatch):
    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)
    hls_service.start_hls_stream(
        camera_id="camera-conflict",
        input_url="rtmp://localhost/live/stream-original",
        operation_id="operation-conflict-01",
        operation_version=1,
    )

    with pytest.raises(IdempotencyConflict):
        hls_service.start_hls_stream(
            camera_id="camera-conflict",
            input_url="rtmp://localhost/live/stream-changed",
            operation_id="operation-conflict-01",
            operation_version=1,
        )


def test_failed_start_operation_can_be_retried(monkeypatch):
    attempts = iter([MediaMTXProbeError("temporary failure"), False])

    def check_active(_):
        result = next(attempts)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(hls_service, "_check_active", check_active)
    request = {
        "camera_id": "camera-retry-operation",
        "input_url": "rtmp://localhost/live/stream-retry-operation",
        "operation_id": "operation-retry-01",
        "operation_version": 1,
    }

    with pytest.raises(MediaMTXProbeError):
        hls_service.start_hls_stream(**request)

    result = hls_service.start_hls_stream(**request)

    assert result["status"] == "STARTING"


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
        lambda *args: callbacks.append(args) or True,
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


def test_duplicate_stop_operation_sends_callback_once(monkeypatch):
    callbacks = []
    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args) or True,
    )
    hls_service.start_hls_stream(
        camera_id="camera-stop-idempotent",
        input_url="rtmp://localhost/live/stream-stop-idempotent",
        callback_url="http://backend/internal/streams/callback",
    )

    first = hls_service.stop_hls_stream(
        "camera-stop-idempotent",
        operation_id="operation-stop-01",
        operation_version=2,
    )
    duplicate = hls_service.stop_hls_stream(
        "camera-stop-idempotent",
        operation_id="operation-stop-01",
        operation_version=2,
    )

    assert duplicate == first
    assert len(callbacks) == 1


def test_hook_event_updates_once_and_is_idempotent(monkeypatch):
    callbacks = []
    active = False
    monkeypatch.setattr(hls_service, "_check_active", lambda _: active)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args) or True,
    )
    hls_service.start_hls_stream(
        camera_id="camera-hook",
        input_url="rtmp://localhost/live/stream-hook",
        callback_url="http://backend/internal/streams/callback",
    )

    active = True
    first = hls_service.handle_mediamtx_event("live/stream-hook", "online")
    duplicate = hls_service.handle_mediamtx_event("live/stream-hook", "online")
    active = False
    offline = hls_service.handle_mediamtx_event("live/stream-hook", "offline")

    assert first["matched_streams"] == 1
    assert duplicate["matched_streams"] == 0
    assert offline["matched_streams"] == 1
    assert [callback[2] for callback in callbacks] == ["RUNNING", "STARTING"]


def test_failed_hook_callback_is_retried_by_reconciliation(monkeypatch):
    deliveries = iter([False, True])
    callbacks = []
    monkeypatch.setattr(hls_service, "_check_active", lambda _: False)
    monkeypatch.setattr(hls_service.random, "uniform", lambda *_: 0.0)
    monkeypatch.setattr(hls_service.settings, "callback_retry_base_seconds", 1.0)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args) or next(deliveries),
    )
    hls_service.start_hls_stream(
        camera_id="camera-retry",
        input_url="rtmp://localhost/live/stream-retry",
        callback_url="http://backend/internal/streams/callback",
    )

    monkeypatch.setattr(hls_service, "_check_active", lambda _: True)
    hls_service.handle_mediamtx_event("live/stream-retry", "online")

    entry = hls_service._stream_registry.get("camera-retry")
    assert entry is not None
    assert entry.observed_status == "RUNNING"
    assert entry.delivered_status == "STARTING"
    assert entry.retry_count == 1

    hls_service.reconcile_registered_streams(now=entry.next_retry_at)

    entry = hls_service._stream_registry.get("camera-retry")
    assert entry is not None
    assert entry.delivered_status == "RUNNING"
    assert entry.retry_count == 0
    assert [callback[2] for callback in callbacks] == ["RUNNING", "RUNNING"]


def test_late_offline_hook_does_not_downgrade_active_stream(monkeypatch):
    callbacks = []
    monkeypatch.setattr(hls_service, "_check_active", lambda _: True)
    monkeypatch.setattr(
        hls_service,
        "send_callback",
        lambda *args: callbacks.append(args) or True,
    )
    hls_service.start_hls_stream(
        camera_id="camera-late-hook",
        input_url="rtmp://localhost/live/stream-late-hook",
        callback_url="http://backend/internal/streams/callback",
    )

    result = hls_service.handle_mediamtx_event("live/stream-late-hook", "offline")

    assert result["status"] == "RUNNING"
    assert result["matched_streams"] == 0
    assert callbacks == []
