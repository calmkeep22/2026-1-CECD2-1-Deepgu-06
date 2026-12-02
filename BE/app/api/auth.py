from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.auth import create_access_token, verify_password
from app.core.database import get_db
from app.core.exceptions import AppException
from app.models.user import User
from app.schemas.user import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from app.services.user_service import UserService
from app.utils.response import success_response

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    service = UserService(db)
    user = service.register(payload)
    return success_response(data=UserResponse.model_validate(user))


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()

    if not user or not verify_password(payload.password, user.password_hash):
        raise AppException(status_code=401, code="INVALID_CREDENTIALS", message="이메일 또는 비밀번호가 올바르지 않습니다.")

    if user.status == "PENDING":
        raise AppException(status_code=403, code="PENDING_APPROVAL", message="관리자 승인 대기 중입니다.")

    if user.status == "INACTIVE":
        raise AppException(status_code=403, code="ACCOUNT_INACTIVE", message="비활성화된 계정입니다.")

    token = create_access_token(user.id, user.role)
    return success_response(data=TokenResponse(access_token=token))


@router.post("/demo")
def demo_login(db: Session = Depends(get_db)):
    """Issue a short-lived session for the restricted portfolio account."""
    from app.core.config import settings

    if not settings.demo_enabled:
        raise AppException(404, "DEMO_DISABLED", "포트폴리오 체험 모드가 비활성화되어 있습니다.")

    user = db.query(User).filter(User.email == settings.demo_user_email).first()
    if not user or user.status != "ACTIVE" or user.role != "USER":
        raise AppException(503, "DEMO_UNAVAILABLE", "체험 계정을 준비하는 중입니다.")

    token = create_access_token(
        user.id,
        user.role,
        expires_minutes=settings.demo_token_expire_minutes,
        demo=True,
    )
    return success_response(data=TokenResponse(access_token=token))
