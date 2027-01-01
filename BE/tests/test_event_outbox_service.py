import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.enums import EventNotificationStatus
from app.services import event_outbox_service


def test_add_event_notification_persists_pending_contract():
    db = MagicMock()

    notification = event_outbox_service.add_event_notification(
        db,
        event_id=101,
        camera_id="camera-01",
        payload={"event_id": 101, "status": "detected"},
    )

    assert notification.event_id == 101
    assert notification.camera_id == "camera-01"
    assert notification.status == EventNotificationStatus.PENDING.value
    assert notification.retry_count == 0
    assert json.loads(notification.payload) == {
        "event_id": 101,
        "status": "detected",
    }
    db.add.assert_called_once_with(notification)


@pytest.mark.asyncio
async def test_deliver_notification_marks_published(monkeypatch):
    notification = SimpleNamespace(
        id=1,
        event_id=101,
        camera_id="camera-01",
        payload='{"event_id":101}',
        status=EventNotificationStatus.PROCESSING.value,
        stream_event_id=None,
        locked_at=event_outbox_service.utcnow(),
        last_error="previous",
        updated_at=None,
    )
    read_db = MagicMock()
    read_db.get.return_value = notification
    write_db = MagicMock()
    write_db.get.return_value = notification
    sessions = iter([read_db, write_db])
    monkeypatch.setattr(event_outbox_service, "BackgroundSessionLocal", lambda: next(sessions))
    publish = AsyncMock(return_value="1700000000000-0")
    monkeypatch.setattr(event_outbox_service, "broadcast_once", publish)

    await event_outbox_service._deliver_notification(1)

    publish.assert_awaited_once_with(
        "camera-01",
        {"event_id": 101},
        idempotency_key="event-notification:101",
    )
    assert notification.status == EventNotificationStatus.PUBLISHED.value
    assert notification.stream_event_id == "1700000000000-0"
    assert notification.locked_at is None
    assert notification.last_error is None
    write_db.commit.assert_called_once()
    read_db.close.assert_called_once()
    write_db.close.assert_called_once()


def test_mark_failed_moves_exhausted_notification_to_dead(monkeypatch):
    notification = SimpleNamespace(
        event_id=101,
        status=EventNotificationStatus.PROCESSING.value,
        retry_count=7,
        next_retry_at=None,
        locked_at=event_outbox_service.utcnow(),
        last_error=None,
        updated_at=None,
    )
    db = MagicMock()
    db.get.return_value = notification
    monkeypatch.setattr(event_outbox_service, "BackgroundSessionLocal", lambda: db)
    monkeypatch.setattr(event_outbox_service.settings, "outbox_max_retries", 8)

    event_outbox_service._mark_failed(1, RuntimeError("redis unavailable"))

    assert notification.retry_count == 8
    assert notification.status == EventNotificationStatus.DEAD.value
    assert notification.locked_at is None
    assert notification.last_error == "redis unavailable"
    db.commit.assert_called_once()
    db.close.assert_called_once()
