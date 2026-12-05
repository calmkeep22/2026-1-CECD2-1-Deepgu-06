import json
from unittest.mock import MagicMock

import pytest
from redis.exceptions import RedisError

from app.core import sse_ticket
from app.core.exceptions import AppException


def test_issue_sse_ticket_stores_hashed_one_time_key(monkeypatch):
    redis = MagicMock()
    redis.set.return_value = True
    monkeypatch.setattr(sse_ticket, "_redis", redis)
    monkeypatch.setattr(sse_ticket.secrets, "token_urlsafe", lambda _: "plain-ticket")

    ticket = sse_ticket.issue_sse_ticket(user_id=7, camera_id="camera-01")

    assert ticket == "plain-ticket"
    key, value = redis.set.call_args.args
    assert "plain-ticket" not in key
    assert json.loads(value) == {"user_id": 7, "camera_id": "camera-01"}
    assert redis.set.call_args.kwargs == {
        "ex": sse_ticket.settings.sse_token_expire_seconds,
        "nx": True,
    }


def test_consume_sse_ticket_is_single_use(monkeypatch):
    redis = MagicMock()
    redis.getdel.side_effect = [
        json.dumps({"user_id": 7, "camera_id": "camera-01"}),
        None,
    ]
    monkeypatch.setattr(sse_ticket, "_redis", redis)

    claims = sse_ticket.consume_sse_ticket("one-time-ticket")

    assert claims.user_id == 7
    assert claims.camera_id == "camera-01"
    with pytest.raises(AppException) as exc_info:
        sse_ticket.consume_sse_ticket("one-time-ticket")
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "INVALID_SSE_TICKET"


def test_sse_ticket_fails_closed_when_redis_is_unavailable(monkeypatch):
    redis = MagicMock()
    redis.set.side_effect = RedisError("unavailable")
    monkeypatch.setattr(sse_ticket, "_redis", redis)

    with pytest.raises(AppException) as exc_info:
        sse_ticket.issue_sse_ticket(user_id=7, camera_id="camera-01")

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "SSE_TICKET_UNAVAILABLE"
