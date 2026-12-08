import time
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.broadcaster import broadcast as broadcast_event
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.enums import CameraStatus
from app.core.internal_auth import verify_internal_request
from app.core.media_token import create_media_read_token
from app.models.camera import Camera
from app.schemas.event import EventCreateRequest, EventItem
from app.schemas.stream import (
    AiCameraItem,
    AiCameraListResponse,
    AiStreamTokenRequest,
    AiStreamTokenResponse,
    StreamCallbackRequest,
)
from app.services.event_service import EventService
from app.services.event_payload_parser import EventIngestionCommand, parse_event_payload
from app.services.stream_service import StreamService
from app.services.upload_policy import read_validated_upload
from app.utils.response import success_response

router = APIRouter(prefix="/internal", tags=["internal"])


async def require_callback_secret(request: Request) -> None:
    await verify_internal_request(request)


@router.get("/ai/cameras")
def list_ai_cameras(
    db: Session = Depends(get_db),
    _: None = Depends(require_callback_secret),
):
    cameras = (
        db.query(Camera)
        .filter(Camera.active.is_(True), Camera.status == CameraStatus.RUNNING.value)
        .order_by(Camera.id)
        .all()
    )
    return success_response(
        AiCameraListResponse(
            cameras=[AiCameraItem(camera_id=camera.camera_id) for camera in cameras]
        ).model_dump()
    )


@router.post("/ai/stream-token")
def issue_ai_stream_token(
    payload: AiStreamTokenRequest,
    db: Session = Depends(get_db),
    _: None = Depends(require_callback_secret),
):
    camera = db.query(Camera).filter(Camera.camera_id == payload.camera_id).first()
    if camera is None or not camera.active:
        raise AppException(404, "CAMERA_NOT_FOUND", "카메라를 찾을 수 없습니다.")
    token, expires_at = create_media_read_token(
        user_id=0,
        camera_id=camera.camera_id,
        stream_key=camera.stream_key,
    )
    return success_response(
        AiStreamTokenResponse(
            token=token,
            expires_at=expires_at,
            stream_key=camera.stream_key,
            path=f"live/{camera.stream_key}",
        ).model_dump()
    )


@router.post("/streams/callback")
def stream_callback(
    payload: StreamCallbackRequest,
    db: Session = Depends(get_db),
    _: None = Depends(require_callback_secret),
):
    print(f"[METRIC] callback_received camera={payload.camera_id} status={payload.status} ts={time.time():.3f}")
    service = StreamService(db)
    service.handle_callback(payload)
    return {"success": True}

@router.post("/events", status_code=201)
async def create_event(
    camera_id: str = Form(...),
    detected_at: datetime = Form(...),
    anomaly_type: str = Form(...),
    confidence: float = Form(...),
    description: str | None = Form(None),
    video: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    _: None = Depends(require_callback_secret),
):
    payload = EventCreateRequest(
        camera_id=camera_id,
        detected_at=detected_at,
        anomaly_type=anomaly_type,
        confidence=confidence,
        description=description,
    )

    t_recv = time.time()
    video_bytes = (
        await read_validated_upload(video, limit=settings.event_upload_max_bytes, kind="video")
        if video
        else None
    )
    event = EventService.create(db, payload, video_bytes)
    print(f"[METRIC] event_received camera={camera_id} confidence={confidence:.3f} ts={t_recv:.3f}")
    await broadcast_event(camera_id, {
        "camera_id": camera_id,
        "anomaly_type": anomaly_type,
        "confidence": confidence,
        "detected_at": detected_at.isoformat(),
    })
    return success_response(EventItem.model_validate(event).model_dump())


@router.post("/events/broadcast", status_code=200)
async def broadcast_only(
    camera_id: str = Form(...),
    anomaly_type: str = Form("fight"),
    confidence: float = Form(...),
    detected_at: str = Form(...),
    _: None = Depends(require_callback_secret),
):
    await broadcast_event(camera_id, {
        "camera_id": camera_id,
        "anomaly_type": anomaly_type,
        "confidence": confidence,
        "detected_at": detected_at,
    })
    return success_response({"broadcast": True})


@router.post("/event-payloads", status_code=201)
async def create_event_payloads(
    request: Request,
    db: Session = Depends(get_db),
    _: None = Depends(require_callback_secret),
):
    form = await request.form()
    raw_payload = form.get("payload")
    if not raw_payload:
        raise AppException(status_code=400, code="INVALID_PAYLOAD", message="payload field is required")

    commands = parse_event_payload(str(raw_payload), fallback_camera_id=str(form.get("camera_id") or ""))
    if not commands:
        return success_response({"created": [], "count": 0})

    prepared_events: list[tuple[EventIngestionCommand, bytes | None, list[bytes]]] = []
    for command in commands:
        upload = form.get(f"event_{command.index}_video")
        video_bytes = None
        if isinstance(upload, (UploadFile, StarletteUploadFile)):
            video_bytes = await read_validated_upload(
                upload, limit=settings.event_upload_max_bytes, kind="video"
            )

        thumbnail_bytes_list = []
        thumb_index = 1
        while True:
            thumb_upload = form.get(f"event_{command.index}_thumb_{thumb_index}")
            if not isinstance(thumb_upload, (UploadFile, StarletteUploadFile)):
                break
            thumbnail_bytes_list.append(
                await read_validated_upload(
                    thumb_upload,
                    limit=settings.thumbnail_upload_max_bytes,
                    kind="thumbnail",
                )
            )
            thumb_index += 1
        prepared_events.append((command, video_bytes, thumbnail_bytes_list))

    created = []
    for command, video_bytes, thumbnail_bytes_list in prepared_events:
        create_result = EventService.create_from_event_payload(
            db,
            command.payload,
            ai_event_id=command.ai_event_id,
            ended_at=command.ended_at,
            duration_sec=command.duration_sec,
            video_bytes=video_bytes,
            thumbnail_bytes_list=thumbnail_bytes_list,
        )
        if create_result.created:
            t_broadcast = time.time()
            await broadcast_event(command.payload.camera_id, {
                "camera_id": command.payload.camera_id,
                "anomaly_type": command.payload.anomaly_type,
                "confidence": command.payload.confidence,
                "detected_at": command.payload.detected_at.isoformat(),
                "_ts": t_broadcast,
            })
            print(
                f"[METRIC] event_payload_received camera={command.payload.camera_id} "
                f"confidence={command.payload.confidence:.3f} ts={t_broadcast:.3f}"
            )
        created.append(
            {
                "db_event": EventItem.model_validate(create_result.event).model_dump(),
                "event_id": command.ai_event_id,
                "was_created": create_result.created,
                "started_at": command.source.get("started_at"),
                "ended_at": command.source.get("ended_at"),
                "duration_sec": command.source.get("duration_sec"),
                "thumbnail_count": len(thumbnail_bytes_list),
            }
        )

    return success_response({"created": created, "count": len(created)})
