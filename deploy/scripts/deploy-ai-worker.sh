#!/usr/bin/env bash
set -euo pipefail

: "${AWS_REGION:?AWS_REGION must be set}"
: "${IMAGE_URI:?IMAGE_URI must be set}"
: "${IMAGE_TAG:?IMAGE_TAG must be set}"

DEPLOY_DIR="/opt/deepgu/deploy/backend"
ENV_FILE="$DEPLOY_DIR/.env.production"
BACKEND_IMAGE_ENV_FILE="$DEPLOY_DIR/.deploy-image"
AI_IMAGE_ENV_FILE="$DEPLOY_DIR/.deploy-ai-image"

for required in "$ENV_FILE" "$BACKEND_IMAGE_ENV_FILE"; do
  if [[ ! -f "$required" ]]; then
    echo "Missing $required. Deploy and configure the backend first." >&2
    exit 1
  fi
done

for key in AI_MEDIA_RTMP_BASE_URL AI_CAMERA_ID; do
  if ! grep -Eq "^${key}=.+" "$ENV_FILE"; then
    echo "Missing $key in $ENV_FILE" >&2
    exit 1
  fi
done

REGISTRY="${IMAGE_URI%%/*}"
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY"
docker pull "$IMAGE_URI:$IMAGE_TAG"

printf 'AI_WORKER_IMAGE=%s\n' "$IMAGE_URI:$IMAGE_TAG" > "$AI_IMAGE_ENV_FILE"
chmod 600 "$AI_IMAGE_ENV_FILE"

cd "$DEPLOY_DIR"
COMPOSE_ENV=(
  --env-file "$ENV_FILE"
  --env-file "$BACKEND_IMAGE_ENV_FILE"
  --env-file "$AI_IMAGE_ENV_FILE"
)

docker compose "${COMPOSE_ENV[@]}" --profile ai -f docker-compose.prod.yml config --quiet
docker compose "${COMPOSE_ENV[@]}" --profile ai -f docker-compose.prod.yml \
  up -d --no-build ai-worker

sleep 10
if docker compose "${COMPOSE_ENV[@]}" --profile ai -f docker-compose.prod.yml \
  ps --status running --services | grep -qx ai-worker; then
  echo "AI worker deployment is running."
  docker compose "${COMPOSE_ENV[@]}" --profile ai -f docker-compose.prod.yml \
    logs --tail=50 ai-worker
  exit 0
fi

docker compose "${COMPOSE_ENV[@]}" --profile ai -f docker-compose.prod.yml \
  logs --tail=150 ai-worker
exit 1
