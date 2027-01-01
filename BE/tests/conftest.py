import os
import asyncio
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient


if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


os.environ.setdefault("DB_HOST", "127.0.0.1")
os.environ.setdefault("DB_PORT", "3307")
os.environ.setdefault("DB_NAME", "deepgu_test")
os.environ.setdefault("DB_USER", "deepgu_test")
os.environ.setdefault("DB_PASSWORD", "deepgu_test_password")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret")
os.environ.setdefault("CALLBACK_SECRET", "test-callback-secret")
os.environ.setdefault("MEDIA_TOKEN_SECRET", "test-media-token-secret")

from app.core.auth import get_current_user, require_admin  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.core.exceptions import AppException  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def db():
    return MagicMock(name="db_session")


@pytest.fixture
def admin_user():
    return SimpleNamespace(
        id=1,
        email="admin@example.com",
        name="Admin",
        role="ADMIN",
        status="ACTIVE",
    )


@pytest.fixture
def normal_user():
    return SimpleNamespace(
        id=2,
        email="user@example.com",
        name="User",
        role="USER",
        status="ACTIVE",
    )


@pytest.fixture
def client(db, admin_user):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[require_admin] = lambda: admin_user

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture
def slow_call(client):
    """Stand in for a slow call and tell whether other requests are served meanwhile."""
    started = Event()
    other_request_done = Event()
    served_meanwhile = []

    def call(*_args, **_kwargs):
        started.set()
        served_meanwhile.append(other_request_done.wait(timeout=2))
        raise AppException(503, "SLOW_CALL_ENDED", "slow call ended")

    def lets_others_through(send_request) -> bool:
        with ThreadPoolExecutor(max_workers=1) as other_client:
            slow_request = other_client.submit(send_request)
            assert started.wait(timeout=5)
            assert client.get("/health").status_code == 200
            other_request_done.set()
            assert slow_request.result(timeout=5).status_code == 503
        return served_meanwhile == [True]

    return SimpleNamespace(call=call, lets_others_through=lets_others_through)
