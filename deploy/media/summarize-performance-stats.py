#!/usr/bin/env python3
import csv
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path


METRIC_RE = re.compile(r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+(?P<value>-?[0-9.eE+]+)$")
UNIT_FACTORS = {
    "B": 1,
    "kB": 1000,
    "KB": 1000,
    "KiB": 1024,
    "MB": 1000**2,
    "MiB": 1024**2,
    "GB": 1000**3,
    "GiB": 1024**3,
}


def percentile(values: list[float], ratio: float) -> float | None:
    valid = sorted(value for value in values if math.isfinite(value))
    if not valid:
        return None
    index = min(len(valid) - 1, max(0, math.ceil(len(valid) * ratio) - 1))
    return round(valid[index], 2)


def parse_size(value: str) -> float | None:
    match = re.match(r"^\s*([0-9.]+)\s*([A-Za-z]+)", value)
    if not match or match.group(2) not in UNIT_FACTORS:
        return None
    return float(match.group(1)) * UNIT_FACTORS[match.group(2)] / (1024**2)


def summarize_docker(csv_path: Path) -> dict:
    cpu_by_container: dict[str, list[float]] = defaultdict(list)
    memory_by_container: dict[str, list[float]] = defaultdict(list)
    with csv_path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            container = row["container"]
            try:
                cpu_by_container[container].append(float(row["cpu_percent"].rstrip("%")))
            except (ValueError, AttributeError):
                pass
            memory = parse_size(row["memory_usage"])
            if memory is not None:
                memory_by_container[container].append(memory)

    result = {}
    for container in sorted(set(cpu_by_container) | set(memory_by_container)):
        cpu = cpu_by_container[container]
        memory = memory_by_container[container]
        result[container] = {
            "cpuPercentAverage": round(statistics.fmean(cpu), 2) if cpu else None,
            "cpuPercentP95": percentile(cpu, 0.95),
            "cpuPercentMax": percentile(cpu, 1),
            "memoryMiBAverage": round(statistics.fmean(memory), 2) if memory else None,
            "memoryMiBMax": percentile(memory, 1),
        }
    return result


def summarize_prometheus(prom_path: Path) -> dict:
    snapshots: list[dict[str, float]] = []
    current: dict[str, float] = defaultdict(float)

    def finish_snapshot() -> None:
        nonlocal current
        if current:
            snapshots.append(dict(current))
            current = defaultdict(float)

    with prom_path.open(encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if line.startswith("# snapshot_at"):
                finish_snapshot()
                continue
            match = METRIC_RE.match(line)
            if not match:
                continue
            name = match.group("name")
            if name not in {
                "paths_readers",
                "webrtc_sessions",
                "webrtc_sessions_outbound_bytes",
                "webrtc_sessions_outbound_frames_discarded",
            }:
                continue
            current[name] += float(match.group("value"))
    finish_snapshot()

    def series(name: str) -> list[float]:
        return [snapshot.get(name, 0) for snapshot in snapshots]

    outbound = series("webrtc_sessions_outbound_bytes")
    outbound_delta = sum(
        max(0, current - previous)
        for previous, current in zip(outbound, outbound[1:])
    )
    return {
        "snapshotCount": len(snapshots),
        "peakReaders": percentile(series("paths_readers"), 1),
        "peakWebrtcSessions": percentile(series("webrtc_sessions"), 1),
        "outboundBytesDelta": round(outbound_delta, 2),
        "outboundFramesDiscardedMax": percentile(
            series("webrtc_sessions_outbound_frames_discarded"), 1
        ),
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: summarize-performance-stats.py OUTPUT_DIRECTORY")
    output_dir = Path(sys.argv[1]).resolve()
    docker_files = sorted(output_dir.glob("docker-stats-*.csv"))
    prom_files = sorted(output_dir.glob("mediamtx-metrics-*.prom"))
    if not docker_files or not prom_files:
        raise SystemExit("docker stats or MediaMTX metrics file not found")

    summary = {
        "docker": summarize_docker(docker_files[-1]),
        "mediamtx": summarize_prometheus(prom_files[-1]),
    }
    json_path = output_dir / "server-summary.json"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
