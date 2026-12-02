#!/usr/bin/env bash
set -euo pipefail

: "${AWS_REGION:?AWS_REGION must be set}"
: "${IMAGE_URI:?IMAGE_URI must be set}"
: "${IMAGE_TAG:?IMAGE_TAG must be set}"
: "${MEDIAMTX_IMAGE_TAG:?MEDIAMTX_IMAGE_TAG must be set}"

DEPLOY_DIR="/opt/deepgu/deploy/media"
ENV_FILE="$DEPLOY_DIR/.env.production"
IMAGE_ENV_FILE="$DEPLOY_DIR/.deploy-image"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE. Create it from .env.production.example before the first deployment." >&2
  exit 1
fi

REGISTRY="${IMAGE_URI%%/*}"
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY"

# This host receives a unique image tag on every deployment. Keep the image
# used by the running containers, but remove older unreferenced images and
# build cache before pulling so the root volume cannot fill indefinitely.
docker image prune --all --force
docker builder prune --all --force
docker system df

docker pull "$IMAGE_URI:$IMAGE_TAG"
docker pull "$IMAGE_URI:$MEDIAMTX_IMAGE_TAG"

printf 'MEDIA_IMAGE=%s\nMEDIAMTX_IMAGE=%s\n' \
  "$IMAGE_URI:$IMAGE_TAG" \
  "$IMAGE_URI:$MEDIAMTX_IMAGE_TAG" > "$IMAGE_ENV_FILE"
chmod 600 "$IMAGE_ENV_FILE"

cd "$DEPLOY_DIR"
docker compose --env-file "$ENV_FILE" --env-file "$IMAGE_ENV_FILE" -f docker-compose.prod.yml \
  config --quiet
docker compose --env-file "$ENV_FILE" --env-file "$IMAGE_ENV_FILE" -f docker-compose.prod.yml \
  up -d --no-build --remove-orphans

for _ in {1..20}; do
  if docker compose --env-file "$ENV_FILE" --env-file "$IMAGE_ENV_FILE" -f docker-compose.prod.yml \
    exec -T media-api python -c \
      "import urllib.request; urllib.request.urlopen('http://localhost:9000/health', timeout=3)"; then
    echo "Media deployment is healthy."
    # The previous release becomes unreferenced only after Compose replaces
    # the containers, so clean it up after the health check as well.
    docker image prune --all --force
    docker builder prune --all --force
    exit 0
  fi
  sleep 3
done

docker compose --env-file "$ENV_FILE" --env-file "$IMAGE_ENV_FILE" -f docker-compose.prod.yml \
  logs --tail=100 media-api mediamtx
exit 1
