from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.media_token import create_media_read_token
from app.models.user import User
from app.schemas.common import ApiResponse
from app.schemas.stream import (
    StreamControlResponse,
    MediaTokenResponse,
    StreamSessionItem,
    StreamStatusResponse,
)
from app.services.camera_access_policy import CameraAccessPolicy
from app.services.stream_service import StreamService
from app.services.audit_service import add_audit_log

router = APIRouter(prefix="/api/cameras", tags=["streams"])


def _check_camera_access(camera_id: str, current_user: User, db: Session) -> None:
    """관리자가 아닌 경우 할당된 카메라인지 확인한다."""
    access_policy = CameraAccessPolicy(db, current_user)
    if access_policy.allows_all:
        return

    camera = access_policy.get_camera(camera_id)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")
    if not access_policy.can_access(camera):
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")


def _get_authorized_camera(camera_id: str, current_user: User, db: Session):
    access_policy = CameraAccessPolicy(db, current_user)
    camera = access_policy.get_camera(camera_id)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")
    if not access_policy.can_access(camera):
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")
    if not camera.active:
        raise AppException(status_code=409, code="CAMERA_INACTIVE", message="비활성화된 카메라입니다.")
    return camera


@router.post(
    "/{camera_id}/media-token",
    response_model=ApiResponse[MediaTokenResponse],
    status_code=status.HTTP_200_OK,
)
def issue_media_token(
    camera_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if getattr(current_user, "is_demo_session", False) and camera_id != settings.demo_camera_id:
        raise AppException(status_code=403, code="FORBIDDEN", message="체험 카메라만 사용할 수 있습니다.")
    camera = _get_authorized_camera(camera_id, current_user, db)
    token, expires_at = create_media_read_token(
        user_id=current_user.id,
        camera_id=camera.camera_id,
        stream_key=camera.stream_key,
    )
    data = MediaTokenResponse(
        token=token,
        expires_at=expires_at,
        path=f"live/{camera.stream_key}",
    )
    return ApiResponse(success=True, data=data)


@router.post(
    "/{camera_id}/stream/start",
    response_model=ApiResponse[StreamControlResponse],
    status_code=status.HTTP_200_OK,
)
async def start_stream(
    camera_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if getattr(current_user, "is_demo_session", False) and camera_id != settings.demo_camera_id:
        raise AppException(status_code=403, code="FORBIDDEN", message="체험 카메라만 사용할 수 있습니다.")
    _check_camera_access(camera_id, current_user, db)
    service = StreamService(db)
    data = await service.start_stream(camera_id)
    add_audit_log(db, action="STREAM_START", result="QUEUED", actor_user_id=current_user.id, target_type="CAMERA", target_id=camera_id)
    db.commit()
    return ApiResponse(success=True, data=data)


@router.post(
    "/{camera_id}/stream/stop",
    response_model=ApiResponse[StreamControlResponse],
    status_code=status.HTTP_200_OK,
)
async def stop_stream(
    camera_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if getattr(current_user, "is_demo_session", False):
        raise AppException(status_code=403, code="FORBIDDEN", message="체험 영상은 자동으로 종료됩니다.")
    _check_camera_access(camera_id, current_user, db)
    service = StreamService(db)
    data = await service.stop_stream(camera_id)
    add_audit_log(db, action="STREAM_STOP", result="QUEUED", actor_user_id=current_user.id, target_type="CAMERA", target_id=camera_id)
    db.commit()
    return ApiResponse(success=True, data=data)


@router.get(
    "/{camera_id}/stream",
    response_model=ApiResponse[StreamStatusResponse],
    status_code=status.HTTP_200_OK,
)
async def get_stream_status(
    camera_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _check_camera_access(camera_id, current_user, db)
    service = StreamService(db)
    data = await service.get_stream_status(camera_id)
    return ApiResponse(success=True, data=data)


@router.get(
    "/{camera_id}/stream/sessions",
    response_model=ApiResponse[list[StreamSessionItem]],
    status_code=status.HTTP_200_OK,
)
async def get_stream_sessions(
    camera_id: str,
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _check_camera_access(camera_id, current_user, db)
    service = StreamService(db)
    data = await service.get_stream_sessions(camera_id, page, size)
    return ApiResponse(success=True, data=data)
