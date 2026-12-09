import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings


_redis = Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)


def signed_json_request(secret: str, url: str, payload: dict) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    path = urlsplit(url).path
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{timestamp}\n{nonce}\nPOST\n{path}\n{body_hash}".encode()
    signature = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
    return body, {
        "Content-Type": "application/json",
        "X-Internal-Timestamp": timestamp,
        "X-Internal-Nonce": nonce,
        "X-Internal-Signature": signature,
    }


async def verify_internal_request(request: Request) -> None:
    if settings.app_env.lower() == "test":
        return
    timestamp = request.headers.get("X-Internal-Timestamp", "")
    nonce = request.headers.get("X-Internal-Nonce", "")
    received = request.headers.get("X-Internal-Signature", "")
    try:
        timestamp_value = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="invalid internal signature") from exc
    now = time.time()
    if abs(now - timestamp_value) > settings.internal_signature_max_skew_seconds:
        raise HTTPException(status_code=401, detail="expired internal signature")
    if len(nonce) < 16 or len(nonce) > 128:
        raise HTTPException(status_code=401, detail="invalid internal nonce")
    body = await request.body()
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{request.method.upper()}\n{request.url.path}\n{body_hash}".encode()
    expected = hmac.new(
        settings.callback_secret.encode(), canonical, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(received, expected):
        raise HTTPException(status_code=401, detail="invalid internal signature")

    try:
        created = await _redis.set(
            f"deepgu:media:internal-nonce:{nonce}",
            "1",
            ex=settings.internal_signature_max_skew_seconds * 2,
            nx=True,
        )
    except RedisError as exc:
        raise HTTPException(
            status_code=503,
            detail="internal replay protection is unavailable",
        ) from exc
    if not created:
        raise HTTPException(status_code=409, detail="replayed internal request")
