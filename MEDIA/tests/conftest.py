import os
import asyncio
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


os.environ.setdefault("CALLBACK_SECRET", "test-callback-secret")
os.environ.setdefault("MEDIAMTX_AUTH_SECRET", "test-mediamtx-auth-secret")
os.environ.setdefault("MEDIA_TOKEN_SECRET", "test-media-token-secret")
os.environ.setdefault("APP_ENV", "test")

from app.api.health import router as health_router
from app.api.internal import router as internal_router
from app.api.stream import router as stream_router
from app.services import hls_service


@pytest.fixture(autouse=True)
def clear_stream_registry():
    hls_service._stream_registry.reset()
    hls_service._operation_result_store.reset()
    yield
    hls_service._stream_registry.reset()
    hls_service._operation_result_store.reset()


@pytest.fixture
def client():
    test_app = FastAPI()
    test_app.include_router(health_router)
    test_app.include_router(internal_router)
    test_app.include_router(stream_router)

    with TestClient(test_app) as test_client:
        yield test_client
