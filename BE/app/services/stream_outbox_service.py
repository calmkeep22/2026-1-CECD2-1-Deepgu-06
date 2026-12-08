import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.clients.media_server_client import MediaServerClient
from app.core.config import settings
from app.core.database import SessionLocal
from app.models.camera import Camera
from app.models.stream_command_outbox import StreamCommandOutbox
from app.models.stream_session import StreamSession
from app.schemas.stream import MediaStartRequest, MediaStopRequest


logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"PUBLISHED", "SUPERSEDED", "DEAD"}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def add_stream_command(
    db: Session,
    *,
    camera: Camera,
    command_type: str,
    operation_id: str,
    operation_version: int,
    payload: dict,
) -> StreamCommandOutbox:
    now = utcnow()
    command = StreamCommandOutbox(
        operation_id=operation_id,
        camera_id=camera.id,
        operation_version=operation_version,
        command_type=command_type,
        payload=json.dumps(payload, separators=(",", ":")),
        status="PENDING",
        retry_count=0,
        next_retry_at=now,
        locked_at=None,
        last_error=None,
        created_at=now,
        updated_at=now,
    )
    db.add(command)
    return command


def _claim_due_commands(db: Session) -> list[int]:
    now = utcnow()
    stale_before = now - timedelta(seconds=settings.outbox_lease_seconds)
    rows = list(
        db.execute(
            select(StreamCommandOutbox)
            .where(
                or_(
                    (
                        StreamCommandOutbox.status.in_(("PENDING", "FAILED"))
                        & (StreamCommandOutbox.next_retry_at <= now)
                    ),
                    (
                        (StreamCommandOutbox.status == "PROCESSING")
                        & (StreamCommandOutbox.locked_at < stale_before)
                    ),
                )
            )
            .order_by(StreamCommandOutbox.id)
            .limit(settings.outbox_batch_size)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    for row in rows:
        row.status = "PROCESSING"
        row.locked_at = now
        row.updated_at = now
    db.commit()
    return [row.id for row in rows]


def _mark_failed(command_id: int, error: Exception) -> None:
    db = SessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if command is None or command.status in TERMINAL_STATUSES:
            return
        now = utcnow()
        command.retry_count += 1
        command.status = (
            "DEAD" if command.retry_count >= settings.outbox_max_retries else "FAILED"
        )
        delay = min(
            settings.outbox_retry_base_seconds * (2 ** max(command.retry_count - 1, 0)),
            settings.outbox_retry_max_seconds,
        )
        command.next_retry_at = now + timedelta(seconds=delay)
        command.locked_at = None
        command.last_error = str(error)[:2000]
        command.updated_at = now
        db.commit()
        log = logger.error if command.status == "DEAD" else logger.warning
        log(
            "stream command failed operation_id=%s status=%s retry=%s error=%s",
            command.operation_id,
            command.status,
            command.retry_count,
            command.last_error,
        )
    finally:
        db.close()


async def _deliver_command(command_id: int) -> None:
    db = SessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if command is None or command.status != "PROCESSING":
            return
        camera = db.get(Camera, command.camera_id)
        if camera is None:
            command.status = "DEAD"
            command.last_error = "camera no longer exists"
            command.locked_at = None
            command.updated_at = utcnow()
            db.commit()
            return

        expected_desired = "RUNNING" if command.command_type == "START" else "STOPPED"
        if (
            camera.operation_version != command.operation_version
            or camera.desired_status != expected_desired
        ):
            command.status = "SUPERSEDED"
            command.locked_at = None
            command.updated_at = utcnow()
            db.commit()
            return

        payload = json.loads(command.payload)
        command_type = command.command_type
        operation_id = command.operation_id
        operation_version = command.operation_version
        camera_external_id = camera.camera_id
    finally:
        db.close()

    client = MediaServerClient()
    if command_type == "START":
        media_response = await client.start_stream(
            MediaStartRequest(
                camera_id=camera_external_id,
                stream_key=payload["stream_key"],
                callback_url=payload.get("callback_url", ""),
                operation_id=operation_id,
                operation_version=operation_version,
            )
        )
    else:
        media_response = await client.stop_stream(
            MediaStopRequest(
                camera_id=camera_external_id,
                operation_id=operation_id,
                operation_version=operation_version,
            )
        )

    db = SessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if command is not None and command.status == "PROCESSING":
            camera = db.get(Camera, command.camera_id)
            if (
                camera is not None
                and camera.operation_version == command.operation_version
            ):
                now = utcnow()
                if command.command_type == "START":
                    media_status = str(media_response.data.status).upper()
                    if media_status in {"STARTING", "RUNNING"}:
                        camera.status = media_status
                        camera.updated_at = now
                        latest_session = db.execute(
                            select(StreamSession)
                            .where(StreamSession.camera_id == camera.id)
                            .order_by(desc(StreamSession.id))
                            .limit(1)
                        ).scalar_one_or_none()
                        if latest_session and latest_session.status in {"STARTING", "RUNNING"}:
                            latest_session.status = media_status
                            latest_session.hls_url = media_response.data.hls_url
                            latest_session.updated_at = now
            command.status = "PUBLISHED"
            command.locked_at = None
            command.last_error = None
            command.updated_at = utcnow()
            db.commit()
    finally:
        db.close()


async def dispatch_outbox_once() -> tuple[int, int]:
    db = SessionLocal()
    try:
        command_ids = _claim_due_commands(db)
    finally:
        db.close()

    delivered = 0
    failed = 0
    for command_id in command_ids:
        try:
            await _deliver_command(command_id)
            delivered += 1
        except Exception as exc:
            failed += 1
            _mark_failed(command_id, exc)
    return delivered, failed


async def run_outbox_loop() -> None:
    while True:
        try:
            await dispatch_outbox_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("stream outbox cycle failed")
        await asyncio.sleep(settings.outbox_poll_interval_seconds)
