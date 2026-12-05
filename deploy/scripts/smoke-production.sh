#!/usr/bin/env bash
set -euo pipefail

API_URL="${API_URL:-https://api.deepgu.cloud}"
MEDIA_URL="${MEDIA_URL:-https://media.deepgu.cloud}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-30}"
RETRY_SECONDS="${RETRY_SECONDS:-10}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

request_code() {
  curl --silent --show-error --location --output /dev/null --write-out '%{http_code}' "$@"
}

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  if ! curl --fail --silent --show-error \
    -X POST "$API_URL/api/auth/demo" > "$WORK_DIR/login.json"; then
    echo "Smoke attempt $attempt: demo login unavailable"
    sleep "$RETRY_SECONDS"
    continue
  fi

  login_token="$(jq -er '.data.access_token' "$WORK_DIR/login.json")"
  auth_header="Authorization: Bearer $login_token"

  if ! curl --fail --silent --show-error -H "$auth_header" \
    "$API_URL/api/cameras" > "$WORK_DIR/cameras.json"; then
    echo "Smoke attempt $attempt: camera list unavailable"
    sleep "$RETRY_SECONDS"
    continue
  fi
  camera_id="$(jq -er '.data[0].cameraId' "$WORK_DIR/cameras.json")"

  if ! curl --fail --silent --show-error -X POST -H "$auth_header" \
    -H 'Content-Type: application/json' \
    -d "$(jq -cn --arg camera_id "$camera_id" '{camera_id: $camera_id}')" \
    "$API_URL/api/events/stream-ticket" > "$WORK_DIR/sse-ticket.json"; then
    echo "Smoke attempt $attempt: SSE ticket unavailable"
    sleep "$RETRY_SECONDS"
    continue
  fi
  sse_ticket="$(jq -er '.data.ticket' "$WORK_DIR/sse-ticket.json")"
  sse_url="$API_URL/api/events/stream?ticket=$sse_ticket"
  first_sse_code="$(curl --silent --output /dev/null --max-time 2 \
    --write-out '%{http_code}' "$sse_url" || true)"
  reused_sse_code="$(request_code "$sse_url" || true)"
  if [ "$first_sse_code" != "200" ] || [ "$reused_sse_code" != "401" ]; then
    echo "Smoke attempt $attempt: unexpected SSE ticket status first=$first_sse_code reused=$reused_sse_code"
    sleep "$RETRY_SECONDS"
    continue
  fi

  if ! curl --fail --silent --show-error -X POST -H "$auth_header" \
    -H 'Content-Type: application/json' -d '{}' \
    "$API_URL/api/cameras/$camera_id/stream/start" > /dev/null; then
    echo "Smoke attempt $attempt: stream start unavailable"
    sleep "$RETRY_SECONDS"
    continue
  fi

  stream_status=""
  for _ in {1..20}; do
    curl --fail --silent --show-error -H "$auth_header" \
      "$API_URL/api/cameras/$camera_id/stream" > "$WORK_DIR/status.json" || true
    stream_status="$(jq -r '.data.camera_status // empty' "$WORK_DIR/status.json" 2>/dev/null || true)"
    [ "$stream_status" = "RUNNING" ] && break
    sleep 2
  done
  if [ "$stream_status" != "RUNNING" ]; then
    echo "Smoke attempt $attempt: stream did not become RUNNING"
    sleep "$RETRY_SECONDS"
    continue
  fi

  if ! curl --fail --silent --show-error -X POST -H "$auth_header" \
    -H 'Content-Type: application/json' -d '{}' \
    "$API_URL/api/cameras/$camera_id/media-token" > "$WORK_DIR/media-token.json"; then
    echo "Smoke attempt $attempt: media token unavailable"
    sleep "$RETRY_SECONDS"
    continue
  fi
  media_token="$(jq -er '.data.token' "$WORK_DIR/media-token.json")"
  media_path="$(jq -er '.data.path' "$WORK_DIR/media-token.json")"
  hls_url="$MEDIA_URL/$media_path/index.m3u8"

  anonymous_code="$(request_code "$hls_url" || true)"
  authenticated_code="$(request_code -H "Authorization: Bearer $media_token" "$hls_url" || true)"
  if [ "$anonymous_code" = "401" ] && [ "$authenticated_code" = "200" ]; then
    echo "Production smoke passed camera=$camera_id anonymous=$anonymous_code authenticated=$authenticated_code"
    exit 0
  fi

  echo "Smoke attempt $attempt: unexpected HLS status anonymous=$anonymous_code authenticated=$authenticated_code"
  sleep "$RETRY_SECONDS"
done

echo "Production smoke failed after $MAX_ATTEMPTS attempts" >&2
exit 1
