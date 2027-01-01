from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.services import stream_recovery_service


@pytest.mark.asyncio
async def test_reconcile_registers_every_active_stream(monkeypatch):
    db = MagicMock()
    db.execute.return_value.scalars.return_value.all.return_value = [
        "camera-01",
        "camera-02",
    ]
    recover_stream = AsyncMock(return_value=True)
    service = MagicMock()
    service.recover_stream_registration = recover_stream

    monkeypatch.setattr(stream_recovery_service, "BackgroundSessionLocal", lambda: db)
    monkeypatch.setattr(stream_recovery_service, "StreamService", lambda _: service)
    monkeypatch.setattr(stream_recovery_service, "_reconciliation_leader", lambda: nullcontext(True))

    recovered, failed = await stream_recovery_service.reconcile_active_streams_once()

    assert (recovered, failed) == (2, 0)
    assert [call.args[0] for call in recover_stream.await_args_list] == [
        "camera-01",
        "camera-02",
    ]
    db.close.assert_called_once()


@pytest.mark.asyncio
async def test_reconcile_survives_database_failure(monkeypatch):
    db = MagicMock()
    db.execute.side_effect = SQLAlchemyError("database unavailable")
    monkeypatch.setattr(stream_recovery_service, "BackgroundSessionLocal", lambda: db)
    monkeypatch.setattr(stream_recovery_service, "_reconciliation_leader", lambda: nullcontext(True))

    recovered, failed = await stream_recovery_service.reconcile_active_streams_once()

    assert (recovered, failed) == (0, 1)
    db.rollback.assert_called_once()
    db.close.assert_called_once()


@pytest.mark.asyncio
async def test_reconcile_skips_cycle_on_non_leader_instance(monkeypatch):
    db_factory = MagicMock()
    monkeypatch.setattr(stream_recovery_service, "BackgroundSessionLocal", db_factory)
    monkeypatch.setattr(stream_recovery_service, "_reconciliation_leader", lambda: nullcontext(False))

    assert await stream_recovery_service.reconcile_active_streams_once() == (0, 0)
    db_factory.assert_not_called()
