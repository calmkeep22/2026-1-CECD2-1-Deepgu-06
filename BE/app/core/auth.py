from datetime import datetime, timedelta, UTC
import uuid

import base64
import hashlib

import bcrypt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.auth_security import (
    consume_refresh_jti,
    delete_refresh_jti,
    is_jti_revoked,
    revoke_jti,
    store_refresh_jti,
)
from app.core.database import get_db
from app.core.exceptions import AppException
from app.models.user import User

bearer_scheme = HTTPBearer()


def _prepare(password: str) -> bytes:
    """SHA-256 전처리로 bcrypt 72바이트 제한 우회"""
    return base64.b64encode(hashlib.sha256(password.encode()).digest())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_prepare(password), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(_prepare(plain), hashed.encode())


def create_access_token(
    user_id: int,
    role: str,
    *,
    expires_minutes: int | None = None,
    demo: bool = False,
    token_version: int = 0,
) -> str:
    now = datetime.now(UTC)
    expire = now + timedelta(
        minutes=expires_minutes or settings.jwt_expire_minutes
    )
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "jti": str(uuid.uuid4()),
        "ver": token_version,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": expire,
    }
    if demo:
        payload["demo"] = True
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
        if payload.get("type") != "access" or not payload.get("jti"):
            raise JWTError("invalid token type")
        if is_jti_revoked(str(payload["jti"])):
            raise JWTError("revoked token")
        return payload
    except JWTError:
        raise AppException(status_code=401, code="INVALID_TOKEN", message="유효하지 않은 토큰입니다.")


def _get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    payload = _decode_token(credentials.credentials)
    user_id = int(payload.get("sub", 0))

    user = db.get(User, user_id)
    if not user or user.status != "ACTIVE":
        raise AppException(status_code=401, code="UNAUTHORIZED", message="인증이 필요합니다.")
    if int(payload.get("ver", -1)) != getattr(user, "token_version", 0):
        raise AppException(status_code=401, code="INVALID_TOKEN", message="유효하지 않은 토큰입니다.")
    is_demo_session = payload.get("demo") is True
    if is_demo_session and user.email != settings.demo_user_email:
        raise AppException(status_code=401, code="INVALID_TOKEN", message="유효하지 않은 토큰입니다.")
    # Request-scoped marker only; this is not a mapped SQLAlchemy column.
    user.is_demo_session = is_demo_session
    return user


def get_current_user(user: User = Depends(_get_current_user)) -> User:
    return user


def require_admin(user: User = Depends(_get_current_user)) -> User:
    if user.role != "ADMIN" or getattr(user, "is_demo_session", False):
        raise AppException(status_code=403, code="FORBIDDEN", message="관리자 권한이 필요합니다.")
    return user


def revoke_access_token(token: str) -> None:
    payload = _decode_token(token)
    expires_at = int(payload["exp"])
    remaining = expires_at - int(datetime.now(UTC).timestamp())
    revoke_jti(jti=str(payload["jti"]), expires_in_seconds=remaining)


def create_refresh_token(user_id: int, token_version: int) -> str:
    now = datetime.now(UTC)
    expire = now + timedelta(days=settings.refresh_token_expire_days)
    jti = str(uuid.uuid4())
    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": jti,
        "ver": token_version,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": expire,
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    store_refresh_jti(
        user_id=user_id,
        jti=jti,
        expires_in_seconds=int((expire - now).total_seconds()),
    )
    return token


def consume_refresh_token(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
        if payload.get("type") != "refresh" or not payload.get("jti"):
            raise JWTError("invalid refresh token")
        user_id = int(payload["sub"])
    except (JWTError, KeyError, TypeError, ValueError) as exc:
        raise AppException(401, "INVALID_REFRESH_TOKEN", "유효하지 않은 세션입니다.") from exc
    consume_refresh_jti(user_id=user_id, jti=str(payload["jti"]))
    return payload


def revoke_refresh_token(token: str) -> None:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
        if payload.get("type") == "refresh" and payload.get("jti"):
            delete_refresh_jti(str(payload["jti"]))
    except JWTError:
        return
