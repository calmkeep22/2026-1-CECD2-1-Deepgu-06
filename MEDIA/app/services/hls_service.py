import logging
import random
import time

from app.clients.backend_callback_client import BackendCallbackClient
from app.clients.mediamtx_client import MediaMtxClient, MediaMTXProbeError
from app.core.config import settings
from app.registry.operation_result_store import create_operation_result_store
from app.registry.stream_registry import (
    DeliveryClaim,
    StreamRegistration,
    StreamRegistryUnavailable,
    create_stream_registry,
)


logger = logging.getLogger(__name__)
_mediamtx_client = MediaMtxClient()
_callback_client = BackendCallbackClient()
_stream_registry = create_stream_registry()
_operation_result_store = create_operation_result_store()


def _check_active(stream_key: str) -> bool:
    return _mediamtx_client.is_path_active(stream_key)


def stream_registry_ready() -> bool:
    return _stream_registry.ping()


def send_callback(
    callback_url: str,
    camera_id: str,
    status: str,
    hls_url: str,
    operation_id: str = "",
    operation_version: int = 0,
) -> bool:
    return _callback_client.send_stream_status(
        callback_url=callback_url,
        camera_id=camera_id,
        status=status,
        hls_url=hls_url,
        operation_id=operation_id,
        operation_version=operation_version,
    )


def _retry_delay_seconds(retry_count: int) -> float:
    exponential = settings.callback_retry_base_seconds * (2 ** max(retry_count - 1, 0))
    bounded = min(exponential, settings.callback_retry_max_seconds)
    jitter = random.uniform(0, min(settings.callback_retry_base_seconds, bounded * 0.2))
    return bounded + jitter


def _deliver_status(
    claim: DeliveryClaim,
    *,
    now: float | None = None,
) -> bool:
    entry = claim.registration
    if entry.operation_id or entry.operation_version:
        delivered = send_callback(
            entry.callback_url,
            claim.camera_id,
            claim.status,
            entry.hls_url,
            entry.operation_id,
            entry.operation_version,
        )
    else:
        delivered = send_callback(
            entry.callback_url,
            claim.camera_id,
            claim.status,
            entry.hls_url,
        )
    current_time = time.time() if now is None else now
    retry_delay = (
        0.0
        if delivered
        else _retry_delay_seconds(entry.retry_count + 1)
    )
    _stream_registry.complete_delivery(
        claim,
        delivered=delivered,
        now=current_time,
        retry_delay=retry_delay,
    )
    return delivered


def start_hls_stream(
    camera_id: str,
    input_url: str,
    callback_url: str = "",
    operation_id: str = "",
    operation_version: int = 0,
) -> dict:
    stream_key = input_url.rsplit("/", 1)[-1]
    if not operation_id:
        return _start_hls_stream(
            camera_id,
            stream_key,
            callback_url,
            operation_id,
            operation_version,
        )

    return _operation_result_store.execute(
        operation_id,
        {
            "command_type": "START",
            "camera_id": camera_id,
            "stream_key": stream_key,
            "callback_url": callback_url,
            "operation_version": operation_version,
        },
        lambda: _start_hls_stream(
            camera_id,
            stream_key,
            callback_url,
            operation_id,
            operation_version,
        ),
    )


def _start_hls_stream(
    camera_id: str,
    stream_key: str,
    callback_url: str,
    operation_id: str,
    operation_version: int,
) -> dict:
    hls_url = f"/{settings.mediamtx_rtmp_app}/{stream_key}/index.m3u8"

    registration = StreamRegistration(
        stream_key=stream_key,
        callback_url=callback_url,
        operation_id=operation_id,
        operation_version=operation_version,
        hls_url=hls_url,
    )
    if not _stream_registry.register(camera_id, registration):
        return {
            "camera_id": camera_id,
            "message": "stale start ignored",
            "status": "STOPPED",
            "running": False,
            "hls_url": hls_url,
            "instance_id": settings.instance_id,
        }

    try:
        is_active = _check_active(stream_key)
    except MediaMTXProbeError:
        _stream_registry.discard(camera_id, registration)
        raise
    status = "RUNNING" if is_active else "STARTING"
    # The start API response carries this state to the backend directly.
    _stream_registry.mark_initial_status(camera_id, registration, status)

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
    claims = []
    for camera_id, entry in _stream_registry.items():
        if entry.stream_key != stream_key:
            continue
        claim = _stream_registry.claim_delivery(camera_id, new_status, now)
        if claim is not None:
            claims.append(claim)

    for claim in claims:
        print(
            f"[METRIC] stream_hook_event camera={claim.camera_id} "
            f"status={new_status} ts={now:.3f}"
        )
        _deliver_status(claim, now=now)

    return {
        "path": path,
        "event": event,
        "status": new_status,
        "matched_streams": len(claims),
    }


def stop_hls_stream(
    camera_id: str,
    cleanup_files: bool = False,  # noqa: ARG001
    operation_id: str = "",
    operation_version: int = 0,
) -> dict:
    if not operation_id:
        return _stop_hls_stream(camera_id, operation_id, operation_version)

    return _operation_result_store.execute(
        operation_id,
        {
            "command_type": "STOP",
            "camera_id": camera_id,
            "operation_version": operation_version,
        },
        lambda: _stop_hls_stream(camera_id, operation_id, operation_version),
    )


def _stop_hls_stream(
    camera_id: str,
    operation_id: str,
    operation_version: int,
) -> dict:
    accepted, entry = _stream_registry.remove(camera_id, operation_version)
    if not accepted:
        return {
            "camera_id": camera_id,
            "message": "stale stop ignored",
            "status": "RUNNING" if entry else "STOPPED",
            "running": bool(entry),
            "files_cleaned": False,
            "hls_url": (
                entry.hls_url
                if entry
                else f"/{settings.mediamtx_rtmp_app}/{camera_id}/index.m3u8"
            ),
            "instance_id": settings.instance_id,
        }

    hls_url = (
        entry.hls_url
        if entry
        else f"/{settings.mediamtx_rtmp_app}/{camera_id}/index.m3u8"
    )
    callback_url = entry.callback_url if entry else ""

    callback_operation_id = operation_id or (entry.operation_id if entry else "")
    callback_operation_version = operation_version or (
        entry.operation_version if entry else 0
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
    entry = _stream_registry.get(camera_id)

    stream_key = entry.stream_key if entry else (stream_key_hint or camera_id)
    hls_url = (
        entry.hls_url
        if entry
        else f"/{settings.mediamtx_rtmp_app}/{stream_key}/index.m3u8"
    )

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
    items = _stream_registry.items()

    streams = []
    for camera_id, entry in items:
        is_active = _check_active(entry.stream_key)
        streams.append({
            "camera_id": camera_id,
            "status": "RUNNING" if is_active else "STOPPED",
            "running": is_active,
            "hls_url": entry.hls_url,
        })

    return {"instance_id": settings.instance_id, "streams": streams}


def reconcile_registered_streams(*, now: float | None = None) -> None:
    current_time = time.time() if now is None else now
    items = _stream_registry.items()
    pending: list[DeliveryClaim] = []
    for camera_id, entry in items:
        try:
            is_active = _check_active(entry.stream_key)
        except MediaMTXProbeError:
            logger.exception(
                "MediaMTX state unavailable for camera=%s; preserving observed status",
                camera_id,
            )
            continue
        new_status = "RUNNING" if is_active else "STARTING"

        claim = _stream_registry.claim_delivery(camera_id, new_status, current_time)
        if claim is not None:
            pending.append(claim)

    for claim in pending:
        print(
            f"[METRIC] stream_status_change camera={claim.camera_id} "
            f"status={claim.status} ts={current_time:.3f}"
        )
        _deliver_status(claim, now=current_time)


def monitor_processes() -> None:
    while True:
        time.sleep(settings.stream_monitor_interval_seconds)
        try:
            reconcile_registered_streams()
        except StreamRegistryUnavailable:
            logger.exception("shared stream registry unavailable during reconciliation")
