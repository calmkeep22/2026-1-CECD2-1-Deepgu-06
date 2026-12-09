import pytest

from app.core.enums import CameraStatus, StreamSessionStatus
from app.services.stream_state_policy import (
    InvalidMediaStatus,
    MediaStatus,
    camera_status_for,
    conflicts_with_desired_state,
    is_current_operation,
    normalize_media_status,
    session_status_for,
)


def test_normalize_media_status_accepts_case_insensitive_value():
    assert normalize_media_status("running") is MediaStatus.RUNNING


def test_normalize_media_status_rejects_unknown_value():
    with pytest.raises(InvalidMediaStatus):
        normalize_media_status("PAUSED")


@pytest.mark.parametrize(
    ("media_status", "camera_status", "session_status"),
    [
        (MediaStatus.STARTING, CameraStatus.STARTING, StreamSessionStatus.STARTING),
        (MediaStatus.RUNNING, CameraStatus.RUNNING, StreamSessionStatus.RUNNING),
        (MediaStatus.STOPPED, CameraStatus.STOPPED, StreamSessionStatus.STOPPED),
        (MediaStatus.FAILED, CameraStatus.STOPPED, StreamSessionStatus.FAILED),
    ],
)
def test_media_status_maps_to_database_statuses(
    media_status,
    camera_status,
    session_status,
):
    assert camera_status_for(media_status) is camera_status
    assert session_status_for(media_status) is session_status


def test_unversioned_callback_is_only_current_before_versioned_commands():
    assert is_current_operation(current_version=0, callback_version=None)
    assert not is_current_operation(current_version=1, callback_version=None)


def test_versioned_callback_must_match_current_operation():
    assert is_current_operation(current_version=3, callback_version=3)
    assert not is_current_operation(current_version=3, callback_version=2)


def test_active_callback_conflicts_with_desired_stopped_state():
    assert conflicts_with_desired_state(
        desired_status=CameraStatus.STOPPED.value,
        media_status=MediaStatus.RUNNING,
    )
    assert not conflicts_with_desired_state(
        desired_status=CameraStatus.RUNNING.value,
        media_status=MediaStatus.RUNNING,
    )
