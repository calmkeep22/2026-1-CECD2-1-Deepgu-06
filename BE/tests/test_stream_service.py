from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import AppException
from app.schemas.stream import (
    MediaStartData,
    MediaStartResponse,
    MediaStatusData,
    MediaStatusResponse,
    MediaStopData,
    MediaStopResponse,
    StreamCallbackRequest,
)
from app.services import stream_service as stream_service_module
from app.services.stream_service import StreamService


def make_camera(status="STOPPED", active=True, desired_status=None):
    return SimpleNamespace(
        id=100,
        camera_id="camera-01",
        stream_key="stream-01",
        status=status,
        desired_status=desired_status or ("RUNNING" if status in {"STARTING", "RUNNING"} else "STOPPED"),
        operation_version=0,
        active=active,
        updated_at=None,
    )


def make_session(status="STARTING"):
    now = datetime(2026, 12, 1, 12, 0, 0)
    return SimpleNamespace(
        id=500,
        status=status,
        hls_url="/live/stream-01/index.m3u8",
        started_at=now,
        stopped_at=None,
        updated_at=now,
    )


def make_media_status(status="RUNNING"):
    return MediaStatusResponse(
        success=True,
        data=MediaStatusData(
            status=status,
            hls_url="/live/stream-01/index.m3u8",
            running=status == "RUNNING",
            playlist_exists=status == "RUNNING",
            playlist_ready=status == "RUNNING",
            playlist_path=None,
        ),
    )


@pytest.mark.asyncio
async def test_start_stream_saves_session_and_outbox_atomically(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera()
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: None)
    service.media_client.start_stream = AsyncMock()

    def assign_session_id(session):
        session.id = 501

    db.refresh.side_effect = assign_session_id

    result = await service.start_stream("camera-01")

    assert result.camera_id == "camera-01"
    assert result.status == "STARTING"
    assert result.session_id == 501
    assert camera.status == "STARTING"
    assert db.add.call_count == 2
    db.commit.assert_called_once()
    service.media_client.start_stream.assert_not_called()


@pytest.mark.asyncio
async def test_start_stream_commits_audit_with_state_and_outbox(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera()
    audit = MagicMock()
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: None)
    monkeypatch.setattr(stream_service_module, "add_audit_log", audit)

    def assign_session_id(session):
        session.id = 501

    db.refresh.side_effect = assign_session_id

    await service.start_stream("camera-01", actor_user_id=7)

    audit.assert_called_once_with(
        db,
        action="STREAM_START",
        result="QUEUED",
        actor_user_id=7,
        target_type="CAMERA",
        target_id="camera-01",
        detail={"operationVersion": 1},
    )
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_start_stream_is_idempotent_when_already_desired(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STARTING")
    session = make_session(status="STARTING")
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.start_stream = AsyncMock(
        return_value=MediaStartResponse(
            success=True,
            data=MediaStartData(status="RUNNING", hls_url="/live/stream-01/index.m3u8"),
        )
    )

    result = await service.start_stream("camera-01")

    service.media_client.start_stream.assert_not_awaited()
    assert result.status == "STARTING"
    assert result.session_id == session.id
    assert camera.status == "STARTING"
    assert session.status == "STARTING"
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.rollback.assert_called_once()


@pytest.mark.asyncio
async def test_idempotent_start_records_noop_audit(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="RUNNING")
    session = make_session(status="RUNNING")
    audit = MagicMock()
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    monkeypatch.setattr(stream_service_module, "add_audit_log", audit)

    await service.start_stream("camera-01", actor_user_id=7)

    audit.assert_called_once_with(
        db,
        action="STREAM_START",
        result="NOOP",
        actor_user_id=7,
        target_type="CAMERA",
        target_id="camera-01",
        detail={"operationVersion": 0},
    )
    db.rollback.assert_not_called()
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_recovery_does_not_revive_stopped_camera(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STOPPED")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    service.media_client.get_stream_status = AsyncMock()

    recovered = await service.recover_stream_registration("camera-01")

    assert recovered is False
    service.media_client.get_stream_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_registers_camera_still_marked_running(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="RUNNING")
    session = make_session(status="RUNNING")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.get_stream_status = AsyncMock(return_value=make_media_status("STOPPED"))
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    db.execute.return_value.first.return_value = None

    recovered = await service.recover_stream_registration("camera-01")

    assert recovered is True
    service.media_client.get_stream_status.assert_awaited_once()
    assert camera.operation_version == 1
    assert db.commit.call_count == 1


@pytest.mark.asyncio
async def test_start_stream_rolls_back_outbox_when_database_commit_fails(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera()
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: None)
    service.media_client.start_stream = AsyncMock()
    db.commit.side_effect = SQLAlchemyError("database unavailable")

    with pytest.raises(AppException) as exc_info:
        await service.start_stream("camera-01")

    assert exc_info.value.code == "DATABASE_ERROR"
    db.rollback.assert_called_once()
    service.media_client.start_stream.assert_not_called()


@pytest.mark.asyncio
async def test_stop_stream_is_idempotent_when_already_desired(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STOPPED")
    session = make_session(status="STOPPED")
    monkeypatch.setattr(service, "_get_camera_for_update", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.stop_stream = AsyncMock(
        return_value=MediaStopResponse(
            success=True,
            data=MediaStopData(status="STOPPED"),
        )
    )

    result = await service.stop_stream("camera-01")

    service.media_client.stop_stream.assert_not_awaited()
    assert result.status == "STOPPED"
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_status_read_repairs_missed_running_callback(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STARTING")
    session = make_session(status="STARTING")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.get_stream_status = AsyncMock(
        return_value=make_media_status("RUNNING")
    )

    result = await service.get_stream_status("camera-01")

    service.media_client.get_stream_status.assert_awaited_once_with(
        "camera-01",
        "stream-01",
    )
    assert result.camera_status == "RUNNING"
    assert result.current_session.status == "RUNNING"
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_status_read_preserves_last_state_when_media_is_unavailable(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="RUNNING")
    session = make_session(status="RUNNING")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.get_stream_status = AsyncMock(
        side_effect=AppException(502, "MEDIA_SERVER_STATUS_FAILED", "unavailable")
    )

    result = await service.get_stream_status("camera-01")

    assert result.camera_status == "RUNNING"
    assert result.current_session.status == "RUNNING"
    db.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("media_status", ["STARTING", "RUNNING"])
async def test_status_read_does_not_revive_stopped_camera(db, monkeypatch, media_status):
    service = StreamService(db)
    camera = make_camera(status="STOPPED")
    session = make_session(status="STOPPED")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.get_stream_status = AsyncMock(
        return_value=make_media_status(media_status)
    )

    result = await service.get_stream_status("camera-01")

    assert result.camera_status == "STOPPED"
    assert result.current_session.status == "STOPPED"
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_status_read_repairs_camera_revived_after_stop(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="RUNNING", desired_status="STOPPED")
    session = make_session(status="RUNNING")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)
    service.media_client.get_stream_status = AsyncMock(
        return_value=make_media_status("RUNNING")
    )

    result = await service.get_stream_status("camera-01")

    assert result.camera_status == "STOPPED"
    assert result.current_session.status == "STOPPED"
    assert result.current_session.stopped_at is not None
    db.add.assert_not_called()
    db.commit.assert_called_once()


def test_callback_updates_camera_and_latest_session(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STARTING")
    session = SimpleNamespace(
        status="STARTING",
        updated_at=None,
        stopped_at=None,
    )
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)

    service.handle_callback(
        StreamCallbackRequest(
            camera_id="camera-01",
            status="RUNNING",
            hls_url="/live/stream-01/index.m3u8",
        )
    )

    assert camera.status == "RUNNING"
    assert session.status == "RUNNING"
    assert session.stopped_at is None
    db.commit.assert_called_once()


def test_stale_callback_cannot_revive_stopped_camera(db, monkeypatch):
    service = StreamService(db)
    camera = make_camera(status="STOPPED", desired_status="STOPPED")
    camera.operation_version = 2
    session = make_session(status="STOPPED")
    monkeypatch.setattr(service, "_get_camera_or_404", lambda camera_id: camera)
    monkeypatch.setattr(service, "_get_latest_session", lambda camera_id: session)

    service.handle_callback(
        StreamCallbackRequest(
            camera_id="camera-01",
            status="RUNNING",
            operation_id="old-operation",
            operation_version=1,
        )
    )

    assert camera.status == "STOPPED"
    assert session.status == "STOPPED"
    db.commit.assert_not_called()
