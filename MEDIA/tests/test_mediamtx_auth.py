from datetime import UTC, datetime, timedelta

from jose import jwt

from app.core.config import settings


def _read_token(path: str, *, expired: bool = False) -> str:
    now = datetime.now(UTC)
    expires_at = now - timedelta(seconds=1) if expired else now + timedelta(minutes=5)
    return jwt.encode(
        {
            "sub": "7",
            "type": "media",
            "path": path,
            "actions": ["read"],
            "iss": settings.media_token_issuer,
            "aud": settings.media_token_audience,
            "iat": now,
            "exp": expires_at,
        },
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )


def _publish_token(path: str, *, expired: bool = False) -> str:
    now = datetime.now(UTC)
    expires_at = now - timedelta(seconds=1) if expired else now + timedelta(minutes=5)
    return jwt.encode(
        {
            "sub": "camera:demo",
            "type": "media-publish",
            "path": path,
            "actions": ["publish"],
            "iss": settings.media_token_issuer,
            "aud": settings.media_token_audience,
            "iat": now,
            "exp": expires_at,
        },
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )


def test_mediamtx_auth_accepts_scoped_read_token(client):
    response = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={"action": "read", "path": "live/demo", "token": _read_token("live/demo")},
    )

    assert response.status_code == 204


def test_mediamtx_auth_rejects_token_for_another_path(client):
    response = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={"action": "read", "path": "live/other", "token": _read_token("live/demo")},
    )

    assert response.status_code == 401


def test_mediamtx_auth_rejects_expired_read_token(client):
    response = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={"action": "read", "path": "live/demo", "token": _read_token("live/demo", expired=True)},
    )

    assert response.status_code == 401


def test_mediamtx_auth_accepts_publish_token_only_on_its_path(client):
    token = _publish_token("live/demo")
    allowed = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={
            "action": "publish",
            "path": "live/demo",
            "token": token,
        },
    )
    denied = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={
            "action": "publish",
            "path": "live/other",
            "token": token,
        },
    )

    assert allowed.status_code == 204
    assert denied.status_code == 401


def test_mediamtx_auth_rejects_read_token_for_publish(client):
    response = client.post(
        "/internal/mediamtx/auth?secret=test-mediamtx-auth-secret",
        json={"action": "publish", "path": "live/demo", "token": _read_token("live/demo")},
    )

    assert response.status_code == 401


def test_mediamtx_auth_endpoint_requires_internal_secret(client):
    response = client.post(
        "/internal/mediamtx/auth",
        json={"action": "read", "path": "live/demo", "token": _read_token("live/demo")},
    )

    assert response.status_code == 403
