import hashlib
import hmac
import time

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.exceptions import AppException


_redis = Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)


def signature_payload(*, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    body_hash = hashlib.sha256(body).hexdigest()
    return f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{body_hash}".encode()


async def verify_internal_request(request: Request) -> None:
    secret = settings.callback_secret.strip()
    if not secret:
        raise AppException(503, "CALLBACK_SECRET_NOT_CONFIGURED", "internal authentication is not configured")

    timestamp = request.headers.get("X-Internal-Timestamp", "")
    nonce = request.headers.get("X-Internal-Nonce", "")
    received = request.headers.get("X-Internal-Signature", "")

    # Local tests and staged upgrades may still use the legacy header. Production never does.
    if not (timestamp and nonce and received):
        legacy = request.headers.get("X-Callback-Secret", "")
        if settings.APP_ENV.lower() != "production" and hmac.compare_digest(legacy, secret):
            return
        raise AppException(401, "UNAUTHORIZED", "signed internal request required")

    try:
        timestamp_value = int(timestamp)
    except ValueError as exc:
        raise AppException(401, "UNAUTHORIZED", "invalid internal timestamp") from exc
    if abs(int(time.time()) - timestamp_value) > settings.internal_signature_max_skew_seconds:
        raise AppException(401, "UNAUTHORIZED", "expired internal signature")
    if len(nonce) < 16 or len(nonce) > 128:
        raise AppException(401, "UNAUTHORIZED", "invalid internal nonce")

    body = await request.body()
    expected = hmac.new(
        secret.encode(),
        signature_payload(
            timestamp=timestamp,
            nonce=nonce,
            method=request.method,
            path=request.url.path,
            body=body,
        ),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(received, expected):
        raise AppException(401, "UNAUTHORIZED", "invalid internal signature")

    try:
        created = await _redis.set(
            f"deepgu:internal-nonce:{nonce}",
            "1",
            ex=settings.internal_signature_max_skew_seconds * 2,
            nx=True,
        )
    except RedisError as exc:
        raise AppException(503, "INTERNAL_AUTH_UNAVAILABLE", "replay protection is unavailable") from exc
    if not created:
        raise AppException(409, "REPLAYED_INTERNAL_REQUEST", "internal request was already used")
