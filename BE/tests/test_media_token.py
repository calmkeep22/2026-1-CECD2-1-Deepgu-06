from datetime import UTC, datetime
from types import SimpleNamespace

from jose import jwt

from app.core.config import settings
from app.core.media_token import create_media_publish_token, create_media_read_token


def test_media_token_is_scoped_to_one_stream_path(monkeypatch):
    monkeypatch.setattr(settings, "media_token_expire_seconds", 900)

    token, expires_at = create_media_read_token(
        user_id=7,
        camera_id="camera-01",
        stream_key="stream-secret-01",
    )

    claims = jwt.decode(
        token,
        settings.media_token_secret,
        algorithms=[settings.media_token_algorithm],
        issuer=settings.media_token_issuer,
        audience=settings.media_token_audience,
    )
    assert claims["sub"] == "7"
    assert claims["type"] == "media"
    assert claims["path"] == "live/stream-secret-01"
    assert claims["actions"] == ["read"]
    assert expires_at > datetime.now(UTC)


def test_publish_token_cannot_be_used_as_read_token(monkeypatch):
    monkeypatch.setattr(settings, "media_publish_token_expire_days", 30)

    token, _ = create_media_publish_token(
        camera_id="camera-01",
        stream_key="stream-secret-01",
    )

    claims = jwt.decode(
        token,
        settings.media_token_secret,
        algorithms=[settings.media_token_algorithm],
        issuer=settings.media_token_issuer,
        audience=settings.media_token_audience,
    )
    assert claims["type"] == "media-publish"
    assert claims["path"] == "live/stream-secret-01"
    assert claims["actions"] == ["publish"]


def test_media_token_endpoint_uses_authorized_camera(client, db):
    camera = SimpleNamespace(
        camera_id="camera-01",
        stream_key="stream-secret-01",
        active=True,
    )
    db.query.return_value.filter.return_value.first.return_value = camera

    response = client.post("/api/cameras/camera-01/media-token")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["token_type"] == "Bearer"
    assert data["path"] == "live/stream-secret-01"
    claims = jwt.decode(
        data["token"],
        settings.media_token_secret,
        algorithms=[settings.jwt_algorithm],
        issuer=settings.media_token_issuer,
        audience=settings.media_token_audience,
    )
    assert claims["camera_id"] == "camera-01"
