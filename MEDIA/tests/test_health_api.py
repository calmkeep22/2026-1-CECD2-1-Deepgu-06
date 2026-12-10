def test_health_returns_media_server_status(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "media-server",
    }


def test_ready_checks_shared_stream_registry(client):
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "media-server",
        "redis": "ok",
    }


def test_ready_reports_unavailable_shared_registry(client, monkeypatch):
    monkeypatch.setattr("app.api.health.stream_registry_ready", lambda: False)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["redis"] == "fail"
