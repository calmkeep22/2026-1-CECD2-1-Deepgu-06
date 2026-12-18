import json
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import RedisError

from app.core import broadcaster
from app.core.exceptions import AppException


@pytest.mark.asyncio
async def test_broadcast_persists_event_in_redis_stream(monkeypatch):
    redis = AsyncMock()
    redis.xadd.return_value = "1700000000000-0"
    monkeypatch.setattr(broadcaster, "_redis", redis)

    event_id = await broadcaster.broadcast("camera-01", {"id": 1})

    assert event_id == "1700000000000-0"
    fields = redis.xadd.call_args.args[1]
    assert json.loads(fields["data"]) == {"id": 1}


@pytest.mark.asyncio
async def test_broadcast_once_uses_atomic_idempotent_publish(monkeypatch):
    redis = AsyncMock()
    redis.eval.return_value = "1700000000000-0"
    monkeypatch.setattr(broadcaster, "_redis", redis)

    event_id = await broadcaster.broadcast_once(
        "camera-01",
        {"event_id": 101},
        idempotency_key="event-notification:101",
    )

    assert event_id == "1700000000000-0"
    args = redis.eval.call_args.args
    assert args[1] == 2
    assert args[3] == "deepgu:events:camera-01"
    assert json.loads(args[5]) == {"event_id": 101}


@pytest.mark.asyncio
async def test_broadcast_once_maps_redis_failure(monkeypatch):
    redis = AsyncMock()
    redis.eval.side_effect = RedisError("unavailable")
    monkeypatch.setattr(broadcaster, "_redis", redis)

    with pytest.raises(AppException) as exc_info:
        await broadcaster.broadcast_once(
            "camera-01",
            {"event_id": 101},
            idempotency_key="event-notification:101",
        )

    assert exc_info.value.code == "SSE_EVENT_UNAVAILABLE"


@pytest.mark.asyncio
async def test_subscribe_resumes_after_last_event_id(monkeypatch):
    redis = AsyncMock()
    redis.xread.return_value = [
        ("deepgu:events:camera-01", [("1700000000001-0", {"data": '{"id":2}'})])
    ]
    monkeypatch.setattr(broadcaster, "_redis", redis)

    stream = broadcaster.subscribe("camera-01", "1700000000000-0")
    event_id, payload = await anext(stream)
    await stream.aclose()

    assert event_id == "1700000000001-0"
    assert payload == {"id": 2}
    assert redis.xread.call_args.args[0] == {
        "deepgu:events:camera-01": "1700000000000-0"
    }


def test_invalid_last_event_id_is_rejected():
    with pytest.raises(AppException):
        broadcaster.validate_last_event_id("not-a-stream-id")
