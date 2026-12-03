#!/usr/bin/env bash
set -euo pipefail

DURATION_SECONDS="${1:-600}"
INTERVAL_SECONDS="${2:-1}"
OUTPUT_DIR="${3:-./performance-results}"

if ! [[ "$DURATION_SECONDS" =~ ^[1-9][0-9]*$ ]] || ! [[ "$INTERVAL_SECONDS" =~ ^[1-9][0-9]*$ ]]; then
  echo "usage: $0 [duration_seconds] [interval_seconds] [output_directory]" >&2
  exit 1
fi

mkdir -p "$OUTPUT_DIR"
RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)"
DOCKER_CSV="$OUTPUT_DIR/docker-stats-$RUN_ID.csv"
MEDIAMTX_LOG="$OUTPUT_DIR/mediamtx-metrics-$RUN_ID.prom"

echo 'recorded_at,container,cpu_percent,memory_usage,net_io,block_io,pids' > "$DOCKER_CSV"
echo "# DeepGu MediaMTX metrics snapshots; run_id=$RUN_ID" > "$MEDIAMTX_LOG"

echo "Collecting for ${DURATION_SECONDS}s every ${INTERVAL_SECONDS}s"
echo "Docker CSV: $DOCKER_CSV"
echo "MediaMTX metrics: $MEDIAMTX_LOG"

END_AT=$((SECONDS + DURATION_SECONDS))
while (( SECONDS < END_AT )); do
  RECORDED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  docker stats --no-stream \
    --format "${RECORDED_AT},{{.Name}},{{.CPUPerc}},{{.MemUsage}},{{.NetIO}},{{.BlockIO}},{{.PIDs}}" \
    >> "$DOCKER_CSV"

  {
    echo "# snapshot_at $RECORDED_AT"
    curl --fail --silent --show-error --max-time 2 http://127.0.0.1:9998/metrics
    echo
  } >> "$MEDIAMTX_LOG"

  sleep "$INTERVAL_SECONDS"
done

echo "Collection complete. Copy the two files together with the browser CSV."
python3 "$(dirname "$0")/summarize-performance-stats.py" "$OUTPUT_DIR"
