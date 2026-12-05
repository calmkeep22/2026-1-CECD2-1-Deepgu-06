from app.api import event as event_api
from types import SimpleNamespace

from app.core.exceptions import AppException
from app.core.sse_ticket import SseTicketClaims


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
