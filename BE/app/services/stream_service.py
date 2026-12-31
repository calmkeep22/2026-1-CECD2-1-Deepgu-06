import asyncio
from datetime import datetime, UTC
import logging
import uuid

from sqlalchemy import desc, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.clients.media_server_client import MediaServerClient
from app.core.config import settings
from app.core.enums import (
    CameraStatus,
    StreamCommandStatus,
    StreamCommandType,
    StreamSessionStatus,
)
from app.core.exceptions import AppException
from app.models.camera import Camera
from app.models.stream_command_outbox import StreamCommandOutbox
from app.models.stream_session import StreamSession
from app.schemas.stream import (
    StreamCallbackRequest,
    StreamControlResponse,
    StreamSessionItem,
    StreamStatusResponse,
)
from app.services.audit_service import add_audit_log
from app.services.stream_outbox_service import add_stream_command
from app.services.stream_state_policy import (
    InvalidMediaStatus,
    MediaStatus,
    camera_status_for,
    conflicts_with_desired_state,
    is_active_media_status,
    is_active_session_status,
    is_current_operation,
    is_terminal_media_status,
    normalize_media_status,
    session_status_for,
)


logger = logging.getLogger(__name__)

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

    def _enqueue_command(
        self,
        camera: Camera,
        command_type: StreamCommandType,
    ) -> str:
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

    def _record_control_audit(
        self,
        *,
        action: str,
        result: str,
        actor_user_id: int | None,
        camera: Camera,
    ) -> None:
        if actor_user_id is None:
            return
        add_audit_log(
            self.db,
            action=action,
            result=result,
            actor_user_id=actor_user_id,
            target_type="CAMERA",
            target_id=camera.camera_id,
            detail={"operationVersion": camera.operation_version},
        )

    def _commit_control_transaction(self, error_message: str) -> None:
        try:
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise AppException(
                status_code=500,
                code="DATABASE_ERROR",
                message=error_message,
            ) from exc

    def _get_latest_session(self, camera_pk: int) -> StreamSession | None:
        result = self.db.execute(
            select(StreamSession)
            .where(StreamSession.camera_id == camera_pk)
            .order_by(desc(StreamSession.id))
            .limit(1)
        )
        return result.scalar_one_or_none()

    def _validate_media_status(self, media_status: str) -> MediaStatus:
        try:
            return normalize_media_status(media_status)
        except InvalidMediaStatus as exc:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_INVALID_STATUS",
                message=f"unexpected media status: {media_status}",
            ) from exc

    def _apply_media_state(
        self,
        camera: Camera,
        latest_session: StreamSession | None,
        media_status: MediaStatus,
        hls_url: str,
        now: datetime,
    ) -> tuple[StreamSession | None, bool]:
        """Make the database reflect media-server state without reviving a stopped camera."""
        if conflicts_with_desired_state(
            desired_status=camera.desired_status,
            media_status=media_status,
        ):
            # A publisher can keep sending after a stop, so its path stays active.
            media_status = MediaStatus.STOPPED

        new_camera_status = camera_status_for(media_status).value
        changed = camera.status != new_camera_status
        if changed:
            camera.status = new_camera_status
            camera.updated_at = now

        session = latest_session
        session_is_active = bool(
            session and is_active_session_status(session.status)
        )

        if is_active_media_status(media_status) and not session_is_active:
            session = StreamSession(
                camera_id=camera.id,
                status=session_status_for(media_status).value,
                hls_url=hls_url,
                started_at=now,
                stopped_at=None,
                created_at=now,
                updated_at=now,
            )
            self.db.add(session)
            changed = True
        elif session_is_active and session:
            new_session_status = session_status_for(media_status).value
            session_changed = (
                session.status != new_session_status
                or session.hls_url != hls_url
            )
            if is_terminal_media_status(media_status) and session.stopped_at is None:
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

    async def start_stream(
        self,
        camera_id: str,
        *,
        actor_user_id: int | None = None,
    ) -> StreamControlResponse:
        async with _stream_operation_lock(camera_id):
            return await self._start_stream_locked(camera_id, actor_user_id)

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
            if is_active_media_status(media_status):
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
                    StreamCommandOutbox.command_type == StreamCommandType.START.value,
                    StreamCommandOutbox.status.in_(
                        (
                            StreamCommandStatus.PENDING.value,
                            StreamCommandStatus.PROCESSING.value,
                            StreamCommandStatus.FAILED.value,
                        )
                    ),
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
                    StreamCommandOutbox.command_type == StreamCommandType.START.value,
                    StreamCommandOutbox.status.in_(
                        (
                            StreamCommandStatus.PENDING.value,
                            StreamCommandStatus.PROCESSING.value,
                            StreamCommandStatus.FAILED.value,
                        )
                    ),
                )
            ).first()
            if pending:
                self.db.rollback()
                return False
            camera.operation_version += 1
            camera.status = CameraStatus.STARTING.value
            camera.updated_at = datetime.now(UTC).replace(tzinfo=None)
            self._enqueue_command(camera, StreamCommandType.START)
            self.db.commit()
            return True

    async def _start_stream_locked(
        self,
        camera_id: str,
        actor_user_id: int | None,
    ) -> StreamControlResponse:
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
            if actor_user_id is None:
                self.db.rollback()
            else:
                self._record_control_audit(
                    action="STREAM_START",
                    result="NOOP",
                    actor_user_id=actor_user_id,
                    camera=camera,
                )
                self._commit_control_transaction(
                    "스트리밍 시작 감사 로그를 저장하지 못했습니다."
                )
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
        self._enqueue_command(camera, StreamCommandType.START)
        self._record_control_audit(
            action="STREAM_START",
            result="QUEUED",
            actor_user_id=actor_user_id,
            camera=camera,
        )
        self._commit_control_transaction("스트리밍 시작 명령을 저장하지 못했습니다.")
        self.db.refresh(session)

        return StreamControlResponse(
            camera_id=camera.camera_id,
            status=camera.status,
            hls_url=session.hls_url,
            started_at=session.started_at,
            session_id=session.id,
            message="Stream start was queued",
        )

    async def stop_stream(
        self,
        camera_id: str,
        *,
        actor_user_id: int | None = None,
    ) -> StreamControlResponse:
        async with _stream_operation_lock(camera_id):
            return await self._stop_stream_locked(camera_id, actor_user_id)

    async def _stop_stream_locked(
        self,
        camera_id: str,
        actor_user_id: int | None,
    ) -> StreamControlResponse:
        camera = self._get_camera_for_update(camera_id)
        latest_session = self._get_latest_session(camera.id)
        now = datetime.now(UTC).replace(tzinfo=None)

        if camera.desired_status == CameraStatus.STOPPED.value:
            if actor_user_id is None:
                self.db.rollback()
            else:
                self._record_control_audit(
                    action="STREAM_STOP",
                    result="NOOP",
                    actor_user_id=actor_user_id,
                    camera=camera,
                )
                self._commit_control_transaction(
                    "스트리밍 중지 감사 로그를 저장하지 못했습니다."
                )
            return StreamControlResponse(
                camera_id=camera.camera_id,
                status=CameraStatus.STOPPED.value,
                stopped_at=latest_session.stopped_at if latest_session else now,
                session_id=latest_session.id if latest_session else None,
                hls_url=latest_session.hls_url if latest_session else None,
                message="Stream is already stopped",
            )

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

        self._enqueue_command(camera, StreamCommandType.STOP)
        self._record_control_audit(
            action="STREAM_STOP",
            result="QUEUED",
            actor_user_id=actor_user_id,
            camera=camera,
        )
        self._commit_control_transaction("스트리밍 중지 후 DB 갱신에 실패했습니다.")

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
        if not is_current_operation(
            current_version=camera.operation_version,
            callback_version=payload.operation_version,
        ):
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
        if conflicts_with_desired_state(
            desired_status=camera.desired_status,
            media_status=media_status,
        ):
            logger.info(
                "ignored callback that conflicts with desired STOPPED state camera=%s",
                camera.camera_id,
            )
            return
        new_camera_status = camera_status_for(media_status).value
        new_session_status = session_status_for(media_status).value

        camera.status = new_camera_status
        camera.updated_at = now

        if latest_session:
            latest_session.status = new_session_status
            latest_session.updated_at = now
            if (
                is_terminal_media_status(media_status)
                and latest_session.stopped_at is None
            ):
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
