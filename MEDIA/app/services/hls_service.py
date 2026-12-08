import logging
import random
import time
from threading import Lock

import httpx

from app.core.config import settings
from app.core.internal_auth import signed_json_request


_registry: dict[str, dict] = {}
_operation_versions: dict[str, int] = {}
_lock = Lock()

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


def send_callback(
    callback_url: str,
    camera_id: str,
    status: str,
    hls_url: str,
    operation_id: str = "",
    operation_version: int = 0,
) -> bool:
    if not callback_url:
        return True
    try:
        payload = {
            "camera_id": camera_id,
            "status": status,
            "hls_url": hls_url,
            "operation_id": operation_id or None,
            "operation_version": operation_version,
        }
        body, headers = signed_json_request(settings.callback_secret, callback_url, payload)
        response = httpx.post(
            callback_url,
            content=body,
            headers=headers,
            timeout=5.0,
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


def _retry_delay_seconds(retry_count: int) -> float:
    exponential = settings.callback_retry_base_seconds * (2 ** max(retry_count - 1, 0))
    bounded = min(exponential, settings.callback_retry_max_seconds)
    jitter = random.uniform(0, min(settings.callback_retry_base_seconds, bounded * 0.2))
    return bounded + jitter


def _deliver_status(
    camera_id: str,
    entry: dict,
    status: str,
    *,
    now: float | None = None,
) -> bool:
    if entry.get("operation_id") or entry.get("operation_version"):
        delivered = send_callback(
            entry["callback_url"],
            camera_id,
            status,
            entry["hls_url"],
            entry.get("operation_id", ""),
            int(entry.get("operation_version", 0)),
        )
    else:
        delivered = send_callback(
            entry["callback_url"], camera_id, status, entry["hls_url"]
        )
    current_time = time.time() if now is None else now

    with _lock:
        if _registry.get(camera_id) is not entry:
            return delivered
        if delivered:
            entry["delivered_status"] = status
            entry["retry_count"] = 0
            entry["next_retry_at"] = 0.0
        else:
            retry_count = int(entry.get("retry_count", 0)) + 1
            entry["retry_count"] = retry_count
            entry["next_retry_at"] = current_time + _retry_delay_seconds(retry_count)
    return delivered


def start_hls_stream(
    camera_id: str,
    input_url: str,
    callback_url: str = "",
    operation_id: str = "",
    operation_version: int = 0,
) -> dict:
    stream_key = input_url.rsplit("/", 1)[-1]
    hls_url = f"/{settings.mediamtx_rtmp_app}/{stream_key}/index.m3u8"

    with _lock:
        known_version = _operation_versions.get(camera_id, 0)
        if operation_version and operation_version < known_version:
            return {
                "camera_id": camera_id,
                "message": "stale start ignored",
                "status": "STOPPED",
                "running": False,
                "hls_url": hls_url,
                "instance_id": settings.instance_id,
            }
        if operation_version:
            _operation_versions[camera_id] = operation_version
        _registry[camera_id] = {
            "stream_key": stream_key,
            "callback_url": callback_url,
            "operation_id": operation_id,
            "operation_version": operation_version,
            "hls_url": hls_url,
            "observed_status": None,
            "delivered_status": None,
            "retry_count": 0,
            "next_retry_at": 0.0,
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
            # The start API response carries this state to the backend directly.
            _registry[camera_id]["observed_status"] = status
            _registry[camera_id]["delivered_status"] = status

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
    try:
        is_active = _check_active(stream_key)
        new_status = "RUNNING" if is_active else "STARTING"
    except MediaMTXProbeError:
        logger.exception(
            "failed to verify MediaMTX state for hook path=%s event=%s",
            path,
            event,
        )
        new_status = "RUNNING" if event == "online" else "STARTING"

    now = time.time()
    callbacks: list[tuple[str, dict]] = []

    with _lock:
        for camera_id, entry in _registry.items():
            if entry["stream_key"] != stream_key:
                continue
            if entry.get("observed_status") != new_status:
                entry["observed_status"] = new_status
                entry["retry_count"] = 0
                entry["next_retry_at"] = 0.0
            if entry.get("delivered_status") == new_status:
                continue
            if now < float(entry.get("next_retry_at", 0.0)):
                continue
            callbacks.append((camera_id, entry))

    for camera_id, entry in callbacks:
        print(
            f"[METRIC] stream_hook_event camera={camera_id} "
            f"status={new_status} ts={now:.3f}"
        )
        _deliver_status(camera_id, entry, new_status, now=now)

    return {
        "path": path,
        "event": event,
        "status": new_status,
        "matched_streams": len(callbacks),
    }


def stop_hls_stream(
    camera_id: str,
    cleanup_files: bool = False,  # noqa: ARG001
    operation_id: str = "",
    operation_version: int = 0,
) -> dict:
    with _lock:
        known_version = _operation_versions.get(camera_id, 0)
        if operation_version and operation_version < known_version:
            entry = _registry.get(camera_id)
            return {
                "camera_id": camera_id,
                "message": "stale stop ignored",
                "status": "RUNNING" if entry else "STOPPED",
                "running": bool(entry),
                "files_cleaned": False,
                "hls_url": entry["hls_url"] if entry else f"/{settings.mediamtx_rtmp_app}/{camera_id}/index.m3u8",
                "instance_id": settings.instance_id,
            }
        if operation_version:
            _operation_versions[camera_id] = operation_version
        entry = _registry.pop(camera_id, None)

    hls_url = entry["hls_url"] if entry else f"/{settings.mediamtx_rtmp_app}/{camera_id}/index.m3u8"
    callback_url = entry["callback_url"] if entry else ""

    callback_operation_id = operation_id or (entry.get("operation_id", "") if entry else "")
    callback_operation_version = operation_version or (
        int(entry.get("operation_version", 0)) if entry else 0
    )
    callback_args = (callback_url, camera_id, "STOPPED", hls_url)
    delivered = (
        send_callback(*callback_args, callback_operation_id, callback_operation_version)
        if callback_operation_id or callback_operation_version
        else send_callback(*callback_args)
    )
    if not delivered:
        logger.warning("explicit stop callback failed camera=%s", camera_id)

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


def reconcile_registered_streams(*, now: float | None = None) -> None:
    current_time = time.time() if now is None else now
    with _lock:
        items = list(_registry.items())

    pending: list[tuple[str, dict, str]] = []
    for camera_id, entry in items:
        try:
            is_active = _check_active(entry["stream_key"])
        except MediaMTXProbeError:
            logger.exception(
                "MediaMTX state unavailable for camera=%s; preserving observed status",
                camera_id,
            )
            continue
        new_status = "RUNNING" if is_active else "STARTING"

        with _lock:
            if _registry.get(camera_id) is not entry:
                continue
            if entry.get("observed_status") != new_status:
                entry["observed_status"] = new_status
                entry["retry_count"] = 0
                entry["next_retry_at"] = 0.0

            if entry.get("delivered_status") == new_status:
                continue
            if current_time < float(entry.get("next_retry_at", 0.0)):
                continue
            pending.append((camera_id, entry, new_status))

    for camera_id, entry, status in pending:
        print(
            f"[METRIC] stream_status_change camera={camera_id} "
            f"status={status} ts={current_time:.3f}"
        )
        _deliver_status(camera_id, entry, status, now=current_time)


def monitor_processes() -> None:
    while True:
        time.sleep(settings.stream_monitor_interval_seconds)
        reconcile_registered_streams()
