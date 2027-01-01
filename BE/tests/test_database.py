from contextlib import suppress

import pytest

from app.core import database
from app.services import (
    event_outbox_service,
    stream_outbox_service,
    stream_recovery_service,
)


@pytest.mark.parametrize(
    "run_cycle",
    [
        event_outbox_service.dispatch_event_outbox_once,
        stream_outbox_service.dispatch_outbox_once,
        # Electing the leader and the work of the leader connect separately.
        stream_recovery_service.reconcile_active_streams_once,
        stream_recovery_service._reconcile_as_leader,
    ],
)
@pytest.mark.asyncio
async def test_background_loops_never_wait_for_request_connections(run_cycle, monkeypatch):
    pools_used = []

    def connect_to(pool):
        def connect(*_args, **_kwargs):
            pools_used.append(pool)
            raise ConnectionError(pool)

        return connect

    monkeypatch.setattr(database.engine, "connect", connect_to("requests"))
    monkeypatch.setattr(database.background_engine, "connect", connect_to("background"))

    with suppress(ConnectionError):
        await run_cycle()

    assert pools_used == ["background"]
