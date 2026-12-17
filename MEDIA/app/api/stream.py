from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.internal_auth import verify_internal_request
from app.core.common import ApiResponse
from app.registry.operation_result_store import (
    IdempotencyConflict,
    OperationResultStoreUnavailable,
)
from app.registry.stream_registry import StreamRegistryUnavailable
from app.services.hls_service import (
    get_stream_status,
    list_streams,
    start_hls_stream,
    stop_hls_stream,
)
from app.services.demo_publisher_service import (
    heartbeat_demo_publisher,
    is_demo_camera,
    ensure_demo_publisher,
    stop_demo_publisher,
)

router = APIRouter(
    prefix="/streams",
    tags=["streams"],
    dependencies=[Depends(verify_internal_request)],
)


class StartStreamRequest(BaseModel):
    stream_key: str = Field(..., description="RTMP stream key")
    callback_url: str = Field(default="", description="BE callback URL for status changes")
    operation_id: str = ""
    operation_version: int = 0


class StopStreamRequest(BaseModel):
    operation_id: str = ""
    operation_version: int = 0


@router.post("/{camera_id}/start", response_model=ApiResponse[dict])
def start_stream(camera_id: str, request: StartStreamRequest):
    try:
        demo_managed = is_demo_camera(camera_id)
        if demo_managed and request.stream_key != settings.demo_stream_key:
            raise ValueError("demo camera stream key does not match DEMO_STREAM_KEY")

        input_url = (
            f"rtmp://{settings.rtmp_host}:"
            f"{settings.rtmp_port}/"
            f"{settings.rtmp_app}/"
            f"{request.stream_key}"
        )

        start_kwargs = {
            "camera_id": camera_id,
            "input_url": input_url,
            "callback_url": request.callback_url,
        }
        if request.operation_id or request.operation_version:
            start_kwargs.update(
                operation_id=request.operation_id,
                operation_version=request.operation_version,
            )
        data = start_hls_stream(**start_kwargs)

        if demo_managed:
            try:
                ensure_demo_publisher(camera_id)
            except RuntimeError:
                stop_hls_stream(camera_id)
                raise

        return ApiResponse(success=True, data=data)

    except IdempotencyConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (StreamRegistryUnavailable, OperationResultStoreUnavailable) as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{camera_id}/stop", response_model=ApiResponse[dict])
def stop_stream(camera_id: str, request: StopStreamRequest | None = None):
    try:
        stop_demo_publisher(camera_id)
        request = request or StopStreamRequest()
        if request.operation_id or request.operation_version:
            data = stop_hls_stream(
                camera_id,
                operation_id=request.operation_id,
                operation_version=request.operation_version,
            )
        else:
            data = stop_hls_stream(camera_id)
        return ApiResponse(success=True, data=data)

    except IdempotencyConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except (StreamRegistryUnavailable, OperationResultStoreUnavailable) as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{camera_id}", response_model=ApiResponse[dict])
def stream_status(camera_id: str, stream_key: str | None = Query(default=None)):
    try:
        data = get_stream_status(camera_id, stream_key_hint=stream_key)
        return ApiResponse(success=True, data=data)

    except StreamRegistryUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("", response_model=ApiResponse[dict])
def stream_list():
    try:
        data = list_streams()
        return ApiResponse(success=True, data=data)

    except StreamRegistryUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{camera_id}/heartbeat", response_model=ApiResponse[dict])
def demo_heartbeat(camera_id: str):
    if not is_demo_camera(camera_id):
        raise HTTPException(status_code=404, detail="demo camera not found")
    try:
        data = heartbeat_demo_publisher(camera_id)
        return ApiResponse(success=True, data=data)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
