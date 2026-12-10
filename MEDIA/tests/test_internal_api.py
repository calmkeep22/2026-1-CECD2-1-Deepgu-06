from app.core.config import settings
from app.registry.stream_registry import StreamRegistryUnavailable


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


def test_mediamtx_hook_reports_registry_failure(client, monkeypatch):
    def raise_unavailable(*_args):
        raise StreamRegistryUnavailable("shared stream registry is unavailable")

    monkeypatch.setattr(
        "app.api.internal.handle_mediamtx_event",
        raise_unavailable,
    )

    response = client.post(
        "/internal/mediamtx/events/online",
        params={"path": "live/test1"},
        headers={"X-Internal-Secret": settings.callback_secret},
    )

    assert response.status_code == 503
