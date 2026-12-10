from typing import TypeVar

import httpx
from pydantic import BaseModel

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


ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


class MediaServerClient:
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if transport is not None and client is not None:
            raise ValueError("transport and client cannot be provided together")
        self.base_url = settings.media_server_base_url.rstrip("/")
        self.timeout = settings.media_server_timeout_seconds
        self.transport = transport
        self.client = client

    async def _send(
        self,
        client: httpx.AsyncClient,
        *,
        method: str,
        url: str,
        body: bytes,
        headers: dict[str, str],
        params: dict | None,
    ) -> httpx.Response:
        if method == "GET":
            return await client.get(url, headers=headers, params=params)
        return await client.post(
            url,
            content=body,
            headers=headers,
            params=params,
        )

    async def _request(
        self,
        *,
        method: str,
        path: str,
        error_code: str,
        action: str,
        payload: dict | None = None,
        params: dict | None = None,
        response_model: type[ResponseModel] | None = None,
    ) -> ResponseModel | None:
        """Send one signed request and apply the shared media error policy."""
        url = f"{self.base_url}{path}"
        body, headers = sign_request(
            secret=settings.callback_secret,
            method=method,
            url=url,
            payload=payload,
        )

        try:
            if self.client is not None:
                response = await self._send(
                    self.client,
                    method=method,
                    url=url,
                    body=body,
                    headers=headers,
                    params=params,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self.timeout,
                    trust_env=False,
                    transport=self.transport,
                ) as client:
                    response = await self._send(
                        client,
                        method=method,
                        url=url,
                        body=body,
                        headers=headers,
                        params=params,
                    )
            response.raise_for_status()
            if response_model is None:
                return None
            parsed = response_model.model_validate(response.json())
        except httpx.RequestError as exc:
            raise AppException(
                status_code=502,
                code=error_code,
                message=f"media server {action} request failed: {exc}",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise AppException(
                status_code=502,
                code=error_code,
                message=(
                    f"media server returned {exc.response.status_code}: "
                    f"{exc.response.text}"
                ),
            ) from exc
        except Exception as exc:
            raise AppException(
                status_code=502,
                code=error_code,
                message=f"invalid media server {action} response: {exc}",
            ) from exc

        if not getattr(parsed, "success", False):
            raise AppException(
                status_code=502,
                code=error_code,
                message=f"media server returned success=false on {action}",
            )
        return parsed

    async def start_stream(self, payload: MediaStartRequest) -> MediaStartResponse:
        response = await self._request(
            method="POST",
            path=f"/streams/{payload.camera_id}/start",
            error_code="MEDIA_SERVER_START_FAILED",
            action="start",
            payload={
                "stream_key": payload.stream_key,
                "callback_url": payload.callback_url,
                "operation_id": payload.operation_id,
                "operation_version": payload.operation_version,
            },
            response_model=MediaStartResponse,
        )
        assert isinstance(response, MediaStartResponse)
        return response

    async def stop_stream(self, payload: MediaStopRequest) -> MediaStopResponse:
        response = await self._request(
            method="POST",
            path=f"/streams/{payload.camera_id}/stop",
            error_code="MEDIA_SERVER_STOP_FAILED",
            action="stop",
            payload={
                "operation_id": payload.operation_id,
                "operation_version": payload.operation_version,
            },
            response_model=MediaStopResponse,
        )
        assert isinstance(response, MediaStopResponse)
        return response

    async def get_stream_status(
        self,
        camera_id: str,
        stream_key: str | None = None,
    ) -> MediaStatusResponse:
        params = {"stream_key": stream_key} if stream_key else None
        response = await self._request(
            method="GET",
            path=f"/streams/{camera_id}",
            error_code="MEDIA_SERVER_STATUS_FAILED",
            action="status",
            params=params,
            response_model=MediaStatusResponse,
        )
        assert isinstance(response, MediaStatusResponse)
        return response

    async def heartbeat_demo_stream(self, camera_id: str) -> None:
        try:
            await self._request(
                method="POST",
                path=f"/streams/{camera_id}/heartbeat",
                error_code="DEMO_STREAM_UNAVAILABLE",
                action="heartbeat",
            )
        except AppException as exc:
            raise AppException(
                status_code=502,
                code="DEMO_STREAM_UNAVAILABLE",
                message="체험 영상을 준비하지 못했습니다.",
            ) from exc
