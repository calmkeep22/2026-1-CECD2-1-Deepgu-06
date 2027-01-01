import asyncio
import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app.clients.s3_client import generate_presigned_url
from app.core.auth import get_current_user, require_admin
from app.core.broadcaster import subscribe
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.sse_ticket import consume_sse_ticket, issue_sse_ticket
from app.models.user import User
from app.schemas.event import (
    EventDetail,
    EventItem,
    EventListResponse,
    EventStatusUpdateRequest,
    SseTicketRequest,
    SseTicketResponse,
)
from app.services.camera_access_policy import CameraAccessPolicy
from app.services.event_service import EventService
from app.services.audit_service import add_audit_log
from app.utils.response import success_response

router = APIRouter(prefix="/api/events", tags=["events"])


@router.post("/stream-ticket", response_model=dict)
def create_event_stream_ticket(
    payload: SseTicketRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    CameraAccessPolicy(db, current_user).require_camera(payload.camera_id)
    ticket = issue_sse_ticket(user_id=current_user.id, camera_id=payload.camera_id)
    return success_response(
        SseTicketResponse(
            ticket=ticket,
            expires_in=settings.sse_token_expire_seconds,
        ).model_dump()
    )


# The checks below block, so this is a plain def that runs in a worker thread.
@router.get("/stream")
def event_stream(
    ticket: str = Query(...),
    last_event_id: str | None = Query(default=None),
    # Give the connection back before streaming. By default it is kept until the
    # response ends, which for an open stream can take minutes.
    db: Session = Depends(get_db, scope="function"),
):
    claims = consume_sse_ticket(ticket)
    user = db.get(User, claims.user_id)
    if not user or user.status != "ACTIVE":
        raise AppException(status_code=401, code="UNAUTHORIZED", message="인증이 필요합니다.")
    CameraAccessPolicy(db, user).require_camera(claims.camera_id)

    async def generator():
        try:
            async with asyncio.timeout(settings.sse_connection_max_seconds):
                async for event_id, event in subscribe(claims.camera_id, last_event_id):
                    yield {
                        "id": event_id,
                        "data": json.dumps(event, ensure_ascii=False),
                    }
        except TimeoutError:
            return
    return EventSourceResponse(generator())


@router.get("", response_model=dict)
def list_events(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    camera_id: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    access_policy = CameraAccessPolicy(db, current_user)
    allowed = access_policy.get_allowed_camera_ids()
    if camera_id:
        access_policy.require_camera(camera_id)
    items, total = EventService.list_events(
        db, page=page, size=size, status=status, camera_id=camera_id, allowed_camera_ids=allowed
    )
    return success_response(
        EventListResponse(
            items=[EventItem.model_validate(e) for e in items],
            total=total,
            page=page,
            size=size,
        ).model_dump()
    )


@router.get("/{event_id}", response_model=dict)
def get_event(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    event = EventService.get(db, event_id)
    if not event:
        raise AppException(status_code=404, code="EVENT_NOT_FOUND", message="이벤트를 찾을 수 없습니다.")
    CameraAccessPolicy(db, current_user).require_camera(event.camera_id)

    detail = EventDetail.model_validate(event)
    detail.video_url = generate_presigned_url(event.s3_key) if event.s3_key else None
    if event.thumbnail_s3_keys:
        try:
            keys = json.loads(event.thumbnail_s3_keys)
        except json.JSONDecodeError:
            keys = []
    else:
        keys = []
    detail.thumbnail_urls = [url for url in (generate_presigned_url(key) for key in keys) if url]
    return success_response(detail.model_dump())


@router.patch("/{event_id}/status", response_model=dict)
def update_event_status(
    event_id: int,
    payload: EventStatusUpdateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    event = EventService.get(db, event_id)
    if not event:
        raise AppException(status_code=404, code="EVENT_NOT_FOUND", message="이벤트를 찾을 수 없습니다.")
    updated = EventService.update_status(db, event, payload.status)
    add_audit_log(db, action="EVENT_STATUS_UPDATE", result="SUCCESS", actor_user_id=admin.id, target_type="EVENT", target_id=event_id, detail={"status": payload.status})
    db.commit()
    return success_response(EventItem.model_validate(updated).model_dump())
