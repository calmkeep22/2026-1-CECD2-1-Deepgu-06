# Backend-media integration tests

These tests run the real stream control path: backend, media API, MediaMTX, MySQL
and Redis in containers, with FFmpeg publishing over RTMP. CI runs them on every
pull request that touches the backend, the media server or this stack.

They check that:

- the media API rejects unsigned requests
- start is delivered through the outbox, and the camera becomes `RUNNING` through
  the MediaMTX hook and the media API callback, with a playable HLS playlist
- stop holds while the publisher keeps sending, and the camera can start again

Each run also prints the delivery, `RUNNING`, HLS and stop timings.

## Run locally

No video file or AWS credentials are needed. From the repository root:

```bash
pip install -r tests/integration/requirements-test.txt
docker compose -f compose.test.yml up --build --wait
RUN_INTEGRATION_TESTS=1 python -m pytest tests/integration -v -s
docker compose -f compose.test.yml --profile streaming down -v
```

CI uses Python 3.11. Set `TEST_VIDEO_PATH` to an absolute MP4 path to publish that
file instead of the generated test pattern. On Windows, this script does all of the
steps with a video file:

```powershell
.\scripts\run-stream-integration.ps1 -VideoPath "C:\videos\sample.mp4"
```

The stack exposes backend `18000`, media API `19000`, MySQL `3307`, MediaMTX
RTMP `11935`, HLS `18888`, and MediaMTX API `19997` on localhost.

Time limits can be overridden with `TEST_START_API_MAX_SECONDS`,
`TEST_DELIVERY_MAX_SECONDS`, `TEST_RUNNING_MAX_SECONDS`, `TEST_HLS_MAX_SECONDS`,
and `TEST_STOP_API_MAX_SECONDS`.
