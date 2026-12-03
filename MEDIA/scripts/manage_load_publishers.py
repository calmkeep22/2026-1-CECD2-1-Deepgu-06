#!/usr/bin/env python3
"""Manage synthetic RTMP publishers for an isolated production load test.

This CLI is intentionally not exposed through HTTP. It is invoked through
SSM + ``docker compose exec`` and keeps all signing secrets on the media EC2.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from jose import jwt

from app.core.config import settings
from app.services.demo_publisher_service import _can_copy_video


STATE_PATH = Path("/tmp/deepgu-load-publishers.json")


def _token(*, camera_id: str, stream_key: str, action: str, ttl_seconds: int) -> str:
    now = datetime.now(UTC)
    token_type = "media-publish" if action == "publish" else "media"
    return jwt.encode(
        {
            "sub": f"camera:{camera_id}" if action == "publish" else "load-test-viewer",
            "type": token_type,
            "camera_id": camera_id,
            "path": f"{settings.mediamtx_rtmp_app}/{stream_key}",
            "actions": [action],
            "iss": settings.media_token_issuer,
            "aud": settings.media_token_audience,
            "iat": now,
            "exp": now + timedelta(seconds=ttl_seconds),
        },
        settings.media_token_secret,
        algorithm=settings.media_token_algorithm,
    )


def _command(*, camera_id: str, stream_key: str, ttl_seconds: int) -> list[str]:
    publish_token = _token(
        camera_id=camera_id,
        stream_key=stream_key,
        action="publish",
        ttl_seconds=ttl_seconds,
    )
    output_url = (
        f"rtmp://{settings.rtmp_host}:{settings.rtmp_port}/"
        f"{settings.mediamtx_rtmp_app}/{stream_key}"
        f"?{urlencode({'token': publish_token})}"
    )
    return [
        settings.ffmpeg_binary,
        "-hide_banner",
        "-loglevel", "error",
        "-re",
        "-stream_loop", "-1",
        "-i", settings.demo_video_path,
        "-c", "copy",
        "-f", "flv",
        output_url,
    ]


def _load_state() -> dict | None:
    if not STATE_PATH.is_file():
        return None
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _owned_process(pid: int, stream_key: str) -> bool:
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        return False
    return "ffmpeg" in command and f"/{stream_key}?" in command


def _stop_process(pid: int, stream_key: str) -> None:
    if not _owned_process(pid, stream_key):
        return
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if not _owned_process(pid, stream_key):
            return
        time.sleep(0.1)
    if _owned_process(pid, stream_key):
        os.kill(pid, signal.SIGKILL)


def stop(prefix: str | None = None) -> dict:
    state = _load_state()
    if not state:
        STATE_PATH.unlink(missing_ok=True)
        return {"stopped": 0}
    if prefix and state.get("prefix") != prefix:
        raise RuntimeError(
            f"active load test prefix is {state.get('prefix')!r}, not {prefix!r}"
        )
    stopped = 0
    for publisher in state.get("publishers", []):
        pid = int(publisher["pid"])
        stream_key = str(publisher["streamKey"])
        if _owned_process(pid, stream_key):
            _stop_process(pid, stream_key)
            stopped += 1
    STATE_PATH.unlink(missing_ok=True)
    return {"stopped": stopped, "prefix": state.get("prefix")}


def start(*, streams: int, prefix: str, ttl_seconds: int) -> dict:
    if not 1 <= streams <= 20:
        raise ValueError("streams must be between 1 and 20")
    if not prefix or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in prefix):
        raise ValueError("prefix must contain only lowercase letters, digits, and hyphens")
    if ttl_seconds < 600:
        raise ValueError("ttl-seconds must be at least 600")

    active = _load_state()
    if active:
        raise RuntimeError(f"another load test is active: {active.get('prefix')!r}")
    if not Path(settings.demo_video_path).is_file():
        raise RuntimeError(f"demo video not found: {settings.demo_video_path}")
    if not _can_copy_video(settings.demo_video_path):
        raise RuntimeError("demo video must be H.264 without B-frames; refusing to transcode on the server")

    publishers = []
    targets = []
    try:
        for index in range(1, streams + 1):
            camera_id = f"{prefix}-{index:02d}"
            stream_key = camera_id
            process = subprocess.Popen(
                _command(
                    camera_id=camera_id,
                    stream_key=stream_key,
                    ttl_seconds=ttl_seconds,
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            publishers.append(
                {"cameraId": camera_id, "streamKey": stream_key, "pid": process.pid}
            )
            targets.append(
                {
                    "cameraId": camera_id,
                    "path": f"{settings.mediamtx_rtmp_app}/{stream_key}",
                    "token": _token(
                        camera_id=camera_id,
                        stream_key=stream_key,
                        action="read",
                        ttl_seconds=ttl_seconds,
                    ),
                }
            )

        time.sleep(1)
        failed = [item for item in publishers if not _owned_process(item["pid"], item["streamKey"])]
        if failed:
            raise RuntimeError(f"synthetic publishers exited early: {failed}")
        state = {
            "prefix": prefix,
            "createdAt": datetime.now(UTC).isoformat(),
            "publishers": publishers,
        }
        STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
        return {"prefix": prefix, "targets": targets, "publishers": publishers}
    except Exception:
        for publisher in publishers:
            _stop_process(int(publisher["pid"]), str(publisher["streamKey"]))
        STATE_PATH.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="action", required=True)

    start_parser = subparsers.add_parser("start")
    start_parser.add_argument("--streams", type=int, required=True)
    start_parser.add_argument("--prefix", required=True)
    start_parser.add_argument("--ttl-seconds", type=int, default=7200)

    stop_parser = subparsers.add_parser("stop")
    stop_parser.add_argument("--prefix")
    subparsers.add_parser("status")

    args = parser.parse_args()
    if args.action == "start":
        result = start(streams=args.streams, prefix=args.prefix, ttl_seconds=args.ttl_seconds)
    elif args.action == "stop":
        result = stop(args.prefix)
    else:
        result = _load_state() or {"active": False}
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
