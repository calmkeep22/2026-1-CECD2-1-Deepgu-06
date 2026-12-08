import asyncio
from datetime import datetime, UTC
import logging
import uuid

from sqlalchemy import desc, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.clients.media_server_client import MediaServerClient
from app.core.config import settings
from app.core.enums import CameraStatus, StreamSessionStatus
from app.core.exceptions import AppException
from app.models.camera import Camera
from app.models.stream_command_outbox import StreamCommandOutbox
from app.models.stream_session import StreamSession
from app.schemas.stream import (
    MediaStartRequest,
    MediaStopRequest,
    StreamCallbackRequest,
    StreamControlResponse,
    StreamSessionItem,
    StreamStatusResponse,
)
from app.services.stream_outbox_service import add_stream_command


logger = logging.getLogger(__name__)

ACTIVE_MEDIA_STATUSES = {
    CameraStatus.STARTING.value,
    CameraStatus.RUNNING.value,
}
ACTIVE_SESSION_STATUSES = {
    StreamSessionStatus.STARTING.value,
    StreamSessionStatus.RUNNING.value,
}
_stream_operation_locks: dict[str, asyncio.Lock] = {}


def _stream_operation_lock(camera_id: str) -> asyncio.Lock:
    lock = _stream_operation_locks.get(camera_id)
    if lock is None:
        lock = asyncio.Lock()
        _stream_operation_locks[camera_id] = lock
    return lock


class StreamService:
    def __init__(self, db: Session):
        self.db = db
        self.media_client = MediaServerClient()

    def _get_camera_or_404(self, camera_id: str) -> Camera:
        result = self.db.execute(
            select(Camera).where(Camera.camera_id == camera_id)
        )
        camera = result.scalar_one_or_none()

        if camera is None:
            raise AppException(
                status_code=404,
                code="CAMERA_NOT_FOUND",
                message="존재하지 않는 카메라입니다.",
            )
        return camera

    def _get_camera_for_update(self, camera_id: str) -> Camera:
        result = self.db.execute(
            select(Camera)
            .where(Camera.camera_id == camera_id)
            .with_for_update()
        )
        camera = result.scalar_one_or_none()
        if camera is None:
            raise AppException(
                status_code=404,
                code="CAMERA_NOT_FOUND",
                message="존재하지 않는 카메라입니다.",
            )
        return camera

    def _enqueue_command(self, camera: Camera, command_type: str) -> str:
        operation_id = str(uuid.uuid4())
        callback_url = (
            f"{settings.app_base_url}/internal/streams/callback"
            if settings.app_base_url
            else ""
        )
        add_stream_command(
            self.db,
            camera=camera,
            command_type=command_type,
            operation_id=operation_id,
            operation_version=camera.operation_version,
            payload={
                "stream_key": camera.stream_key,
                "callback_url": callback_url,
            },
        )
        return operation_id

    def _get_latest_session(self, camera_pk: int) -> StreamSession | None:
        result = self.db.execute(
            select(StreamSession)
            .where(StreamSession.camera_id == camera_pk)
            .order_by(desc(StreamSession.id))
            .limit(1)
        )
        return result.scalar_one_or_none()

    def _validate_media_status(self, media_status: str) -> str:
        normalized = str(media_status or "").upper()
        allowed = {
            "STARTING",
            "RUNNING",
            "STOPPED",
            "FAILED",
        }
        if normalized not in allowed:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_INVALID_STATUS",
                message=f"unexpected media status: {media_status}",
            )
        return normalized

    def _map_media_status_to_camera_status(self, media_status: str) -> str:
        if media_status == "RUNNING":
            return CameraStatus.RUNNING.value
        if media_status == "STARTING":
            return CameraStatus.STARTING.value
        if media_status == "STOPPED":
            return CameraStatus.STOPPED.value
        if media_status == "FAILED":
            return CameraStatus.STOPPED.value
        return CameraStatus.STOPPED.value

    def _map_media_status_to_session_status(self, media_status: str) -> str:
        if media_status == "RUNNING":
            return StreamSessionStatus.RUNNING.value
        if media_status == "STARTING":
            return StreamSessionStatus.STARTING.value
        if media_status == "FAILED":
            return StreamSessionStatus.FAILED.value
        return StreamSessionStatus.STOPPED.value

    def _apply_media_state(
        self,
        camera: Camera,
        latest_session: StreamSession | None,
        media_status: str,
        hls_url: str,
        now: datetime,
    ) -> tuple[StreamSession | None, bool]:
        """Make the database reflect authoritative media-server state."""
        new_camera_status = self._map_media_status_to_camera_status(media_status)
        changed = camera.status != new_camera_status
        if changed:
            camera.status = new_camera_status
            camera.updated_at = now

        session = latest_session
        session_is_active = bool(
            session and session.status in ACTIVE_SESSION_STATUSES
        )

        if media_status in ACTIVE_MEDIA_STATUSES and not session_is_active:
            session = StreamSession(
                camera_id=camera.id,
                status=self._map_media_status_to_session_status(media_status),
                hls_url=hls_url,
                started_at=now,
                stopped_at=None,
                created_at=now,
                updated_at=now,
            )
            self.db.add(session)
            changed = True
        elif session_is_active and session:
            new_session_status = self._map_media_status_to_session_status(media_status)
            session_changed = (
                session.status != new_session_status
                or session.hls_url != hls_url
            )
            if media_status in ("STOPPED", "FAILED") and session.stopped_at is None:
                session.stopped_at = now
                session_changed = True
            if session_changed:
                session.status = new_session_status
                session.hls_url = hls_url
                session.updated_at = now
                changed = True

        return session, changed

    def _commit_reconciled_state(self) -> None:
        try:
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise AppException(
                status_code=500,
                code="DATABASE_ERROR",
                message="미디어 상태를 데이터베이스에 반영하지 못했습니다.",
            ) from exc

    async def start_stream(self, camera_id: str) -> StreamControlResponse:
        async with _stream_operation_lock(camera_id):
            return await self._start_stream_locked(camera_id)

    async def recover_stream_registration(self, camera_id: str) -> bool:
        """Reissue a missing START only while the database still desires RUNNING."""
        async with _stream_operation_lock(camera_id):
            camera = self._get_camera_or_404(camera_id)
            if (
                not camera.active
                or camera.desired_status != CameraStatus.RUNNING.value
            ):
                return False

            media_response = await self.media_client.get_stream_status(
                camera.camera_id,
                camera.stream_key,
            )
            media_status = self._validate_media_status(media_response.data.status)
            if media_status in ACTIVE_MEDIA_STATUSES:
                latest_session = self._get_latest_session(camera.id)
                _, changed = self._apply_media_state(
                    camera,
                    latest_session,
                    media_status,
                    media_response.data.hls_url,
                    datetime.now(UTC).replace(tzinfo=None),
                )
                if changed:
                    self._commit_reconciled_state()
                return False

            pending = self.db.execute(
                select(StreamCommandOutbox.id).where(
                    StreamCommandOutbox.camera_id == camera.id,
                    StreamCommandOutbox.operation_version == camera.operation_version,
                    StreamCommandOutbox.command_type == "START",
                    StreamCommandOutbox.status.in_(("PENDING", "PROCESSING", "FAILED")),
                )
            ).first()
            if pending:
                return False

            camera = self._get_camera_for_update(camera_id)
            if camera.desired_status != CameraStatus.RUNNING.value:
                self.db.rollback()
                return False
            pending = self.db.execute(
                select(StreamCommandOutbox.id).where(
                    StreamCommandOutbox.camera_id == camera.id,
                    StreamCommandOutbox.operation_version == camera.operation_version,
                    StreamCommandOutbox.command_type == "START",
                    StreamCommandOutbox.status.in_(("PENDING", "PROCESSING", "FAILED")),
                )
            ).first()
            if pending:
                self.db.rollback()
                return False
            camera.operation_version += 1
            camera.status = CameraStatus.STARTING.value
            camera.updated_at = datetime.now(UTC).replace(tzinfo=None)
            self._enqueue_command(camera, "START")
            self.db.commit()
            return True

    async def _start_stream_locked(self, camera_id: str) -> StreamControlResponse:
        camera = self._get_camera_for_update(camera_id)

        if not camera.active:
            raise AppException(
                status_code=409,
                code="CAMERA_INACTIVE",
                message="비활성 카메라는 스트리밍할 수 없습니다.",
            )

        latest_session = self._get_latest_session(camera.id)
        now = datetime.now(UTC).replace(tzinfo=None)
        if camera.desired_status == CameraStatus.RUNNING.value:
            self.db.rollback()
            return StreamControlResponse(
                camera_id=camera.camera_id,
                status=camera.status,
                hls_url=latest_session.hls_url if latest_session else None,
                started_at=latest_session.started_at if latest_session else now,
                session_id=latest_session.id if latest_session else None,
                message="Stream start is already requested",
            )

        camera.operation_version += 1
        camera.desired_status = CameraStatus.RUNNING.value
        camera.status = CameraStatus.STARTING.value
        camera.updated_at = now
        session = StreamSession(
            camera_id=camera.id,
            status=StreamSessionStatus.STARTING.value,
            hls_url=f"/live/{camera.stream_key}/index.m3u8",
            started_at=now,
            stopped_at=None,
            created_at=now,
            updated_at=now,
        )
        self.db.add(session)
        self._enqueue_command(camera, "START")
        try:
            self.db.commit()
            self.db.refresh(session)
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise AppException(
                status_code=500,
                code="DATABASE_ERROR",
                message="스트리밍 시작 명령을 저장하지 못했습니다.",
            ) from exc

        return StreamControlResponse(
            camera_id=camera.camera_id,
            status=camera.status,
            hls_url=session.hls_url,
            started_at=session.started_at,
            session_id=session.id,
            message="Stream start was queued",
        )

    async def stop_stream(self, camera_id: str) -> StreamControlResponse:
        async with _stream_operation_lock(camera_id):
            return await self._stop_stream_locked(camera_id)

    async def _stop_stream_locked(self, camera_id: str) -> StreamControlResponse:
        camera = self._get_camera_for_update(camera_id)
        latest_session = self._get_latest_session(camera.id)
        now = datetime.now(UTC).replace(tzinfo=None)

        if camera.desired_status == CameraStatus.STOPPED.value:
            self.db.rollback()
            return StreamControlResponse(
                camera_id=camera.camera_id,
                status=CameraStatus.STOPPED.value,
                stopped_at=latest_session.stopped_at if latest_session else now,
                session_id=latest_session.id if latest_session else None,
                hls_url=latest_session.hls_url if latest_session else None,
                message="Stream is already stopped",
            )

        try:
            camera.status = CameraStatus.STOPPED.value
            camera.desired_status = CameraStatus.STOPPED.value
            camera.operation_version += 1
            camera.updated_at = now

            if latest_session and latest_session.status in (
                StreamSessionStatus.STARTING.value,
                StreamSessionStatus.RUNNING.value,
                StreamSessionStatus.FAILED.value,
            ):
                latest_session.status = StreamSessionStatus.STOPPED.value
                if latest_session.stopped_at is None:
                    latest_session.stopped_at = now
                latest_session.updated_at = now

            self._enqueue_command(camera, "STOP")

            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            raise AppException(
                status_code=500,
                code="DATABASE_ERROR",
                message="스트리밍 중지 후 DB 갱신에 실패했습니다.",
            )

        return StreamControlResponse(
            camera_id=camera.camera_id,
            status=CameraStatus.STOPPED.value,
            stopped_at=now,
            session_id=latest_session.id if latest_session else None,
            hls_url=latest_session.hls_url if latest_session else None,
            message="Stream stop was queued",
        )

    async def get_stream_status(self, camera_id: str) -> StreamStatusResponse:
        camera = self._get_camera_or_404(camera_id)
        latest_session = self._get_latest_session(camera.id)

        try:
            media_response = await self.media_client.get_stream_status(
                camera.camera_id,
                camera.stream_key,
            )
            media_status = self._validate_media_status(media_response.data.status)
            now = datetime.now(UTC).replace(tzinfo=None)
            latest_session, changed = self._apply_media_state(
                camera,
                latest_session,
                media_status,
                media_response.data.hls_url,
                now,
            )
            if changed:
                self._commit_reconciled_state()
                if latest_session and latest_session.id is None:
                    self.db.refresh(latest_session)
        except AppException as exc:
            if exc.code != "MEDIA_SERVER_STATUS_FAILED":
                raise
            logger.warning(
                "media status reconciliation failed for camera=%s: %s",
                camera.camera_id,
                exc.message,
            )

        current_session = None
        if latest_session:
            current_session = StreamSessionItem(
                session_id=latest_session.id,
                status=latest_session.status,
                hls_url=latest_session.hls_url,
                started_at=latest_session.started_at,
                stopped_at=latest_session.stopped_at,
            )

        return StreamStatusResponse(
            camera_id=camera.camera_id,
            camera_status=camera.status,
            current_session=current_session,
        )

    def handle_callback(self, payload: StreamCallbackRequest) -> None:
        camera = self._get_camera_or_404(payload.camera_id)
        if payload.operation_version is None:
            if camera.operation_version > 0:
                logger.warning(
                    "ignored unversioned stream callback camera=%s current_version=%s",
                    camera.camera_id,
                    camera.operation_version,
                )
                return
        elif payload.operation_version != camera.operation_version:
            logger.info(
                "ignored stale stream callback camera=%s callback_version=%s current_version=%s",
                camera.camera_id,
                payload.operation_version,
                camera.operation_version,
            )
            return
        latest_session = self._get_latest_session(camera.id)
        now = datetime.now(UTC).replace(tzinfo=None)

        media_status = self._validate_media_status(payload.status)
        if (
            camera.desired_status == CameraStatus.STOPPED.value
            and media_status in ACTIVE_MEDIA_STATUSES
        ):
            logger.info(
                "ignored callback that conflicts with desired STOPPED state camera=%s",
                camera.camera_id,
            )
            return
        new_camera_status = self._map_media_status_to_camera_status(media_status)
        new_session_status = self._map_media_status_to_session_status(media_status)

        camera.status = new_camera_status
        camera.updated_at = now

        if latest_session:
            latest_session.status = new_session_status
            latest_session.updated_at = now
            if media_status in ("STOPPED", "FAILED") and latest_session.stopped_at is None:
                latest_session.stopped_at = now

        try:
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            raise AppException(
                status_code=500,
                code="DATABASE_ERROR",
                message="콜백 처리 중 DB 갱신에 실패했습니다.",
            )

    async def get_stream_sessions(
        self,
        camera_id: str,
        page: int,
        size: int,
    ) -> list[StreamSessionItem]:
        camera = self._get_camera_or_404(camera_id)

        offset = page * size
        result = self.db.execute(
            select(StreamSession)
            .where(StreamSession.camera_id == camera.id)
            .order_by(desc(StreamSession.id))
            .offset(offset)
            .limit(size)
        )

        sessions = result.scalars().all()

        return [
            StreamSessionItem(
                session_id=session.id,
                status=session.status,
                hls_url=session.hls_url,
                started_at=session.started_at,
                stopped_at=session.stopped_at,
            )
            for session in sessions
        ]
