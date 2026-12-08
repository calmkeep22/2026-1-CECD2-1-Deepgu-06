import json
from unittest.mock import AsyncMock

import pytest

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
