import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import AppException
from app.models.event import Event
from app.models.event_notification_outbox import EventNotificationOutbox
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
    db.flush.side_effect = lambda: setattr(db.add.call_args.args[0], "id", 101)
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

    result = EventService.create_from_event_payload(
        db,
        payload,
        ai_event_id="ai-event-01",
        video_bytes=b"video",
        thumbnail_bytes_list=[b"thumb-1", b"", b"thumb-2"],
    )

    assert result.created is True
    assert result.event.s3_key == "videos/event.mp4"
    assert json.loads(result.event.thumbnail_s3_keys) == ["thumbs/1.jpg", "thumbs/2.jpg"]
    assert result.event.ai_event_id == "ai-event-01"
    assert db.add.call_count == 2
    assert db.add.call_args_list[0].args[0] is result.event
    notification = db.add.call_args_list[1].args[0]
    assert isinstance(notification, EventNotificationOutbox)
    assert notification.event_id == 101
    assert notification.camera_id == "camera-01"
    assert json.loads(notification.payload) == {
        "event_id": 101,
        "ai_event_id": "ai-event-01",
        "camera_id": "camera-01",
        "anomaly_type": "fight",
        "confidence": 0.93,
        "detected_at": "2026-01-01T12:00:00",
    }
    db.flush.assert_called_once()
    db.commit.assert_called_once()
    db.refresh.assert_called_once_with(result.event)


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

    result = EventService.create_from_event_payload(
        db,
        payload,
        ai_event_id="ai-event-01",
        video_bytes=b"video",
        thumbnail_bytes_list=[b"thumb"],
    )

    assert result.event is existing
    assert result.created is False
    upload_video.assert_not_called()
    upload_thumbnail.assert_not_called()
    db.add.assert_not_called()
    db.commit.assert_not_called()


def test_create_event_payload_returns_winner_after_concurrent_insert(db, monkeypatch):
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = SimpleNamespace(
        id=1,
        camera_id="camera-01",
    )
    missing_event_query = MagicMock()
    missing_event_query.filter.return_value.first.return_value = None
    winner = Event(
        id=10,
        camera_id="camera-01",
        ai_event_id="ai-event-01",
        status="UNREVIEWED",
    )
    winner_query = MagicMock()
    winner_query.filter.return_value.first.return_value = winner
    db.query.side_effect = [camera_query, missing_event_query, winner_query]
    db.flush.side_effect = IntegrityError("insert", {}, Exception("duplicate"))
    monkeypatch.setattr(
        "app.services.event_service.s3_client.upload_event_video",
        lambda *args: "videos/loser.mp4",
    )
    monkeypatch.setattr(
        "app.services.event_service.s3_client.upload_event_thumbnail",
        lambda *args: "thumbs/loser.jpg",
    )
    delete_objects = MagicMock()
    monkeypatch.setattr(
        "app.services.event_service.s3_client.delete_event_objects",
        delete_objects,
    )
    payload = EventCreateRequest(
        camera_id="camera-01",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
    )

    result = EventService.create_from_event_payload(
        db,
        payload,
        ai_event_id="ai-event-01",
        video_bytes=b"video",
        thumbnail_bytes_list=[b"thumb"],
    )

    assert result.event is winner
    assert result.created is False
    db.rollback.assert_called_once()
    delete_objects.assert_called_once_with(
        ["videos/loser.mp4", "thumbs/loser.jpg"]
    )


def test_create_event_payload_cleans_video_when_thumbnail_upload_fails(db, monkeypatch):
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = SimpleNamespace(
        id=1,
        camera_id="camera-01",
    )
    missing_event_query = MagicMock()
    missing_event_query.filter.return_value.first.return_value = None
    db.query.side_effect = [camera_query, missing_event_query]
    monkeypatch.setattr(
        "app.services.event_service.s3_client.upload_event_video",
        lambda *args: "videos/event.mp4",
    )
    monkeypatch.setattr(
        "app.services.event_service.s3_client.upload_event_thumbnail",
        MagicMock(side_effect=RuntimeError("thumbnail upload failed")),
    )
    delete_objects = MagicMock()
    monkeypatch.setattr(
        "app.services.event_service.s3_client.delete_event_objects",
        delete_objects,
    )
    payload = EventCreateRequest(
        camera_id="camera-01",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
    )

    with pytest.raises(RuntimeError, match="thumbnail upload failed"):
        EventService.create_from_event_payload(
            db,
            payload,
            ai_event_id="ai-event-01",
            video_bytes=b"video",
            thumbnail_bytes_list=[b"thumb"],
        )

    delete_objects.assert_called_once_with(["videos/event.mp4"])
    db.add.assert_not_called()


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


def test_create_event_deletes_uploaded_video_when_commit_fails(db, monkeypatch):
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = SimpleNamespace(camera_id="camera-01")
    db.query.return_value = camera_query
    db.commit.side_effect = RuntimeError("database unavailable")
    monkeypatch.setattr(
        event_service.s3_client,
        "upload_event_video",
        lambda *_args: "events/camera-01/uploaded.mp4",
    )
    delete_objects = MagicMock()
    monkeypatch.setattr(event_service.s3_client, "delete_event_objects", delete_objects)
    payload = EventCreateRequest(
        camera_id="camera-01",
        detected_at=datetime(2026, 1, 1, 12, 0, 0),
        anomaly_type="fight",
        confidence=0.93,
    )

    with pytest.raises(RuntimeError, match="database unavailable"):
        EventService.create(db, payload, b"video")

    db.rollback.assert_called_once()
    delete_objects.assert_called_once_with(["events/camera-01/uploaded.mp4"])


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
