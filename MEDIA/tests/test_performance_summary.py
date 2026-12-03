import importlib.util
from pathlib import Path


SCRIPT_PATH = Path(__file__).parents[2] / "deploy" / "media" / "summarize-performance-stats.py"
SPEC = importlib.util.spec_from_file_location("performance_summary", SCRIPT_PATH)
performance_summary = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(performance_summary)


def test_summarize_docker_stats(tmp_path):
    csv_path = tmp_path / "docker-stats.csv"
    csv_path.write_text(
        "recorded_at,container,cpu_percent,memory_usage,net_io,block_io,pids\n"
        "2026-12-03T00:00:00Z,media-mediamtx-1,10.0%,100MiB / 1GiB,1MB / 2MB,0B / 0B,10\n"
        "2026-12-03T00:00:01Z,media-mediamtx-1,30.0%,120MiB / 1GiB,2MB / 3MB,0B / 0B,10\n",
        encoding="utf-8",
    )

    summary = performance_summary.summarize_docker(csv_path)

    assert summary["media-mediamtx-1"]["cpuPercentAverage"] == 20.0
    assert summary["media-mediamtx-1"]["cpuPercentMax"] == 30.0
    assert summary["media-mediamtx-1"]["memoryMiBMax"] == 120.0


def test_summarize_mediamtx_metrics(tmp_path):
    prom_path = tmp_path / "metrics.prom"
    prom_path.write_text(
        "# snapshot_at 2026-12-03T00:00:00Z\n"
        'paths_readers{name="live/test1",state="ready",readerType="webrtcSession"} 1\n'
        'webrtc_sessions{path="live/test1",state="read"} 1\n'
        'webrtc_sessions_outbound_bytes{path="live/test1",state="read"} 100\n'
        "# snapshot_at 2026-12-03T00:00:01Z\n"
        'paths_readers{name="live/test1",state="ready",readerType="webrtcSession"} 3\n'
        'webrtc_sessions{path="live/test1",state="read"} 3\n'
        'webrtc_sessions_outbound_bytes{path="live/test1",state="read"} 900\n'
        'webrtc_sessions_outbound_frames_discarded{path="live/test1",state="read"} 2\n'
        "# snapshot_at 2026-12-03T00:00:02Z\n"
        'paths_readers{name="live/test1",state="notReady",readerType="webrtcSession"} 0\n'
        'webrtc_sessions_outbound_bytes{path="live/test1",state="idle"} 0\n',
        encoding="utf-8",
    )

    summary = performance_summary.summarize_prometheus(prom_path)

    assert summary["peakReaders"] == 3
    assert summary["peakWebrtcSessions"] == 3
    assert summary["outboundBytesDelta"] == 800
    assert summary["outboundFramesDiscardedMax"] == 2
