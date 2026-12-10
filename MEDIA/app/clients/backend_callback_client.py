import logging

import httpx

from app.core.config import settings
from app.core.internal_auth import signed_json_request


logger = logging.getLogger(__name__)


class BackendCallbackClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.transport = transport

    def send_stream_status(
        self,
        *,
        callback_url: str,
        camera_id: str,
        status: str,
        hls_url: str,
        operation_id: str = "",
        operation_version: int = 0,
    ) -> bool:
        if not callback_url:
            return True

        payload = {
            "camera_id": camera_id,
            "status": status,
            "hls_url": hls_url,
            "operation_id": operation_id or None,
            "operation_version": operation_version,
        }
        body, headers = signed_json_request(
            settings.callback_secret,
            callback_url,
            payload,
        )
        try:
            with httpx.Client(
                timeout=5.0,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = client.post(
                    callback_url,
                    content=body,
                    headers=headers,
                )
                response.raise_for_status()
            return True
        except Exception:
            logger.exception(
                "backend stream callback failed camera=%s status=%s",
                camera_id,
                status,
            )
            return False
