from app.core.config import settings


def test_mediamtx_hook_requires_internal_secret(client):
    response = client.post(
        "/internal/mediamtx/events/online",
        params={"path": "live/test1"},
    )

    assert response.status_code == 403


def test_mediamtx_hook_accepts_valid_secret(client, monkeypatch):
    monkeypatch.setattr(
        "app.api.internal.handle_mediamtx_event",
        lambda path, event: {
            "path": path,
            "event": event,
            "status": "RUNNING",
            "matched_streams": 1,
        },
    )

    response = client.post(
        "/internal/mediamtx/events/online",
        params={"path": "live/test1"},
        headers={"X-Internal-Secret": settings.callback_secret},
    )

    assert response.status_code == 200
    assert response.json()["data"]["matched_streams"] == 1
