import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
import time
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.models  # noqa: F401 — 모든 모델을 SQLAlchemy에 등록

from app.api.auth import router as auth_router
from app.api.audit import router as audit_router
from app.api.camera import router as camera_router
from app.api.event import router as event_router
from app.api.demo import router as demo_router
from app.api.internal import router as internal_router
from app.api.ops import router as ops_router
from app.api.stream import router as stream_router
from app.api.user import router as user_router
from app.core.config import settings
from app.core.database import check_db_connection
from app.core.exceptions import add_exception_handlers
from app.core.client_ip import get_client_ip
from app.core.request_context import client_ip_context, request_id_context
from app.core.redis_health import check_redis_connection
from app.services.event_outbox_service import run_event_outbox_loop
from app.services.stream_recovery_service import run_stream_reconciliation_loop
from app.services.stream_outbox_service import run_outbox_loop


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    recovery_task = None
    stream_outbox_task = None
    event_outbox_task = None
    if settings.stream_reconcile_enabled and settings.APP_ENV.lower() != "test":
        recovery_task = asyncio.create_task(run_stream_reconciliation_loop())
    if settings.APP_ENV.lower() != "test":
        stream_outbox_task = asyncio.create_task(run_outbox_loop())
        event_outbox_task = asyncio.create_task(run_event_outbox_loop())
    try:
        yield
    finally:
        if recovery_task is not None:
            recovery_task.cancel()
            with suppress(asyncio.CancelledError):
                await recovery_task
        if stream_outbox_task is not None:
            stream_outbox_task.cancel()
            with suppress(asyncio.CancelledError):
                await stream_outbox_task
        if event_outbox_task is not None:
            event_outbox_task.cancel()
            with suppress(asyncio.CancelledError):
                await event_outbox_task


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)


@app.middleware("http")
async def request_context_middleware(request, call_next):
    supplied = request.headers.get("X-Request-ID", "")
    try:
        request_id = str(uuid.UUID(supplied)) if supplied else str(uuid.uuid4())
    except ValueError:
        request_id = str(uuid.uuid4())
    client_ip = get_client_ip(request)
    rid_token = request_id_context.set(request_id)
    ip_token = client_ip_context.set(client_ip)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if settings.APP_ENV.lower() == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
                separators=(",", ":"),
            )
        )
        return response
    finally:
        request_id_context.reset(rid_token)
        client_ip_context.reset(ip_token)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
    return {
        "success": True,
        "message": "server is running",
        "data": {"app": "ok"},
    }


@app.get("/ready")
def readiness_check():
    db_ok = check_db_connection()
    redis_ok = check_redis_connection() if db_ok else False

    if not db_ok or not redis_ok:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "message": "required dependency unavailable",
                "data": {
                    "app": "ok",
                    "database": "ok" if db_ok else "fail",
                    "redis": "ok" if redis_ok else "fail",
                },
            },
        )

    return {
        "success": True,
        "message": "server is ready",
        "data": {"app": "ok", "database": "ok", "redis": "ok"},
    }


app.include_router(auth_router)
app.include_router(audit_router)
app.include_router(camera_router)
app.include_router(event_router)
app.include_router(demo_router)
app.include_router(stream_router)
app.include_router(user_router)
app.include_router(internal_router)
app.include_router(ops_router)
add_exception_handlers(app)
