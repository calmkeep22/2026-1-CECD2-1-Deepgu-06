from types import SimpleNamespace

import pytest
from fastapi import Response

from app.api import auth as auth_api
from app.core.auth import hash_password, verify_password
from app.core.config import settings
from app.core.exceptions import AppException


def test_password_hash_round_trip():
    password = "correct horse battery staple"

    hashed = hash_password(password)

    assert hashed != password
    assert verify_password(password, hashed) is True
    assert verify_password("wrong-password", hashed) is False


def test_login_returns_access_token_for_active_user(client, db, monkeypatch):
    user = SimpleNamespace(
        id=10,
        email="active@example.com",
        password_hash="stored-hash",
        role="USER",
        status="ACTIVE",
    )
    db.query.return_value.filter.return_value.first.return_value = user
    monkeypatch.setattr(auth_api, "verify_password", lambda plain, hashed: True)
    monkeypatch.setattr(auth_api, "create_access_token", lambda user_id, role, **kwargs: "signed-token")
    monkeypatch.setattr(auth_api, "create_refresh_token", lambda user_id, token_version: "refresh-token")

    response = client.post(
        "/api/auth/login",
        json={"email": "active@example.com", "password": "password"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "access_token": "signed-token",
        "token_type": "bearer",
    }


def test_login_rejects_pending_user(client, db, monkeypatch):
    user = SimpleNamespace(
        id=11,
        email="pending@example.com",
        password_hash="stored-hash",
        role="USER",
        status="PENDING",
    )
    db.query.return_value.filter.return_value.first.return_value = user
    monkeypatch.setattr(auth_api, "verify_password", lambda plain, hashed: True)

    response = client.post(
        "/api/auth/login",
        json={"email": "pending@example.com", "password": "password"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PENDING_APPROVAL"


def test_login_rejects_invalid_credentials(client, db, monkeypatch):
    db.query.return_value.filter.return_value.first.return_value = None
    monkeypatch.setattr(auth_api, "verify_password", lambda plain, hashed: False)

    response = client.post(
        "/api/auth/login",
        json={"email": "missing@example.com", "password": "password"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_demo_login_returns_short_lived_restricted_token(db, monkeypatch):
    user = SimpleNamespace(id=20, email="demo@example.com", role="USER", status="ACTIVE")
    db.query.return_value.filter.return_value.first.return_value = user
    monkeypatch.setattr(settings, "demo_enabled", True)
    monkeypatch.setattr(settings, "demo_user_email", user.email)
    monkeypatch.setattr(settings, "demo_token_expire_minutes", 30)

    captured = {}

    def fake_token(user_id, role, **kwargs):
        captured.update(user_id=user_id, role=role, **kwargs)
        return "demo-token"

    monkeypatch.setattr(auth_api, "create_access_token", fake_token)

    response = auth_api.demo_login(db)

    assert response["data"].access_token == "demo-token"
    assert captured == {
        "user_id": 20,
        "role": "USER",
        "expires_minutes": 30,
        "demo": True,
        "token_version": 0,
    }


def test_demo_login_is_hidden_when_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "demo_enabled", False)

    with pytest.raises(AppException) as exc_info:
        auth_api.demo_login(db)

    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "DEMO_DISABLED"


def test_refresh_rotates_refresh_token(db, monkeypatch):
    user = SimpleNamespace(id=30, role="USER", status="ACTIVE", token_version=2)
    db.get.return_value = user
    monkeypatch.setattr(
        auth_api,
        "consume_refresh_token",
        lambda token: {"sub": "30", "ver": 2, "jti": "old-refresh"},
    )
    monkeypatch.setattr(auth_api, "create_refresh_token", lambda user_id, version: "new-refresh")
    monkeypatch.setattr(auth_api, "create_access_token", lambda user_id, role, **kwargs: "new-access")
    request = SimpleNamespace(headers={}, cookies={settings.refresh_cookie_name: "old-refresh"})
    response = Response()

    result = auth_api.refresh_session(request, response, db)

    assert result["data"].access_token == "new-access"
    assert "new-refresh" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]


def test_logout_clears_refresh_cookie_when_access_token_is_expired(db, monkeypatch):
    request = SimpleNamespace(headers={}, cookies={settings.refresh_cookie_name: "refresh-token"})
    response = Response()
    credentials = SimpleNamespace(credentials="expired-access")
    revoked_refresh_tokens = []
    monkeypatch.setattr(
        auth_api,
        "revoke_access_token",
        lambda token: (_ for _ in ()).throw(AppException(401, "INVALID_TOKEN", "expired")),
    )
    monkeypatch.setattr(auth_api, "revoke_refresh_token", revoked_refresh_tokens.append)

    auth_api.logout(request, response, credentials, db)

    assert revoked_refresh_tokens == ["refresh-token"]
    assert f"{settings.refresh_cookie_name}=" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
