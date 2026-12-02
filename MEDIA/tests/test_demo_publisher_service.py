import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from jose import jwt

from app.core.config import settings
from app.services import demo_publisher_service


def test_copy_probe_accepts_h264_without_b_frames(monkeypatch):
    monkeypatch.setattr(
        demo_publisher_service.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout=json.dumps({"streams": [{"codec_name": "h264", "has_b_frames": 0}]})
        ),
    )

    assert demo_publisher_service._can_copy_video("demo.mp4") is True


def test_copy_probe_rejects_h264_with_b_frames(monkeypatch):
    monkeypatch.setattr(
        demo_publisher_service.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout=json.dumps({"streams": [{"codec_name": "h264", "has_b_frames": 2}]})
        ),
    )

    assert demo_publisher_service._can_copy_video("demo.mp4") is False


def test_transcode_command_disables_b_frames(monkeypatch):
    monkeypatch.setattr(demo_publisher_service.settings, "demo_video_path", "/demo/demo.mp4")

    command = demo_publisher_service._command(copy_codecs=False)

    assert command[command.index("-profile:v") + 1] == "baseline"
    assert command[command.index("-bf") + 1] == "0"


def test_demo_publish_command_includes_scoped_publish_token():
    command = demo_publisher_service._command(copy_codecs=True)

    parsed = urlsplit(command[-1])
    token = parse_qs(parsed.query)["token"][0]
    claims = jwt.decode(
        token,
        settings.media_token_secret,
        algorithms=[settings.media_token_algorithm],
        issuer=settings.media_token_issuer,
        audience=settings.media_token_audience,
    )
    assert claims["type"] == "media-publish"
    assert claims["path"] == f"{settings.rtmp_app}/{settings.demo_stream_key}"
