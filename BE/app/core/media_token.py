from datetime import UTC, datetime, timedelta

from jose import jwt

from app.core.config import settings


def create_media_read_token(*, user_id: int, camera_id: str, stream_key: str) -> tuple[str, datetime]:
    """Issue a short-lived token scoped to one live MediaMTX path."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.media_token_expire_seconds)
    path = f"live/{stream_key}"
    payload = {
        "sub": str(user_id),
        "type": "media",
        "camera_id": camera_id,
        "path": path,
        "actions": ["read"],
        "iss": settings.media_token_issuer,
        "aud": settings.media_token_audience,
        "iat": now,
        "exp": expires_at,
    }
    token = jwt.encode(
        payload,
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )
    return token, expires_at


def create_media_publish_token(*, camera_id: str, stream_key: str) -> tuple[str, datetime]:
    """Issue a camera-scoped token for RTMP publishing."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(days=settings.media_publish_token_expire_days)
    path = f"live/{stream_key}"
    payload = {
        "sub": f"camera:{camera_id}",
        "type": "media-publish",
        "camera_id": camera_id,
        "path": path,
        "actions": ["publish"],
        "iss": settings.media_token_issuer,
        "aud": settings.media_token_audience,
        "iat": now,
        "exp": expires_at,
    }
    token = jwt.encode(
        payload,
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )
    return token, expires_at


def build_publish_url(*, stream_key: str, token: str) -> str:
    base_url = settings.media_rtmp_base_url.rstrip("/")
    return f"{base_url}/live/{stream_key}?token={token}"
