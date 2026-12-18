import json
import logging
from dataclasses import dataclass
from datetime import datetime, UTC

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients import s3_client
from app.core.enums import EventStatus
from app.core.exceptions import AppException
from app.models.camera import Camera
from app.models.event import Event
from app.schemas.event import EventCreateRequest
from app.services.event_outbox_service import add_event_notification


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EventCreateResult:
    event: Event
    created: bool


class EventService:
    ALLOWED_STATUSES = {s.value for s in EventStatus}

    @staticmethod
    def _notification_payload(event: Event) -> dict:
        return {
            "event_id": event.id,
            "ai_event_id": event.ai_event_id,
            "camera_id": event.camera_id,
            "anomaly_type": event.anomaly_type,
            "confidence": event.confidence,
            "detected_at": event.detected_at.isoformat(),
        }

    @staticmethod
    def _add_notification(db: Session, event: Event) -> None:
        add_event_notification(
            db,
            event_id=event.id,
            camera_id=event.camera_id,
            payload=EventService._notification_payload(event),
        )

    @staticmethod
    def _cleanup_uploaded_objects(s3_keys: list[str]) -> None:
        if not s3_keys:
            return
        try:
            s3_client.delete_event_objects(s3_keys)
        except Exception:
            logger.exception("failed to clean up unreferenced event media")

    @staticmethod
    def _require_camera(db: Session, camera_id: str) -> Camera:
        camera = db.query(Camera).filter(Camera.camera_id == camera_id).first()
        if camera is None:
            raise AppException(
                status_code=404,
                code="CAMERA_NOT_FOUND",
                message="존재하지 않는 카메라입니다.",
            )
        return camera

    @staticmethod
    def _find_ai_event(
        db: Session,
        camera_id: str,
        ai_event_id: str | None,
    ) -> Event | None:
        if not ai_event_id:
            return None
        return (
            db.query(Event)
            .filter(
                Event.camera_id == camera_id,
                Event.ai_event_id == ai_event_id,
            )
            .first()
        )

    @staticmethod
    def create(db: Session, payload: EventCreateRequest, video_bytes: bytes | None) -> Event:
        EventService._require_camera(db, payload.camera_id)

        s3_key = None
        if video_bytes:
            s3_key = s3_client.upload_event_video(video_bytes, payload.camera_id, payload.detected_at)

        event = Event(
            camera_id=payload.camera_id,
            detected_at=payload.detected_at,
            anomaly_type=payload.anomaly_type,
            confidence=payload.confidence,
            description=payload.description,
            s3_key=s3_key,
            status=EventStatus.UNREVIEWED.value,
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
        db.add(event)
        try:
            db.flush()
            EventService._add_notification(db, event)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            EventService._cleanup_uploaded_objects([s3_key] if s3_key else [])
            raise AppException(
                status_code=409,
                code="EVENT_INTEGRITY_ERROR",
                message="이벤트 저장 중 무결성 오류가 발생했습니다.",
            ) from exc
        except Exception:
            db.rollback()
            EventService._cleanup_uploaded_objects([s3_key] if s3_key else [])
            raise
        db.refresh(event)
        return event

    @staticmethod
    def create_from_event_payload(
        db: Session,
        payload: EventCreateRequest,
        *,
        ai_event_id: str | None = None,
        ended_at: datetime | None = None,
        duration_sec: float | None = None,
        video_bytes: bytes | None = None,
        thumbnail_bytes_list: list[bytes] | None = None,
    ) -> EventCreateResult:
        EventService._require_camera(db, payload.camera_id)

        existing = EventService._find_ai_event(db, payload.camera_id, ai_event_id)
        if existing is not None:
            return EventCreateResult(event=existing, created=False)

        s3_key = None
        thumbnail_keys = []
        uploaded_keys = []
        try:
            if video_bytes:
                s3_key = s3_client.upload_event_video(
                    video_bytes,
                    payload.camera_id,
                    payload.detected_at,
                )
                uploaded_keys.append(s3_key)

            for image_bytes in thumbnail_bytes_list or []:
                if not image_bytes:
                    continue
                thumb_key = s3_client.upload_event_thumbnail(
                    image_bytes,
                    payload.camera_id,
                    payload.detected_at,
                )
                thumbnail_keys.append(thumb_key)
                uploaded_keys.append(thumb_key)
        except Exception:
            EventService._cleanup_uploaded_objects(uploaded_keys)
            raise

        event = Event(
            camera_id=payload.camera_id,
            ai_event_id=ai_event_id,
            detected_at=payload.detected_at,
            ended_at=ended_at,
            duration_sec=duration_sec,
            anomaly_type=payload.anomaly_type,
            confidence=payload.confidence,
            description=payload.description,
            s3_key=s3_key,
            thumbnail_s3_keys=json.dumps(thumbnail_keys, ensure_ascii=False) if thumbnail_keys else None,
            status=EventStatus.UNREVIEWED.value,
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
        db.add(event)
        try:
            db.flush()
            EventService._add_notification(db, event)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            existing = EventService._find_ai_event(db, payload.camera_id, ai_event_id)
            if existing is not None:
                EventService._cleanup_uploaded_objects(uploaded_keys)
                return EventCreateResult(event=existing, created=False)
            EventService._cleanup_uploaded_objects(uploaded_keys)
            raise AppException(
                status_code=409,
                code="EVENT_INTEGRITY_ERROR",
                message="이벤트 저장 중 무결성 오류가 발생했습니다.",
            ) from exc
        except Exception:
            db.rollback()
            EventService._cleanup_uploaded_objects(uploaded_keys)
            raise
        db.refresh(event)
        return EventCreateResult(event=event, created=True)

    @staticmethod
    def list_events(
        db: Session,
        page: int = 1,
        size: int = 20,
        status: str | None = None,
        camera_id: str | None = None,
        allowed_camera_ids: list[str] | None = None,
    ) -> tuple[list[Event], int]:
        query = db.query(Event)
        if allowed_camera_ids is not None:
            query = query.filter(Event.camera_id.in_(allowed_camera_ids))
        if status:
            query = query.filter(Event.status == status)
        if camera_id:
            query = query.filter(Event.camera_id == camera_id)
        total = query.count()
        items = query.order_by(Event.detected_at.desc()).offset((page - 1) * size).limit(size).all()
        return items, total

    @staticmethod
    def get(db: Session, event_id: int) -> Event | None:
        return db.get(Event, event_id)

    @staticmethod
    def update_status(db: Session, event: Event, status: str) -> Event:
        if status not in EventService.ALLOWED_STATUSES:
            raise AppException(status_code=400, code="INVALID_STATUS", message="유효하지 않은 상태값입니다.")
        event.status = status
        db.commit()
        db.refresh(event)
        return event
