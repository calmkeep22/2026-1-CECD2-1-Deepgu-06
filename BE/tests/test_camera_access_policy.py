from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.exceptions import AppException
from app.services.camera_access_policy import CameraAccessPolicy


def _user(*, role: str = "USER"):
    return SimpleNamespace(id=7, role=role)


def _camera(*, active: bool = True):
    return SimpleNamespace(id=100, camera_id="camera-01", active=active)


def test_admin_can_require_existing_camera_without_assignment_lookup():
    db = MagicMock()
    camera = _camera()
    db.query.return_value.filter.return_value.first.return_value = camera

    result = CameraAccessPolicy(db, _user(role="ADMIN")).require_camera("camera-01")

    assert result is camera
    db.query.assert_called_once()


def test_unassigned_user_receives_not_found_for_existing_camera():
    db = MagicMock()
    camera_query = MagicMock()
    camera_query.filter.return_value.first.return_value = _camera()
    assignment_query = MagicMock()
    assignment_query.filter.return_value.first.return_value = None
    db.query.side_effect = [camera_query, assignment_query]

    with pytest.raises(AppException) as exc_info:
        CameraAccessPolicy(db, _user()).require_camera("camera-01")

    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "CAMERA_NOT_FOUND"


def test_inactive_camera_is_rejected_when_active_camera_is_required():
    db = MagicMock()
    camera = _camera(active=False)
    db.query.return_value.filter.return_value.first.return_value = camera

    with pytest.raises(AppException) as exc_info:
        CameraAccessPolicy(db, _user(role="ADMIN")).require_camera(
            "camera-01",
            require_active=True,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "CAMERA_INACTIVE"
