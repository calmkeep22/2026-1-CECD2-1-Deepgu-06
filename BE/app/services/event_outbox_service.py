import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.broadcaster import broadcast_once
from app.core.config import settings
from app.core.database import BackgroundSessionLocal
from app.core.enums import EventNotificationStatus
from app.models.event_notification_outbox import EventNotificationOutbox


logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {
    EventNotificationStatus.PUBLISHED.value,
    EventNotificationStatus.DEAD.value,
}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def add_event_notification(
    db: Session,
    *,
    event_id: int,
    camera_id: str,
    payload: dict,
) -> EventNotificationOutbox:
    now = utcnow()
    notification = EventNotificationOutbox(
        event_id=event_id,
        camera_id=camera_id,
        payload=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        status=EventNotificationStatus.PENDING.value,
        retry_count=0,
        next_retry_at=now,
        locked_at=None,
        stream_event_id=None,
        last_error=None,
        created_at=now,
        updated_at=now,
    )
    db.add(notification)
    return notification


def _claim_due_notifications(db: Session) -> list[int]:
    now = utcnow()
    stale_before = now - timedelta(seconds=settings.outbox_lease_seconds)
    rows = list(
        db.execute(
            select(EventNotificationOutbox)
            .where(
                or_(
                    (
                        EventNotificationOutbox.status.in_(
                            (
                                EventNotificationStatus.PENDING.value,
                                EventNotificationStatus.FAILED.value,
                            )
                        )
                        & (EventNotificationOutbox.next_retry_at <= now)
                    ),
                    (
                        (
                            EventNotificationOutbox.status
                            == EventNotificationStatus.PROCESSING.value
                        )
                        & (EventNotificationOutbox.locked_at < stale_before)
                    ),
                )
            )
            .order_by(EventNotificationOutbox.id)
            .limit(settings.outbox_batch_size)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    for row in rows:
        row.status = EventNotificationStatus.PROCESSING.value
        row.locked_at = now
        row.updated_at = now
    db.commit()
    return [row.id for row in rows]


def _mark_failed(notification_id: int, error: Exception) -> None:
    db = BackgroundSessionLocal()
    try:
        notification = db.get(EventNotificationOutbox, notification_id)
        if notification is None or notification.status in TERMINAL_STATUSES:
            return
        now = utcnow()
        notification.retry_count += 1
        notification.status = (
            EventNotificationStatus.DEAD.value
            if notification.retry_count >= settings.outbox_max_retries
            else EventNotificationStatus.FAILED.value
        )
        delay = min(
            settings.outbox_retry_base_seconds
            * (2 ** max(notification.retry_count - 1, 0)),
            settings.outbox_retry_max_seconds,
        )
        notification.next_retry_at = now + timedelta(seconds=delay)
        notification.locked_at = None
        notification.last_error = str(error)[:2000]
        notification.updated_at = now
        db.commit()
        log = (
            logger.error
            if notification.status == EventNotificationStatus.DEAD.value
            else logger.warning
        )
        log(
            "event notification failed event_id=%s status=%s retry=%s error=%s",
            notification.event_id,
            notification.status,
            notification.retry_count,
            notification.last_error,
        )
    finally:
        db.close()


async def _deliver_notification(notification_id: int) -> None:
    db = BackgroundSessionLocal()
    try:
        notification = db.get(EventNotificationOutbox, notification_id)
        if (
            notification is None
            or notification.status != EventNotificationStatus.PROCESSING.value
        ):
            return
        event_id = notification.event_id
        camera_id = notification.camera_id
        payload = json.loads(notification.payload)
    finally:
        db.close()

    stream_event_id = await broadcast_once(
        camera_id,
        payload,
        idempotency_key=f"event-notification:{event_id}",
    )

    db = BackgroundSessionLocal()
    try:
        notification = db.get(EventNotificationOutbox, notification_id)
        if (
            notification is not None
            and notification.status == EventNotificationStatus.PROCESSING.value
        ):
            notification.status = EventNotificationStatus.PUBLISHED.value
            notification.stream_event_id = stream_event_id
            notification.locked_at = None
            notification.last_error = None
            notification.updated_at = utcnow()
            db.commit()
    finally:
        db.close()


async def dispatch_event_outbox_once() -> tuple[int, int]:
    db = BackgroundSessionLocal()
    try:
        notification_ids = _claim_due_notifications(db)
    finally:
        db.close()

    delivered = 0
    failed = 0
    for notification_id in notification_ids:
        try:
            await _deliver_notification(notification_id)
            delivered += 1
        except Exception as exc:
            failed += 1
            _mark_failed(notification_id, exc)
    return delivered, failed


async def run_event_outbox_loop() -> None:
    while True:
        try:
            await dispatch_event_outbox_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("event notification outbox cycle failed")
        await asyncio.sleep(settings.outbox_poll_interval_seconds)
