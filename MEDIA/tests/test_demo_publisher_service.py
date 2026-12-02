import json
from types import SimpleNamespace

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
