import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.exceptions import AppException
from app.models.event import Event
from app.schemas.event import EventCreateRequest
from app.services import event_service
from app.services.event_service import EventService


def configure_event_queries(db, *, existing_event=None):
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = SimpleNamespace(
        id=1,
        camera_id="camera-01",
    )
    event_query = MagicMock()
    event_query.filter.return_value.first.return_value = existing_event
    db.query.side_effect = [camera_query, event_query]


def test_create_event_payload_uploads_video_and_thumbnails(db, monkeypatch):
    configure_event_queries(db)
    payload = EventCreateRequest(
        camera_id="camera-01",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
        description="detected",
    )
    monkeypatch.setattr(
        event_service.s3_client,
        "upload_event_video",
        lambda *args: "videos/event.mp4",
    )
    thumbnail_keys = iter(["thumbs/1.jpg", "thumbs/2.jpg"])
    monkeypatch.setattr(
        event_service.s3_client,
        "upload_event_thumbnail",
        lambda *args: next(thumbnail_keys),
    )

    event = EventService.create_from_event_payload(
        db,
        payload,
        ai_event_id="ai-event-01",
        video_bytes=b"video",
        thumbnail_bytes_list=[b"thumb-1", b"", b"thumb-2"],
    )

    assert event.s3_key == "videos/event.mp4"
    assert json.loads(event.thumbnail_s3_keys) == ["thumbs/1.jpg", "thumbs/2.jpg"]
    assert event.ai_event_id == "ai-event-01"
    db.add.assert_called_once_with(event)
    db.commit.assert_called_once()
    db.refresh.assert_called_once_with(event)


def test_create_event_payload_returns_existing_ai_event_without_upload(db, monkeypatch):
    existing = Event(
        id=10,
        camera_id="camera-01",
        ai_event_id="ai-event-01",
        status="UNREVIEWED",
    )
    configure_event_queries(db, existing_event=existing)
    upload_video = MagicMock()
    upload_thumbnail = MagicMock()
    monkeypatch.setattr(event_service.s3_client, "upload_event_video", upload_video)
    monkeypatch.setattr(event_service.s3_client, "upload_event_thumbnail", upload_thumbnail)
    payload = EventCreateRequest(
        camera_id="camera-01",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
    )

    event = EventService.create_from_event_payload(
        db,
        payload,
        ai_event_id="ai-event-01",
        video_bytes=b"video",
        thumbnail_bytes_list=[b"thumb"],
    )

    assert event is existing
    upload_video.assert_not_called()
    upload_thumbnail.assert_not_called()
    db.add.assert_not_called()
    db.commit.assert_not_called()


def test_create_event_rejects_unknown_camera_before_upload(db, monkeypatch):
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = None
    db.query.return_value = camera_query
    upload_video = MagicMock()
    monkeypatch.setattr(event_service.s3_client, "upload_event_video", upload_video)
    payload = EventCreateRequest(
        camera_id="missing-camera",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
    )

    with pytest.raises(AppException) as exc_info:
        EventService.create(db, payload, b"video")

    assert exc_info.value.code == "CAMERA_NOT_FOUND"
    upload_video.assert_not_called()
    db.add.assert_not_called()


def test_update_event_status_rejects_unknown_status(db):
    event = Event(status="UNREVIEWED")

    with pytest.raises(AppException) as exc_info:
        EventService.update_status(db, event, "UNKNOWN")

    assert exc_info.value.code == "INVALID_STATUS"
    db.commit.assert_not_called()


def test_update_event_status_commits_allowed_status(db):
    event = Event(status="UNREVIEWED")

    updated = EventService.update_status(db, event, "REVIEWED")

    assert updated.status == "REVIEWED"
    db.commit.assert_called_once()
    db.refresh.assert_called_once_with(event)
