"""Stream control checked end to end against the containers in compose.test.yml.

Start and stop travel through the same path as in production: the backend saves a
command in its outbox, delivers it to the media API with a signed request, and
learns the result from the MediaMTX hook and the media API callback.
"""

import hashlib
import hmac
import os
import secrets
import subprocess
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter, sleep, time

import httpx
import pytest


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="set RUN_INTEGRATION_TESTS=1 after starting compose.test.yml",
    ),
]

BACKEND_URL = os.getenv("TEST_BACKEND_URL", "http://127.0.0.1:18000")
MEDIA_URL = os.getenv("TEST_MEDIA_URL", "http://127.0.0.1:19000")
HLS_URL = os.getenv("TEST_HLS_URL", "http://127.0.0.1:18888")
STREAM_KEY = os.getenv("TEST_STREAM_KEY", "integration-stream")
CALLBACK_SECRET = os.getenv("TEST_CALLBACK_SECRET", "local-test-callback-secret")
ADMIN_PASSWORD = "integration-password"

START_API_MAX_SECONDS = float(os.getenv("TEST_START_API_MAX_SECONDS", "5"))
DELIVERY_MAX_SECONDS = float(os.getenv("TEST_DELIVERY_MAX_SECONDS", "10"))
RUNNING_MAX_SECONDS = float(os.getenv("TEST_RUNNING_MAX_SECONDS", "20"))
HLS_MAX_SECONDS = float(os.getenv("TEST_HLS_MAX_SECONDS", "20"))
STOP_API_MAX_SECONDS = float(os.getenv("TEST_STOP_API_MAX_SECONDS", "5"))

# Without a video file, FFmpeg publishes a generated test pattern.
PUBLISHER_SERVICE = (
    "stream-publisher" if os.getenv("TEST_VIDEO_PATH") else "synthetic-publisher"
)
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = Path(
    os.getenv("TEST_COMPOSE_FILE", str(REPOSITORY_ROOT / "compose.test.yml"))
).resolve()


def _compose(*args: str, stream_key: str = STREAM_KEY, stdin: str | None = None) -> None:
    subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "--profile", "streaming", *args],
        cwd=REPOSITORY_ROOT,
        env={**os.environ, "TEST_STREAM_KEY": stream_key},
        input=stdin,
        text=True,
        check=True,
    )


def _signed_get_headers(path: str) -> dict[str, str]:
    """Sign a GET the way the backend signs its requests to the media API."""
    timestamp = str(int(time()))
    nonce = secrets.token_urlsafe(24)
    body_hash = hashlib.sha256(b"").hexdigest()
    message = f"{timestamp}\n{nonce}\nGET\n{path}\n{body_hash}".encode()
    return {
        "X-Internal-Timestamp": timestamp,
        "X-Internal-Nonce": nonce,
        "X-Internal-Signature": hmac.new(
            CALLBACK_SECRET.encode(), message, hashlib.sha256
        ).hexdigest(),
    }


def _wait_for_status(
    read_status: Callable[[], str], expected: str, timeout: float
) -> float:
    """Poll until the status matches and return the seconds it took."""
    started = perf_counter()
    status = None
    while perf_counter() - started < timeout:
        status = read_status()
        if status == expected:
            return perf_counter() - started
        sleep(0.2)

    pytest.fail(
        f"{read_status.__name__} did not reach {expected!r} within {timeout:.1f}s "
        f"(last status: {status!r})"
    )


def _wait_for_hls_playlist(stream_key: str, timeout: float) -> float:
    playlist_url = f"{HLS_URL}/live/{stream_key}/index.m3u8"
    started = perf_counter()
    while perf_counter() - started < timeout:
        try:
            response = httpx.get(playlist_url, follow_redirects=True, timeout=5.0)
        except httpx.TimeoutException:
            continue
        if response.status_code == 200 and response.text.startswith("#EXTM3U"):
            return perf_counter() - started
        sleep(0.5)

    pytest.fail(f"HLS playlist was not ready within {timeout:.1f}s: {playlist_url}")


@dataclass(frozen=True)
class CameraUnderTest:
    backend: httpx.Client
    camera_id: str
    stream_key: str

    def _data(self, method: str, path: str = ""):
        response = self.backend.request(method, f"/api/cameras/{self.camera_id}{path}")
        assert response.status_code == 200, response.text
        return response.json()["data"]

    def start(self) -> str:
        return self._data("POST", "/stream/start")["status"]

    def stop(self) -> str:
        return self._data("POST", "/stream/stop")["status"]

    def saved_status(self) -> str:
        """Status in the database. Reading it never asks the media API."""
        return self._data("GET")["status"]

    def polled_status(self) -> str:
        """Status the web page polls. It asks the media API and saves the answer."""
        return self._data("GET", "/stream")["camera_status"]

    def sessions(self) -> list[dict]:
        """Recorded sessions, newest first."""
        return self._data("GET", "/stream/sessions")

    def _media_status(self, **params: str) -> str:
        path = f"/streams/{self.camera_id}"
        response = httpx.get(
            f"{MEDIA_URL}{path}",
            params=params,
            headers=_signed_get_headers(path),
            timeout=5.0,
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]["status"]

    def registered_status(self) -> str:
        """What the media API reports from its registration of this camera."""
        return self._media_status()

    def publisher_status(self) -> str:
        """What the media API reports for the stream key, registered or not."""
        return self._media_status(stream_key=self.stream_key)


@pytest.fixture(scope="module")
def backend() -> Iterator[httpx.Client]:
    email = f"integration-{uuid.uuid4().hex[:8]}@example.com"
    # Use the project's script, so a schema change cannot break this login.
    _compose(
        "exec",
        "-T",
        "backend-test",
        "python",
        "create_admin.py",
        stdin=f"{email}\n{ADMIN_PASSWORD}\nIntegration Admin\n",
    )
    with httpx.Client(base_url=BACKEND_URL, timeout=10.0) as client:
        login = client.post(
            "/api/auth/login",
            json={"email": email, "password": ADMIN_PASSWORD},
        )
        assert login.status_code == 200, login.text
        token = login.json()["data"]["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


@pytest.fixture
def camera(backend: httpx.Client) -> Iterator[CameraUnderTest]:
    suffix = uuid.uuid4().hex[:8]
    camera = CameraUnderTest(backend, f"camera-{suffix}", f"{STREAM_KEY}-{suffix}")
    created = backend.post(
        "/api/cameras",
        json={
            "cameraId": camera.camera_id,
            "name": "Integration Camera",
            "streamKey": camera.stream_key,
        },
    )
    assert created.status_code == 201, created.text
    yield camera
    camera.stop()


@pytest.fixture
def publish() -> Iterator[Callable[[str], None]]:
    """Publish to a stream key the way OBS or a CCTV does, until the test ends."""

    def start(stream_key: str) -> None:
        _compose(
            "up", "-d", "--no-deps", "--force-recreate", PUBLISHER_SERVICE,
            stream_key=stream_key,
        )

    yield start
    _compose("stop", PUBLISHER_SERVICE)


def test_media_api_rejects_unsigned_requests():
    response = httpx.get(f"{MEDIA_URL}/streams/any-camera", timeout=5.0)

    assert response.status_code == 401


def test_started_camera_runs_once_video_arrives(camera, publish):
    started = perf_counter()
    assert camera.start() == "STARTING"
    start_api_seconds = perf_counter() - started
    assert start_api_seconds <= START_API_MAX_SECONDS

    # Start only saved a command; the outbox loop has to deliver it.
    delivery_seconds = _wait_for_status(
        camera.registered_status, "STARTING", DELIVERY_MAX_SECONDS
    )

    publish(camera.stream_key)
    # Nothing polls the status here, so only the hook and callback can change it.
    running_seconds = _wait_for_status(
        camera.saved_status, "RUNNING", RUNNING_MAX_SECONDS
    )
    hls_seconds = _wait_for_hls_playlist(camera.stream_key, HLS_MAX_SECONDS)

    assert camera.polled_status() == "RUNNING"
    assert [session["status"] for session in camera.sessions()] == ["RUNNING"]
    print(
        "\nintegration timings: "
        f"start_api={start_api_seconds:.3f}s, "
        f"command_delivery={delivery_seconds:.3f}s, "
        f"callback_running={running_seconds:.3f}s, "
        f"hls_ready={hls_seconds:.3f}s"
    )


def test_stopped_camera_stays_stopped_while_video_keeps_arriving(camera, publish):
    publish(camera.stream_key)
    camera.start()
    _wait_for_status(camera.saved_status, "RUNNING", RUNNING_MAX_SECONDS)

    started = perf_counter()
    assert camera.stop() == "STOPPED"
    stop_api_seconds = perf_counter() - started
    assert stop_api_seconds <= STOP_API_MAX_SECONDS
    delivery_seconds = _wait_for_status(
        camera.registered_status, "STOPPED", DELIVERY_MAX_SECONDS
    )

    # OBS and CCTVs do not know about the stop, so the video is still arriving.
    assert camera.publisher_status() == "RUNNING"
    for _ in range(5):
        assert camera.polled_status() == "STOPPED"
        sleep(0.3)
    sessions = camera.sessions()
    assert [session["status"] for session in sessions] == ["STOPPED"]
    assert sessions[0]["stopped_at"] is not None

    camera.start()
    restart_seconds = _wait_for_status(
        camera.saved_status, "RUNNING", RUNNING_MAX_SECONDS
    )
    assert [session["status"] for session in camera.sessions()] == ["RUNNING", "STOPPED"]
    print(
        "\nintegration timings: "
        f"stop_api={stop_api_seconds:.3f}s, "
        f"command_delivery={delivery_seconds:.3f}s, "
        f"restart_running={restart_seconds:.3f}s"
    )
