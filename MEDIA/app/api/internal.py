import secrets
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status

from app.core.common import ApiResponse
from app.core.config import settings
from app.registry.stream_registry import StreamRegistryUnavailable
from app.services.hls_service import handle_mediamtx_event
from app.services.mediamtx_auth_service import authorize_mediamtx_request


router = APIRouter(prefix="/internal/mediamtx", tags=["internal"])


@router.post("/auth", status_code=status.HTTP_204_NO_CONTENT)
async def authenticate_mediamtx(
    request: Request,
    secret: str = Query(default=""),
):
    if not secrets.compare_digest(secret, settings.mediamtx_auth_secret):
        raise HTTPException(status_code=403, detail="invalid MediaMTX auth secret")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid authentication payload") from exc
    if not authorize_mediamtx_request(payload):
        raise HTTPException(status_code=401, detail="media authentication failed")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/events/{event}", response_model=ApiResponse[dict])
def receive_mediamtx_event(
    event: Literal["online", "offline"],
    path: str = Query(..., min_length=1),
    x_internal_secret: str = Header(default="", alias="X-Internal-Secret"),
):
    if not secrets.compare_digest(x_internal_secret, settings.callback_secret):
        raise HTTPException(status_code=403, detail="invalid internal secret")

    try:
        data = handle_mediamtx_event(path, event)
    except StreamRegistryUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ApiResponse(success=True, data=data)
