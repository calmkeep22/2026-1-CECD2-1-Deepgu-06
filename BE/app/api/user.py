from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.database import get_db
from app.core.exceptions import AppException
from app.models.camera import Camera
from app.models.camera_assignment import CameraAssignment
from app.models.user import User
from app.schemas.user import AssignCameraRequest, UserResponse
from app.services.user_service import UserService
from app.services.audit_service import add_audit_log
from app.utils.response import success_response

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("")
def get_users(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    service = UserService(db)
    users = service.get_list()
    return success_response(data=[UserResponse.model_validate(u) for u in users])


@router.patch("/{userId}/approve")
def approve_user(
    userId: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    service = UserService(db)
    user = service.approve(userId)
    add_audit_log(db, action="USER_APPROVE", result="SUCCESS", actor_user_id=admin.id, target_type="USER", target_id=userId)
    db.commit()
    return success_response(data=UserResponse.model_validate(user))


@router.delete("/{userId}")
def delete_user(
    userId: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if userId == admin.id:
        raise AppException(409, "CANNOT_DELETE_SELF", "현재 관리자 계정은 삭제할 수 없습니다.")
    service = UserService(db)
    service.delete(userId)
    add_audit_log(db, action="USER_DELETE", result="SUCCESS", actor_user_id=admin.id, target_type="USER", target_id=userId)
    db.commit()
    return success_response(data={"userId": userId, "deleted": True})


@router.post("/cameras/{cameraId}/assign")
def assign_camera(
    cameraId: str,
    payload: AssignCameraRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    service = UserService(db)
    service.assign_camera(cameraId, payload.user_id)
    add_audit_log(db, action="CAMERA_ASSIGN", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=cameraId, detail={"user_id": payload.user_id})
    db.commit()
    return success_response(data={"cameraId": cameraId, "userId": payload.user_id, "assigned": True})


@router.delete("/cameras/{cameraId}/assign/{userId}")
def unassign_camera(
    cameraId: str,
    userId: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    service = UserService(db)
    service.unassign_camera(cameraId, userId)
    add_audit_log(db, action="CAMERA_UNASSIGN", result="SUCCESS", actor_user_id=admin.id, target_type="CAMERA", target_id=cameraId, detail={"user_id": userId})
    db.commit()
    return success_response(data={"cameraId": cameraId, "userId": userId, "unassigned": True})


@router.get("/{userId}/cameras")
def get_user_cameras(
    userId: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    cameras = (
        db.query(Camera)
        .join(CameraAssignment, CameraAssignment.camera_id == Camera.id)
        .filter(CameraAssignment.user_id == userId)
        .all()
    )
    return success_response(data=[{"cameraId": c.camera_id, "name": c.name} for c in cameras])
