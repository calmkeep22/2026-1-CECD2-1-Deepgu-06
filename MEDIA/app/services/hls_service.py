import logging
import time
from threading import Lock

import httpx

from app.core.config import settings


_registry: dict[str, dict] = {}  # camera_id -> {stream_key, callback_url, hls_url, last_status}
_lock = Lock()

MONITOR_INTERVAL = 30
logger = logging.getLogger(__name__)


class MediaMTXProbeError(RuntimeError):
    """Raised when MediaMTX state cannot be determined."""


def _mediamtx_path(stream_key: str) -> str:
    return f"{settings.mediamtx_rtmp_app}/{stream_key}"


def _check_active(stream_key: str) -> bool:
    path = _mediamtx_path(stream_key)
    try:
        resp = httpx.get(
            f"{settings.mediamtx_api_url}/v3/paths/get/{path}",
            timeout=2.0,
        )
        resp.raise_for_status()
        payload = resp.json()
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


def send_callback(callback_url: str, camera_id: str, status: str, hls_url: str) -> None:
    if not callback_url:
        return
    try:
        headers = {}
        if settings.callback_secret:
            headers["X-Callback-Secret"] = settings.callback_secret
        httpx.post(
            callback_url,
            json={"camera_id": camera_id, "status": status, "hls_url": hls_url},
            headers=headers,
            timeout=5.0,
        )
    except Exception:
        pass


def start_hls_stream(camera_id: str, input_url: str, callback_url: str = "") -> dict:
    stream_key = input_url.rsplit("/", 1)[-1]
    hls_url = f"/{settings.mediamtx_rtmp_app}/{stream_key}/index.m3u8"

    with _lock:
        _registry[camera_id] = {
            "stream_key": stream_key,
            "callback_url": callback_url,
            "hls_url": hls_url,
        }

    try:
        is_active = _check_active(stream_key)
    except MediaMTXProbeError:
        with _lock:
            _registry.pop(camera_id, None)
        raise
    status = "RUNNING" if is_active else "STARTING"
    with _lock:
        if camera_id in _registry:
            _registry[camera_id]["last_status"] = status

    return {
        "camera_id": camera_id,
        "message": "stream running" if is_active else "stream starting",
        "status": status,
        "running": is_active,
        "hls_url": hls_url,
        "instance_id": settings.instance_id,
    }


def handle_mediamtx_event(path: str, event: str) -> dict:
    prefix = f"{settings.mediamtx_rtmp_app}/"
    if not path.startswith(prefix) or len(path) <= len(prefix):
        raise ValueError("unexpected MediaMTX path")
    if event not in {"online", "offline"}:
        raise ValueError("unexpected MediaMTX event")

    stream_key = path[len(prefix):]
    new_status = "RUNNING" if event == "online" else "STARTING"
    callbacks: list[tuple[str, str, str]] = []

    with _lock:
        for camera_id, entry in _registry.items():
            if entry["stream_key"] != stream_key:
                continue
            if entry.get("last_status") == new_status:
                continue
            entry["last_status"] = new_status
            callbacks.append((camera_id, entry["callback_url"], entry["hls_url"]))

    for camera_id, callback_url, hls_url in callbacks:
        print(
            f"[METRIC] stream_hook_event camera={camera_id} "
            f"status={new_status} ts={time.time():.3f}"
        )
        send_callback(callback_url, camera_id, new_status, hls_url)

    return {
        "path": path,
        "event": event,
        "status": new_status,
        "matched_streams": len(callbacks),
    }


def stop_hls_stream(camera_id: str, cleanup_files: bool = False) -> dict:  # noqa: ARG001
    with _lock:
        entry = _registry.pop(camera_id, None)

    hls_url = entry["hls_url"] if entry else f"/{settings.mediamtx_rtmp_app}/{camera_id}/index.m3u8"
    callback_url = entry["callback_url"] if entry else ""

    send_callback(callback_url, camera_id, "STOPPED", hls_url)

    return {
        "camera_id": camera_id,
        "message": "stream stopped",
        "status": "STOPPED",
        "running": False,
        "files_cleaned": False,
        "hls_url": hls_url,
        "instance_id": settings.instance_id,
    }


def get_stream_status(camera_id: str, stream_key_hint: str | None = None) -> dict:
    with _lock:
        entry = _registry.get(camera_id)

    stream_key = entry["stream_key"] if entry else (stream_key_hint or camera_id)
    hls_url = entry["hls_url"] if entry else f"/{settings.mediamtx_rtmp_app}/{stream_key}/index.m3u8"

    is_active = _check_active(stream_key)

    if is_active:
        status = "RUNNING"
    elif entry:
        status = "STARTING"
    else:
        status = "STOPPED"

    return {
        "camera_id": camera_id,
        "status": status,
        "running": is_active,
        "pid": None,
        "playlist_exists": is_active,
        "playlist_ready": is_active,
        "playlist_path": None,
        "hls_url": hls_url,
        "instance_id": settings.instance_id,
    }


def list_streams() -> dict:
    with _lock:
        items = list(_registry.items())

    streams = []
    for camera_id, entry in items:
        is_active = _check_active(entry["stream_key"])
        streams.append({
            "camera_id": camera_id,
            "status": "RUNNING" if is_active else "STOPPED",
            "running": is_active,
            "hls_url": entry["hls_url"],
        })

    return {"instance_id": settings.instance_id, "streams": streams}


def monitor_processes() -> None:
    while True:
        time.sleep(MONITOR_INTERVAL)
        with _lock:
            items = list(_registry.items())

        for camera_id, entry in items:
            try:
                is_active = _check_active(entry["stream_key"])
            except MediaMTXProbeError:
                logger.exception(
                    "MediaMTX state unavailable for camera=%s; preserving last status",
                    camera_id,
                )
                continue
            new_status = "RUNNING" if is_active else "STARTING"
            last_status = entry.get("last_status")

            if new_status == last_status:
                continue

            with _lock:
                if camera_id in _registry:
                    _registry[camera_id]["last_status"] = new_status

            print(f"[METRIC] stream_status_change camera={camera_id} status={new_status} ts={time.time():.3f}")
            send_callback(entry["callback_url"], camera_id, new_status, entry["hls_url"])
