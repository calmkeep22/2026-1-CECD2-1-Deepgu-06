import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.clients.media_server_client import MediaServerClient
from app.core.config import settings
from app.core.database import BackgroundSessionLocal
from app.core.enums import (
    CameraStatus,
    StreamCommandStatus,
    StreamCommandType,
    StreamSessionStatus,
)
from app.models.camera import Camera
from app.models.stream_command_outbox import StreamCommandOutbox
from app.models.stream_session import StreamSession
from app.schemas.stream import MediaStartRequest, MediaStopRequest


logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {
    StreamCommandStatus.PUBLISHED.value,
    StreamCommandStatus.SUPERSEDED.value,
    StreamCommandStatus.DEAD.value,
}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def add_stream_command(
    db: Session,
    *,
    camera: Camera,
    command_type: StreamCommandType,
    operation_id: str,
    operation_version: int,
    payload: dict,
) -> StreamCommandOutbox:
    now = utcnow()
    command = StreamCommandOutbox(
        operation_id=operation_id,
        camera_id=camera.id,
        operation_version=operation_version,
        command_type=command_type.value,
        payload=json.dumps(payload, separators=(",", ":")),
        status=StreamCommandStatus.PENDING.value,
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
                        StreamCommandOutbox.status.in_(
                            (
                                StreamCommandStatus.PENDING.value,
                                StreamCommandStatus.FAILED.value,
                            )
                        )
                        & (StreamCommandOutbox.next_retry_at <= now)
                    ),
                    (
                        (
                            StreamCommandOutbox.status
                            == StreamCommandStatus.PROCESSING.value
                        )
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
        row.status = StreamCommandStatus.PROCESSING.value
        row.locked_at = now
        row.updated_at = now
    db.commit()
    return [row.id for row in rows]


def _mark_failed(command_id: int, error: Exception) -> None:
    db = BackgroundSessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if command is None or command.status in TERMINAL_STATUSES:
            return
        now = utcnow()
        command.retry_count += 1
        command.status = (
            StreamCommandStatus.DEAD.value
            if command.retry_count >= settings.outbox_max_retries
            else StreamCommandStatus.FAILED.value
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
        log = (
            logger.error
            if command.status == StreamCommandStatus.DEAD.value
            else logger.warning
        )
        log(
            "stream command failed operation_id=%s status=%s retry=%s error=%s",
            command.operation_id,
            command.status,
            command.retry_count,
            command.last_error,
        )
    finally:
        db.close()


async def _deliver_command(
    command_id: int,
    media_client: MediaServerClient,
) -> None:
    db = BackgroundSessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if (
            command is None
            or command.status != StreamCommandStatus.PROCESSING.value
        ):
            return
        camera = db.get(Camera, command.camera_id)
        if camera is None:
            command.status = StreamCommandStatus.DEAD.value
            command.last_error = "camera no longer exists"
            command.locked_at = None
            command.updated_at = utcnow()
            db.commit()
            return

        command_type = StreamCommandType(command.command_type)
        expected_desired = (
            CameraStatus.RUNNING.value
            if command_type is StreamCommandType.START
            else CameraStatus.STOPPED.value
        )
        if (
            camera.operation_version != command.operation_version
            or camera.desired_status != expected_desired
        ):
            command.status = StreamCommandStatus.SUPERSEDED.value
            command.locked_at = None
            command.updated_at = utcnow()
            db.commit()
            return

        payload = json.loads(command.payload)
        operation_id = command.operation_id
        operation_version = command.operation_version
        camera_external_id = camera.camera_id
    finally:
        db.close()

    if command_type is StreamCommandType.START:
        media_response = await media_client.start_stream(
            MediaStartRequest(
                camera_id=camera_external_id,
                stream_key=payload["stream_key"],
                callback_url=payload.get("callback_url", ""),
                operation_id=operation_id,
                operation_version=operation_version,
            )
        )
    else:
        media_response = await media_client.stop_stream(
            MediaStopRequest(
                camera_id=camera_external_id,
                operation_id=operation_id,
                operation_version=operation_version,
            )
        )

    db = BackgroundSessionLocal()
    try:
        command = db.get(StreamCommandOutbox, command_id)
        if (
            command is not None
            and command.status == StreamCommandStatus.PROCESSING.value
        ):
            camera = db.get(Camera, command.camera_id)
            if (
                camera is not None
                and camera.operation_version == command.operation_version
            ):
                now = utcnow()
                if command.command_type == StreamCommandType.START.value:
                    media_status = str(media_response.data.status).upper()
                    if media_status in {
                        CameraStatus.STARTING.value,
                        CameraStatus.RUNNING.value,
                    }:
                        camera.status = media_status
                        camera.updated_at = now
                        latest_session = db.execute(
                            select(StreamSession)
                            .where(StreamSession.camera_id == camera.id)
                            .order_by(desc(StreamSession.id))
                            .limit(1)
                        ).scalar_one_or_none()
                        if latest_session and latest_session.status in {
                            StreamSessionStatus.STARTING.value,
                            StreamSessionStatus.RUNNING.value,
                        }:
                            latest_session.status = media_status
                            latest_session.hls_url = media_response.data.hls_url
                            latest_session.updated_at = now
            command.status = StreamCommandStatus.PUBLISHED.value
            command.locked_at = None
            command.last_error = None
            command.updated_at = utcnow()
            db.commit()
    finally:
        db.close()


async def dispatch_outbox_once() -> tuple[int, int]:
    db = BackgroundSessionLocal()
    try:
        command_ids = _claim_due_commands(db)
    finally:
        db.close()

    if not command_ids:
        return 0, 0

    delivered = 0
    failed = 0
    async with httpx.AsyncClient(
        timeout=settings.media_server_timeout_seconds,
        trust_env=False,
    ) as http_client:
        media_client = MediaServerClient(client=http_client)
        for command_id in command_ids:
            try:
                await _deliver_command(command_id, media_client)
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
