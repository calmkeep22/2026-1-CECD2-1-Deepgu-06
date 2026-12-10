import httpx

from app.core.config import settings


class MediaMTXProbeError(RuntimeError):
    """Raised when MediaMTX state cannot be determined."""


class MediaMtxClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = settings.mediamtx_api_url.rstrip("/")
        self.rtmp_app = settings.mediamtx_rtmp_app
        self.transport = transport

    def is_path_active(self, stream_key: str) -> bool:
        path = f"{self.rtmp_app}/{stream_key}"
        try:
            with httpx.Client(
                timeout=2.0,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = client.get(f"{self.base_url}/v3/paths/get/{path}")
                response.raise_for_status()
            payload = response.json()
            if "online" in payload:
                return bool(payload["online"])
            if "available" in payload:
                return bool(payload["available"])
            return bool(payload.get("ready", False))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return False
            raise MediaMTXProbeError(
                f"MediaMTX path check returned HTTP {exc.response.status_code}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise MediaMTXProbeError("MediaMTX path check failed") from exc
