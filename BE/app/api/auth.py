from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.auth import (
    consume_refresh_token,
    create_access_token,
    create_refresh_token,
    hash_password,
    revoke_access_token,
    revoke_refresh_token,
    verify_password,
)
from app.core.auth_security import (
    check_login_rate_limit,
    check_registration_rate_limit,
    clear_login_pair,
)
from app.core.client_ip import get_client_ip
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.models.user import User
from app.schemas.user import LoginRequest, RegisterRequest, TokenResponse
from app.services.user_service import UserService
from app.services.audit_service import add_audit_log
from app.utils.response import success_response

router = APIRouter(prefix="/api/auth", tags=["auth"])
_DUMMY_PASSWORD_HASH = hash_password("deepgu-dummy-password")
_optional_bearer = HTTPBearer(auto_error=False)


def _set_refresh_cookie(response: Response, token: str) -> None:
    production = settings.APP_ENV.lower() == "production"
    response.set_cookie(
        settings.refresh_cookie_name,
        token,
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        httponly=True,
        secure=production,
        samesite="none" if production else "lax",
        path="/api/auth",
    )


def _require_allowed_origin(request: Request) -> None:
    origin = request.headers.get("Origin")
    if origin and origin not in settings.cors_origins:
        raise AppException(403, "FORBIDDEN_ORIGIN", "허용되지 않은 요청 출처입니다.")


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    check_registration_rate_limit(client_ip=get_client_ip(request))
    service = UserService(db)
    user = service.register(payload)
    add_audit_log(
        db,
        action="AUTH_REGISTER_REQUEST",
        result="ACCEPTED",
        target_type="USER",
        target_id=user.id if user else None,
    )
    db.commit()
    return success_response(data={"registration_received": True})


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    client_ip = get_client_ip(request)
    check_login_rate_limit(client_ip=client_ip, email=payload.email)
    user = db.query(User).filter(User.email == payload.email.strip().lower()).first()

    password_matches = verify_password(
        payload.password,
        user.password_hash if user else _DUMMY_PASSWORD_HASH,
    )
    if not user or not password_matches:
        add_audit_log(
            db,
            action="AUTH_LOGIN",
            result="FAILED",
            target_type="USER",
            detail={"reason": "INVALID_CREDENTIALS"},
        )
        db.commit()
        raise AppException(status_code=401, code="INVALID_CREDENTIALS", message="이메일 또는 비밀번호가 올바르지 않습니다.")

    if user.status == "PENDING":
        add_audit_log(db, action="AUTH_LOGIN", result="DENIED", actor_user_id=user.id, target_type="USER", target_id=user.id, detail={"reason": "PENDING_APPROVAL"})
        db.commit()
        raise AppException(status_code=403, code="PENDING_APPROVAL", message="관리자 승인 대기 중입니다.")

    if user.status == "INACTIVE":
        add_audit_log(db, action="AUTH_LOGIN", result="DENIED", actor_user_id=user.id, target_type="USER", target_id=user.id, detail={"reason": "ACCOUNT_INACTIVE"})
        db.commit()
        raise AppException(status_code=403, code="ACCOUNT_INACTIVE", message="비활성화된 계정입니다.")

    clear_login_pair(client_ip=client_ip, email=payload.email)
    token_version = getattr(user, "token_version", 0)
    token = create_access_token(user.id, user.role, token_version=token_version)
    refresh_token = create_refresh_token(user.id, token_version)
    _set_refresh_cookie(response, refresh_token)
    add_audit_log(db, action="AUTH_LOGIN", result="SUCCESS", actor_user_id=user.id, target_type="USER", target_id=user.id)
    db.commit()
    return success_response(data=TokenResponse(access_token=token))


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    credentials: HTTPAuthorizationCredentials | None = Depends(_optional_bearer),
    db: Session = Depends(get_db),
):
    _require_allowed_origin(request)
    if credentials:
        try:
            revoke_access_token(credentials.credentials)
        except AppException:
            # Logout must still clear the refresh session when the short-lived
            # access token has expired or has already been revoked.
            pass
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    if refresh_token:
        revoke_refresh_token(refresh_token)
    add_audit_log(db, action="AUTH_LOGOUT", result="SUCCESS", target_type="SESSION")
    db.commit()
    response.delete_cookie(settings.refresh_cookie_name, path="/api/auth")
    return None


@router.post("/refresh")
def refresh_session(request: Request, response: Response, db: Session = Depends(get_db)):
    _require_allowed_origin(request)
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    if not refresh_token:
        raise AppException(401, "INVALID_REFRESH_TOKEN", "유효하지 않은 세션입니다.")
    payload = consume_refresh_token(refresh_token)
    user = db.get(User, int(payload["sub"]))
    if (
        not user
        or user.status != "ACTIVE"
        or int(payload.get("ver", -1)) != user.token_version
    ):
        raise AppException(401, "INVALID_REFRESH_TOKEN", "유효하지 않은 세션입니다.")
    next_refresh = create_refresh_token(user.id, user.token_version)
    _set_refresh_cookie(response, next_refresh)
    access_token = create_access_token(user.id, user.role, token_version=user.token_version)
    return success_response(data=TokenResponse(access_token=access_token))


@router.post("/demo")
def demo_login(db: Session = Depends(get_db)):
    """Issue a short-lived session for the restricted portfolio account."""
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
        token_version=getattr(user, "token_version", 0),
    )
    return success_response(data=TokenResponse(access_token=token))
