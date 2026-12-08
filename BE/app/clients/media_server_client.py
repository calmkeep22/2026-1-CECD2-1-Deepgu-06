import httpx

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.request_signing import sign_request
from app.schemas.stream import (
    MediaStartRequest,
    MediaStartResponse,
    MediaStatusResponse,
    MediaStopRequest,
    MediaStopResponse,
)


class MediaServerClient:
    def __init__(self) -> None:
        self.base_url = settings.media_server_base_url.rstrip("/")
        self.timeout = settings.media_server_timeout_seconds

    async def start_stream(self, payload: MediaStartRequest) -> MediaStartResponse:
        url = f"{self.base_url}/streams/{payload.camera_id}/start"
        body = {
            "stream_key": payload.stream_key,
            "callback_url": payload.callback_url,
            "operation_id": payload.operation_id,
            "operation_version": payload.operation_version,
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                encoded, headers = sign_request(
                    secret=settings.callback_secret,
                    method="POST",
                    url=url,
                    payload=body,
                )
                response = await client.post(url, content=encoded, headers=headers)
                response.raise_for_status()
                parsed = MediaStartResponse.model_validate(response.json())
        except httpx.RequestError as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_START_FAILED",
                message=f"media server start request failed: {str(e)}",
            )
        except httpx.HTTPStatusError as e:
            detail = e.response.text
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_START_FAILED",
                message=f"media server returned {e.response.status_code}: {detail}",
            )
        except Exception as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_START_FAILED",
                message=f"invalid media server start response: {str(e)}",
            )

        if not parsed.success:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_START_FAILED",
                message="media server returned success=false on start",
            )

        return parsed

    async def stop_stream(self, payload: MediaStopRequest) -> MediaStopResponse:
        url = f"{self.base_url}/streams/{payload.camera_id}/stop"

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                body, headers = sign_request(
                    secret=settings.callback_secret,
                    method="POST",
                    url=url,
                    payload={
                        "operation_id": payload.operation_id,
                        "operation_version": payload.operation_version,
                    },
                )
                response = await client.post(url, content=body, headers=headers)
                response.raise_for_status()
                parsed = MediaStopResponse.model_validate(response.json())
        except httpx.RequestError as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STOP_FAILED",
                message=f"media server stop request failed: {str(e)}",
            )
        except httpx.HTTPStatusError as e:
            detail = e.response.text
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STOP_FAILED",
                message=f"media server returned {e.response.status_code}: {detail}",
            )
        except Exception as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STOP_FAILED",
                message=f"invalid media server stop response: {str(e)}",
            )

        if not parsed.success:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STOP_FAILED",
                message="media server returned success=false on stop",
            )

        return parsed

    async def get_stream_status(
        self,
        camera_id: str,
        stream_key: str | None = None,
    ) -> MediaStatusResponse:
        url = f"{self.base_url}/streams/{camera_id}"
        params = {"stream_key": stream_key} if stream_key else None

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                _, headers = sign_request(
                    secret=settings.callback_secret,
                    method="GET",
                    url=url,
                )
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                parsed = MediaStatusResponse.model_validate(response.json())
        except httpx.RequestError as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STATUS_FAILED",
                message=f"media server status request failed: {str(e)}",
            )
        except httpx.HTTPStatusError as e:
            detail = e.response.text
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STATUS_FAILED",
                message=f"media server returned {e.response.status_code}: {detail}",
            )
        except Exception as e:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STATUS_FAILED",
                message=f"invalid media server status response: {str(e)}",
            )

        if not parsed.success:
            raise AppException(
                status_code=502,
                code="MEDIA_SERVER_STATUS_FAILED",
                message="media server returned success=false on status",
            )

        return parsed

    async def heartbeat_demo_stream(self, camera_id: str) -> None:
        url = f"{self.base_url}/streams/{camera_id}/heartbeat"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                body, headers = sign_request(
                    secret=settings.callback_secret,
                    method="POST",
                    url=url,
                )
                response = await client.post(url, content=body, headers=headers)
                response.raise_for_status()
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            raise AppException(
                status_code=502,
                code="DEMO_STREAM_UNAVAILABLE",
                message="체험 영상을 준비하지 못했습니다.",
            ) from exc
