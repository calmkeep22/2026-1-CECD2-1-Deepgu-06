import json
import logging
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

from jose import jwt

from app.core.config import settings


logger = logging.getLogger(__name__)


@dataclass
class DemoPublisher:
    process: subprocess.Popen
    last_heartbeat: float


_publisher: DemoPublisher | None = None
_lock = Lock()


def _create_demo_publish_token() -> str:
    now = datetime.now(UTC)
    path = f"{settings.rtmp_app}/{settings.demo_stream_key}"
    return jwt.encode(
        {
            "sub": f"camera:{settings.demo_camera_id}",
            "type": "media-publish",
            "camera_id": settings.demo_camera_id,
            "path": path,
            "actions": ["publish"],
            "iss": settings.media_token_issuer,
            "aud": settings.media_token_audience,
            "iat": now,
            "exp": now + timedelta(hours=1),
        },
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )


def is_demo_camera(camera_id: str) -> bool:
    return settings.demo_enabled and camera_id == settings.demo_camera_id


def _can_copy_video(video_path: str) -> bool:
    """Return whether the first video track is WebRTC-safe H.264."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,has_b_frames",
                "-of", "json",
                video_path,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        streams = json.loads(result.stdout).get("streams", [])
        if not streams:
            return False
        video = streams[0]
        return video.get("codec_name") == "h264" and int(video.get("has_b_frames", 0)) == 0
    except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError):
        logger.exception("failed to inspect demo video; transcoding for WebRTC safety")
        return False


def _command(*, copy_codecs: bool | None = None) -> list[str]:
    output_url = (
        f"rtmp://{settings.rtmp_host}:{settings.rtmp_port}/"
        f"{settings.rtmp_app}/{settings.demo_stream_key}"
        f"?{urlencode({'token': _create_demo_publish_token()})}"
    )
    if copy_codecs is None:
        copy_codecs = settings.demo_ffmpeg_copy_codecs and _can_copy_video(
            settings.demo_video_path
        )
        if settings.demo_ffmpeg_copy_codecs and not copy_codecs:
            logger.warning(
                "demo video is not WebRTC-safe H.264; transcoding with B-frames disabled"
            )

    codec_args = ["-c", "copy"] if copy_codecs else [
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-tune", "zerolatency",
        "-profile:v", "baseline",
        "-bf", "0",
        "-pix_fmt", "yuv420p",
        "-g", "60",
        "-c:a", "aac",
    ]
    return [
        settings.ffmpeg_binary,
        "-hide_banner",
        "-loglevel", "warning",
        "-re",
        "-stream_loop", "-1",
        "-i", settings.demo_video_path,
        *codec_args,
        "-f", "flv",
        output_url,
    ]


def ensure_demo_publisher(camera_id: str) -> dict:
    global _publisher
    if not is_demo_camera(camera_id):
        return {"managed": False, "running": False}

    video = Path(settings.demo_video_path)
    if not video.is_file():
        raise RuntimeError(f"demo video not found: {video}")

    now = time.monotonic()
    with _lock:
        if _publisher and _publisher.process.poll() is None:
            _publisher.last_heartbeat = now
            return {"managed": True, "running": True, "pid": _publisher.process.pid}

        process = subprocess.Popen(
            _command(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        _publisher = DemoPublisher(process=process, last_heartbeat=now)

    # Catch immediate failures such as an incompatible sample codec.
    time.sleep(0.15)
    if process.poll() is not None:
        with _lock:
            if _publisher and _publisher.process is process:
                _publisher = None
        raise RuntimeError("demo FFmpeg publisher exited immediately")

    logger.info("demo publisher started pid=%s camera=%s", process.pid, camera_id)
    return {"managed": True, "running": True, "pid": process.pid}


def heartbeat_demo_publisher(camera_id: str) -> dict:
    return ensure_demo_publisher(camera_id)


def stop_demo_publisher(camera_id: str) -> bool:
    global _publisher
    if not is_demo_camera(camera_id):
        return False

    with _lock:
        entry = _publisher
        _publisher = None

    if not entry or entry.process.poll() is not None:
        return False

    entry.process.terminate()
    try:
        entry.process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        entry.process.kill()
        entry.process.wait(timeout=2)
    logger.info("demo publisher stopped pid=%s camera=%s", entry.process.pid, camera_id)
    return True


def monitor_demo_publisher() -> None:
    while True:
        time.sleep(15)
        with _lock:
            entry = _publisher
            expired = bool(
                entry
                and entry.process.poll() is None
                and time.monotonic() - entry.last_heartbeat
                >= settings.demo_idle_timeout_seconds
            )
        if not expired:
            continue

        if stop_demo_publisher(settings.demo_camera_id):
            # Import lazily to keep the service dependency one-way.
            from app.services.hls_service import stop_hls_stream

            stop_hls_stream(settings.demo_camera_id)
            logger.info("demo publisher stopped after idle timeout")
