from types import SimpleNamespace
from unittest.mock import MagicMock

from sse_starlette.sse import AppStatus

from app.api import event as event_api
from app.core import database
from app.core.exceptions import AppException
from app.core.sse_ticket import SseTicketClaims
from app.main import app


def test_create_stream_ticket_uses_authenticated_user_and_camera(client, monkeypatch):
    captured = {}

    def fake_issue(*, user_id: int, camera_id: str) -> str:
        captured.update(user_id=user_id, camera_id=camera_id)
        return "one-time-ticket"

    monkeypatch.setattr(event_api, "issue_sse_ticket", fake_issue)

    response = client.post(
        "/api/events/stream-ticket",
        json={"camera_id": "camera-01"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "ticket": "one-time-ticket",
        "expires_in": event_api.settings.sse_token_expire_seconds,
    }
    assert captured == {"user_id": 1, "camera_id": "camera-01"}


def test_event_stream_rejects_invalid_or_reused_ticket(client, monkeypatch):
    def reject(_: str):
        raise AppException(401, "INVALID_SSE_TICKET", "invalid")

    monkeypatch.setattr(event_api, "consume_sse_ticket", reject)

    response = client.get("/api/events/stream", params={"ticket": "reused"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SSE_TICKET"


def test_event_stream_rechecks_user_status_after_ticket_issue(client, db, monkeypatch):
    monkeypatch.setattr(
        event_api,
        "consume_sse_ticket",
        lambda _: SseTicketClaims(user_id=2, camera_id="camera-01"),
    )
    db.get.return_value = SimpleNamespace(id=2, status="PENDING", role="USER")

    response = client.get("/api/events/stream", params={"ticket": "valid-once"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_event_stream_closes_its_db_session_before_streaming(client, admin_user, monkeypatch):
    sessions = []
    closed_while_streaming = []

    def open_session():
        session = MagicMock()
        session.get.return_value = admin_user
        sessions.append(session)
        return session

    async def subscribe(camera_id, last_event_id):
        closed_while_streaming.extend(session.close.called for session in sessions)
        yield "1700000000000-0", {"camera_id": camera_id}

    # Run the real get_db, because closing the session is its job.
    app.dependency_overrides.pop(database.get_db)
    monkeypatch.setattr(database, "SessionLocal", open_session)
    monkeypatch.setattr(
        event_api,
        "consume_sse_ticket",
        lambda _: SseTicketClaims(user_id=1, camera_id="camera-01"),
    )
    monkeypatch.setattr(event_api, "subscribe", subscribe)
    # sse-starlette creates this once per process, but every test has its own loop.
    monkeypatch.setattr(AppStatus, "should_exit_event", None)

    response = client.get("/api/events/stream", params={"ticket": "valid-once"})

    assert response.status_code == 200
    assert "id: 1700000000000-0" in response.text
    assert 'data: {"camera_id": "camera-01"}' in response.text
    assert closed_while_streaming == [True]


def test_slow_event_stream_checks_do_not_stall_other_requests(client, monkeypatch, slow_call):
    monkeypatch.setattr(event_api, "consume_sse_ticket", slow_call.call)

    assert slow_call.lets_others_through(
        lambda: client.get("/api/events/stream", params={"ticket": "slow"})
    )
