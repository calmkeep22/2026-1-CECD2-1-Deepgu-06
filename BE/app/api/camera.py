from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, require_admin
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.media_token import build_publish_url, create_media_publish_token
from app.models.user import User
from app.schemas.camera import CameraCreateRequest, CameraUpdateRequest
from app.services.camera_access_policy import CameraAccessPolicy
from app.services.camera_service import CameraService
from app.services.audit_service import add_audit_log
from app.utils.response import success_response


router = APIRouter(prefix="/api/cameras", tags=["Cameras"])


def serialize_camera_list_item(camera):
    return {
        "id": camera.id,
        "cameraId": camera.camera_id,
        "name": camera.name,
        "location": camera.location,
        "status": camera.status,
        "active": camera.active,
    }


def serialize_camera_detail(camera, *, include_stream_key: bool = False):
    data = {
        "id": camera.id,
        "cameraId": camera.camera_id,
        "name": camera.name,
        "location": camera.location,
        "description": camera.description,
        "status": camera.status,
        "active": camera.active,
        "createdAt": camera.created_at,
        "updatedAt": camera.updated_at,
    }
    if include_stream_key:
        data["streamKey"] = camera.stream_key
    return data


def serialize_publish_credentials(camera):
    token, expires_at = create_media_publish_token(
        camera_id=camera.camera_id,
        stream_key=camera.stream_key,
    )
    return {
        "publishToken": token,
        "publishTokenExpiresAt": expires_at,
        "publishUrl": build_publish_url(stream_key=camera.stream_key, token=token),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_camera(
    payload: CameraCreateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camera = CameraService.create_camera(db, payload)
    add_audit_log(db, action="CAMERA_CREATE", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=camera.camera_id)
    db.commit()
    data = serialize_camera_detail(camera, include_stream_key=True)
    data.update(serialize_publish_credentials(camera))
    return success_response(data=data)


@router.post("/{cameraId}/publish-token")
def issue_camera_publish_token(
    cameraId: str,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camera = CameraService.get_camera_by_camera_id(db, cameraId)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")
    if not camera.active:
        raise AppException(status_code=409, code="CAMERA_INACTIVE", message="비활성화된 카메라입니다.")
    credentials = serialize_publish_credentials(camera)
    add_audit_log(db, action="PUBLISH_TOKEN_ISSUE", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=cameraId)
    db.commit()
    credentials["path"] = f"live/{camera.stream_key}"
    return success_response(data=credentials)


@router.get("")
def get_cameras(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    access_policy = CameraAccessPolicy(db, current_user)
    allowed_camera_ids = access_policy.get_allowed_camera_ids()
    if allowed_camera_ids is None:
        cameras = CameraService.get_camera_list(db)
    else:
        cameras = CameraService.get_camera_list_by_camera_ids(db, allowed_camera_ids)

    return success_response(data=[serialize_camera_list_item(c) for c in cameras])


@router.get("/{cameraId}")
def get_camera(
    cameraId: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    access_policy = CameraAccessPolicy(db, current_user)
    camera = access_policy.get_camera(cameraId)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")

    if not access_policy.can_access(camera):
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")

    return success_response(
        data=serialize_camera_detail(camera, include_stream_key=current_user.role == "ADMIN")
    )


@router.patch("/{cameraId}")
def update_camera(
    cameraId: str,
    payload: CameraUpdateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camera = CameraService.get_camera_by_camera_id(db, cameraId)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")

    updated_camera = CameraService.update_camera(db, camera, payload)
    add_audit_log(db, action="CAMERA_UPDATE", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=cameraId, detail={"fields": list(payload.model_dump(exclude_unset=True))})
    db.commit()
    return success_response(data=serialize_camera_detail(updated_camera, include_stream_key=True))


@router.delete("/{cameraId}")
def delete_camera(
    cameraId: str,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camera = CameraService.get_camera_by_camera_id(db, cameraId)
    if not camera:
        raise AppException(status_code=404, code="CAMERA_NOT_FOUND", message="카메라를 찾을 수 없습니다.")

    CameraService.delete_camera(db, camera)
    add_audit_log(db, action="CAMERA_DELETE", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=cameraId)
    db.commit()
    return success_response(data={"cameraId": cameraId, "deleted": True})
