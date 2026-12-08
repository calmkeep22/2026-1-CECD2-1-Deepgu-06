import json
from unittest.mock import MagicMock

from app.api import internal as internal_api


def test_stream_callback_rejects_invalid_secret(client, monkeypatch):
    monkeypatch.setattr(internal_api.settings, "callback_secret", "expected-secret")

    response = client.post(
        "/internal/streams/callback",
        headers={"X-Callback-Secret": "wrong-secret"},
        json={"camera_id": "camera-01", "status": "RUNNING"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_stream_callback_delegates_valid_payload(client, monkeypatch):
    handled = []
    monkeypatch.setattr(internal_api.settings, "callback_secret", "expected-secret")
    monkeypatch.setattr(
        internal_api.StreamService,
        "handle_callback",
        lambda self, payload: handled.append(payload),
    )

    response = client.post(
        "/internal/streams/callback",
        headers={"X-Callback-Secret": "expected-secret"},
        json={
            "camera_id": "camera-01",
            "status": "RUNNING",
            "hls_url": "/live/stream-01/index.m3u8",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"success": True}
    assert handled[0].camera_id == "camera-01"
    assert handled[0].status == "RUNNING"


def test_event_payload_validates_entire_batch_before_creating(client, monkeypatch):
    monkeypatch.setattr(internal_api.settings, "callback_secret", "expected-secret")
    create_event = MagicMock()
    monkeypatch.setattr(
        internal_api.EventService,
        "create_from_event_payload",
        create_event,
    )
    payload = {
        "stream_id": "camera-01",
        "generated_at": "2026-12-04T12:00:00",
        "events": [
            {"event_id": "ai-event-01", "confidence": 0.95},
            {"confidence": 0.90},
        ],
    }

    response = client.post(
        "/internal/event-payloads",
        headers={"X-Callback-Secret": "expected-secret"},
        files={"payload": (None, json.dumps(payload), "application/json")},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "AI_EVENT_ID_REQUIRED"
    create_event.assert_not_called()


def test_event_payload_validates_all_uploads_before_creating(client, monkeypatch):
    monkeypatch.setattr(internal_api.settings, "callback_secret", "expected-secret")
    create_event = MagicMock()
    monkeypatch.setattr(internal_api.EventService, "create_from_event_payload", create_event)
    payload = {
        "stream_id": "camera-01",
        "generated_at": "2026-12-04T12:00:00",
        "events": [
            {"event_id": "ai-event-01", "confidence": 0.95},
            {"event_id": "ai-event-02", "confidence": 0.90},
        ],
    }

    response = client.post(
        "/internal/event-payloads",
        headers={"X-Callback-Secret": "expected-secret"},
        files=[
            ("payload", (None, json.dumps(payload), "application/json")),
            ("event_0_video", ("first.mp4", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2", "video/mp4")),
            ("event_1_video", ("second.mp4", b"not-an-mp4", "video/mp4")),
        ],
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UNSUPPORTED_UPLOAD_TYPE"
    create_event.assert_not_called()
