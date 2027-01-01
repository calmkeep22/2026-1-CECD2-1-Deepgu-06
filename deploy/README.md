# Deepgu AWS production deployment

This directory contains the two-host production layout:

- `backend`: Caddy, FastAPI backend, and Redis
- `media`: Caddy, media API, and MediaMTX

## Prepare environment files

On each server, copy the matching example without committing the resulting file:

```bash
cp deploy/backend/.env.production.example deploy/backend/.env.production
cp deploy/media/.env.production.example deploy/media/.env.production
```

The backend, media host, and AI worker must use the same `CALLBACK_SECRET`; the
backend and media hosts must also use the same
`MEDIA_TOKEN_SECRET`. The media token secret is separate from the login
`JWT_SECRET_KEY`; it signs short-lived, path-scoped playback tokens only. Keep
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` empty on the backend host and
attach an EC2 IAM role that grants access only to the production S3 bucket.

Set `MEDIA_API_BIND_ADDRESS` on the media host to that EC2 instance's private
IPv4 address. Port 9000 must allow inbound traffic only from the backend EC2
security group. Do not use `0.0.0.0` or the public IPv4 address. The backend's
`MEDIA_SERVER_BASE_URL` must use the same private address.

Generate the runtime media secrets before the first authenticated deployment:

```bash
openssl rand -hex 32 # MEDIA_TOKEN_SECRET, copy the same value to both hosts
openssl rand -hex 32 # MEDIAMTX_AUTH_SECRET, media host only
```

`MEDIA_TOKEN_SECRET` signs both short-lived viewer tokens and camera-scoped
publisher tokens. Registering a camera or requesting a new publish URL from the
admin UI does not require an EC2 environment change or container restart.

## One-time host bootstrap

Install Docker, Compose, Git, and the AWS CLI on both EC2 instances. Clone the
public repository into `/opt/deepgu`, then create the matching production env
file on each host:

```bash
sudo git clone --branch main --single-branch \
  https://github.com/calmkeep22/2026-1-CECD2-1-Deepgu-06.git /opt/deepgu

sudo cp /opt/deepgu/deploy/backend/.env.production.example \
  /opt/deepgu/deploy/backend/.env.production

sudo cp /opt/deepgu/deploy/media/.env.production.example \
  /opt/deepgu/deploy/media/.env.production
```

Only create the backend env file on the backend host and the media env file on
the media host. Set file permissions to `600` after editing.

`MEDIA_DOMAIN` is also injected into MediaMTX as its public WebRTC ICE host at
deployment time. Keep UDP port `8189` open in the media instance security group;
WHEP can succeed over HTTPS while playback still fails when this UDP path is
blocked.

## GitHub Actions variables

Configure these repository variables under Actions:

```bash
AWS_ROLE_ARN=arn:aws:iam::<account-id>:role/deepgu-github-actions-role
BACKEND_INSTANCE_ID=i-...
MEDIA_INSTANCE_ID=i-...
```

No AWS access key or EC2 SSH private key is stored in GitHub. The workflows use
GitHub OIDC to push commit-tagged images to ECR and AWS Systems Manager to run
the deployment scripts. Runtime secrets remain only in each host's
`.env.production` file.

The backend deployment runs `alembic upgrade head` before replacing the
containers. Both deployment scripts perform an internal health check and fail
the workflow when the new service is not healthy.

Browser SSE connections never put the login JWT in the EventSource URL. The
frontend first requests a camera-scoped ticket with its normal Authorization
header. The backend stores only a hash of that random ticket in Redis, expires
it after `SSE_TOKEN_EXPIRE_SECONDS`, and atomically consumes it on connection.
Reusing the same ticket is rejected. SSE connections are periodically closed
after `SSE_CONNECTION_MAX_SECONDS` so reconnects re-check the user's current
account and camera permissions with a newly issued ticket.

Delivered events are retained in a bounded Redis Stream. The browser stores
the last SSE event ID for each camera and supplies it on reconnect, allowing
the backend to replay the missing range instead of silently dropping it.

Stream start/stop endpoints commit the camera's desired state and a versioned
outbox command in one database transaction. Any backend instance may claim a
due command with `FOR UPDATE SKIP LOCKED`; failed commands use exponential
backoff and move to `DEAD` after the configured retry limit. A stale callback
or delayed start command cannot override a newer stop because operation
versions are checked at every boundary. Administrators can inspect counts and
the oldest pending command at `GET /api/ops/summary`.
All backend replicas may run the reconciliation loop; a MySQL advisory lock
elects only one replica for each cycle, so replicas do not multiply Media API
polls or issue competing recovery commands.

Backend↔Media and AI/Media→Backend control requests use HMAC signatures over
the timestamp, nonce, method, path and exact body hash. Redis rejects reused
nonces at the backend. Rotate `CALLBACK_SECRET` on the backend, media host, and
AI worker together during a maintenance window; mixed values make internal
requests fail closed.

## CPU motion AI worker with optional Bedrock

The optional AI worker runs as a resource-limited container on the backend EC2
host. It keeps only resized 320x180 frames in memory and uses frame-difference
motion to create events. Bedrock is disabled by default, so the normal worker
path has no model-call charge and needs no Bedrock IAM permission. Qwen3 VL can
still be enabled later as an optional second-stage refiner.

Add these values to `deploy/backend/.env.production` before the first AI
deployment:

```bash
AI_MEDIA_RTMP_BASE_URL=rtmp://<media-private-ip>:1935
AI_MAX_CONCURRENT_CAMERAS=1
AI_CAMERA_DISCOVERY_INTERVAL_SECONDS=5
AI_WORKER_CPUS=1.0
AI_WORKER_MEMORY=2g
AI_OUTPUT_ROOT=/var/lib/deepgu-ai/runs
AI_KEEP_RUN_ARTIFACTS=false
AI_CAPTURE_WIDTH=320
AI_CAPTURE_HEIGHT=180
MOTION_START_SCORE=0.40
MOTION_END_SCORE=0.36
BEDROCK_ENABLED=false
BEDROCK_MODEL_ID=qwen.qwen3-vl-235b-a22b
BEDROCK_REGION=us-east-1
BEDROCK_MAX_CALLS_PER_HOUR=60
BEDROCK_MIN_CALL_INTERVAL_SECONDS=5
SLOWFAST_CANDIDATE=motion-cpu-v1
```

The worker never stores a long-lived MediaMTX read token. On every RTMP
reconnection it sends an HMAC-signed request to the backend, receives a fresh
camera-scoped 15-minute token, and omits the token from its logs.

The worker also polls an HMAC-protected backend endpoint for cameras whose
stream status is `RUNNING`. It starts and stops per-camera analysis threads
automatically, so registering a camera does not require editing the server
environment. `AI_MAX_CONCURRENT_CAMERAS` limits CPU usage when several cameras
are streaming at once.

The worker saves every new event and its media under `/var/lib/deepgu-ai/outbox`
before sending it, and deletes it only after the backend has stored it. While the
backend is unreachable it retries after 2 seconds, doubling up to 60 seconds, and a
restarted or redeployed worker continues with the events it finds there. An event
keeps its ID across attempts, so the backend stores it once even if its answer got
lost. Events that the backend refuses, for example because the camera was deleted,
move to `outbox/rejected`. The newest 500 unsent and 50 refused events are kept.

Only when `BEDROCK_ENABLED=true`, the backend EC2 instance role needs
`bedrock:InvokeModel` for:

```text
arn:aws:bedrock:us-east-1::foundation-model/qwen.qwen3-vl-235b-a22b
```

The `AI Worker CI/CD` workflow builds the image in the existing
`deepgu-backend` ECR repository with `ai-*` tags and deploys it through SSM.
The backend must already be deployed because the AI deployment reuses the
backend Compose project and its `.deploy-image` file.

After pulling a version with these schema changes, run `alembic upgrade head`
before starting the new backend. This creates the outbox and audit tables and
adds camera operation versions and user token versions.

## Verify

```bash
curl https://api.deepgu.cloud/ready
sudo docker compose --env-file deploy/backend/.deploy-image -f deploy/backend/docker-compose.prod.yml ps
sudo docker compose --env-file deploy/media/.env.production --env-file deploy/media/.deploy-image -f deploy/media/docker-compose.prod.yml ps
```

HLS and WHEP require the short-lived bearer token returned by
`POST /api/cameras/<camera-id>/media-token`. The camera registration response or
`POST /api/cameras/<camera-id>/publish-token` returns a complete OBS publish URL:

```text
rtmp://media.deepgu.cloud/live/<stream-key>?token=<camera-publish-token>
```

The signed token contains the exact path, `publish` permission, and expiration
time. MediaMTX rejects the token when it is used for another camera path.

## Portfolio demo mode

Demo mode issues a 30-minute token for a dedicated `USER` account. It never
exposes a shared password or an administrator session. The assigned sample
camera starts an FFmpeg publisher on demand and stops after ten minutes without
a browser heartbeat.

1. Choose one existing camera and note both its camera ID and stream key.
2. On the backend host, add the following to `.env.production`:

   ```bash
   DEMO_ENABLED=true
   DEMO_USER_EMAIL=demo@deepgu.cloud
   DEMO_TOKEN_EXPIRE_MINUTES=30
   DEMO_CAMERA_ID=test1
   ```

3. Provision the restricted user once inside the backend container:

   ```bash
   sudo docker compose --env-file deploy/backend/.deploy-image \
     -f deploy/backend/docker-compose.prod.yml \
     exec backend python provision_demo.py \
     --email demo@deepgu.cloud --camera-id test1
   ```

4. Put a non-sensitive H.264/AAC sample at
   `/opt/deepgu/deploy/media/demo/demo.mp4` and set the media host environment:

   ```bash
   DEMO_ENABLED=true
   DEMO_CAMERA_ID=test1
   DEMO_STREAM_KEY=<the-camera-stream-key>
   DEMO_VIDEO_PATH=/app/demo/demo.mp4
   DEMO_IDLE_TIMEOUT_SECONDS=600
   DEMO_FFMPEG_COPY_CODECS=true
   ```

`DEMO_CAMERA_ID` must match on both hosts. `DEMO_STREAM_KEY` must match the
selected camera's stored stream key. Keep `DEMO_FFMPEG_COPY_CODECS=true` for
low CPU usage; encode the sample as described in `deploy/media/demo/README.md`.
The managed FFmpeg publisher creates its own short-lived, path-scoped publish
token from `MEDIA_TOKEN_SECRET` and appends it to its internal RTMP URL.

After both services are ready, set `VITE_DEMO_ENABLED=true` in the Vercel
Production environment and redeploy the frontend. Until then the public login
page keeps the demo entry hidden.
