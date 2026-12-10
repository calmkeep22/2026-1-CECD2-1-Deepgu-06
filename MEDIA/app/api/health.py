from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.services.hls_service import stream_registry_ready

router = APIRouter()


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "media-server",
    }


@router.get("/ready")
def readiness_check():
    if not stream_registry_ready():
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "service": "media-server",
                "redis": "fail",
            },
        )
    return {
        "status": "ready",
        "service": "media-server",
        "redis": "ok",
    }
