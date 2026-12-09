from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from app.core import internal_auth


def _request(body: bytes, headers: dict[str, str], path: str):
    return SimpleNamespace(
        headers=headers,
        method="POST",
        url=SimpleNamespace(path=path),
        body=AsyncMock(return_value=body),
    )


@pytest.mark.asyncio
async def test_internal_signature_claims_nonce_in_redis(monkeypatch):
    monkeypatch.setattr(internal_auth.settings, "app_env", "production")
    redis = AsyncMock()
    redis.set.return_value = True
    monkeypatch.setattr(internal_auth, "_redis", redis)

    path = "/streams/camera-01/start"
    body, headers = internal_auth.signed_json_request(
        internal_auth.settings.callback_secret,
        f"http://media.internal{path}",
        {"stream_key": "stream-01"},
    )

    await internal_auth.verify_internal_request(_request(body, headers, path))

    nonce = headers["X-Internal-Nonce"]
    redis.set.assert_awaited_once_with(
        f"deepgu:media:internal-nonce:{nonce}",
        "1",
        ex=internal_auth.settings.internal_signature_max_skew_seconds * 2,
        nx=True,
    )


@pytest.mark.asyncio
async def test_internal_signature_rejects_replayed_nonce(monkeypatch):
    monkeypatch.setattr(internal_auth.settings, "app_env", "production")
    redis = AsyncMock()
    redis.set.return_value = False
    monkeypatch.setattr(internal_auth, "_redis", redis)

    path = "/streams/camera-01/stop"
    body, headers = internal_auth.signed_json_request(
        internal_auth.settings.callback_secret,
        f"http://media.internal{path}",
        {"operation_id": "operation-01"},
    )

    with pytest.raises(HTTPException) as exc_info:
        await internal_auth.verify_internal_request(_request(body, headers, path))

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "replayed internal request"


@pytest.mark.asyncio
async def test_internal_signature_fails_closed_when_redis_is_unavailable(monkeypatch):
    monkeypatch.setattr(internal_auth.settings, "app_env", "production")
    redis = AsyncMock()
    redis.set.side_effect = RedisError("redis unavailable")
    monkeypatch.setattr(internal_auth, "_redis", redis)

    path = "/streams/camera-01/start"
    body, headers = internal_auth.signed_json_request(
        internal_auth.settings.callback_secret,
        f"http://media.internal{path}",
        {"stream_key": "stream-01"},
    )

    with pytest.raises(HTTPException) as exc_info:
        await internal_auth.verify_internal_request(_request(body, headers, path))

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "internal replay protection is unavailable"
