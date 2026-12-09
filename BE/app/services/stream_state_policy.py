from enum import StrEnum

from app.core.enums import CameraStatus, StreamSessionStatus


class InvalidMediaStatus(ValueError):
    pass


class MediaStatus(StrEnum):
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


_CAMERA_STATUS_BY_MEDIA = {
    MediaStatus.STARTING: CameraStatus.STARTING,
    MediaStatus.RUNNING: CameraStatus.RUNNING,
    MediaStatus.STOPPED: CameraStatus.STOPPED,
    MediaStatus.FAILED: CameraStatus.STOPPED,
}

_SESSION_STATUS_BY_MEDIA = {
    MediaStatus.STARTING: StreamSessionStatus.STARTING,
    MediaStatus.RUNNING: StreamSessionStatus.RUNNING,
    MediaStatus.STOPPED: StreamSessionStatus.STOPPED,
    MediaStatus.FAILED: StreamSessionStatus.FAILED,
}


def normalize_media_status(value: str | None) -> MediaStatus:
    normalized = str(value or "").upper()
    try:
        return MediaStatus(normalized)
    except ValueError as exc:
        raise InvalidMediaStatus(f"unexpected media status: {value}") from exc


def camera_status_for(media_status: MediaStatus) -> CameraStatus:
    return _CAMERA_STATUS_BY_MEDIA[media_status]


def session_status_for(media_status: MediaStatus) -> StreamSessionStatus:
    return _SESSION_STATUS_BY_MEDIA[media_status]


def is_active_media_status(media_status: MediaStatus) -> bool:
    return media_status in {MediaStatus.STARTING, MediaStatus.RUNNING}


def is_terminal_media_status(media_status: MediaStatus) -> bool:
    return media_status in {MediaStatus.STOPPED, MediaStatus.FAILED}


def is_active_session_status(session_status: str) -> bool:
    return session_status in {
        StreamSessionStatus.STARTING.value,
        StreamSessionStatus.RUNNING.value,
    }


def is_current_operation(
    *,
    current_version: int,
    callback_version: int | None,
) -> bool:
    if callback_version is None:
        return current_version == 0
    return callback_version == current_version


def conflicts_with_desired_state(
    *,
    desired_status: str,
    media_status: MediaStatus,
) -> bool:
    return (
        desired_status == CameraStatus.STOPPED.value
        and is_active_media_status(media_status)
    )
