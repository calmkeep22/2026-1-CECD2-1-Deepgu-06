from fastapi import APIRouter, Depends

from app.clients.media_server_client import MediaServerClient
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.exceptions import AppException
from app.models.user import User
from app.utils.response import success_response


router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.post("/heartbeat")
async def demo_heartbeat(current_user: User = Depends(get_current_user)):
    if not settings.demo_enabled or not getattr(current_user, "is_demo_session", False):
        raise AppException(403, "FORBIDDEN", "체험 세션에서만 사용할 수 있습니다.")
    await MediaServerClient().heartbeat_demo_stream(settings.demo_camera_id)
    return success_response(data={"cameraId": settings.demo_camera_id, "active": True})
