import secrets
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query

from app.core.common import ApiResponse
from app.core.config import settings
from app.services.hls_service import handle_mediamtx_event


router = APIRouter(prefix="/internal/mediamtx", tags=["internal"])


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
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ApiResponse(success=True, data=data)
