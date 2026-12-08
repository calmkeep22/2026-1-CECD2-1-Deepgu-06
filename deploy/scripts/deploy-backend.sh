#!/usr/bin/env bash
set -euo pipefail

: "${AWS_REGION:?AWS_REGION must be set}"
: "${IMAGE_URI:?IMAGE_URI must be set}"
: "${IMAGE_TAG:?IMAGE_TAG must be set}"

DEPLOY_DIR="/opt/deepgu/deploy/backend"
ENV_FILE="$DEPLOY_DIR/.env.production"
IMAGE_ENV_FILE="$DEPLOY_DIR/.deploy-image"
AI_IMAGE_ENV_FILE="$DEPLOY_DIR/.deploy-ai-image"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE. Create it from .env.production.example before the first deployment." >&2
  exit 1
fi

REGISTRY="${IMAGE_URI%%/*}"
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY"
docker pull "$IMAGE_URI:$IMAGE_TAG"

printf 'BACKEND_IMAGE=%s\n' "$IMAGE_URI:$IMAGE_TAG" > "$IMAGE_ENV_FILE"
chmod 600 "$IMAGE_ENV_FILE"

cd "$DEPLOY_DIR"
COMPOSE_ENV=(--env-file "$ENV_FILE" --env-file "$IMAGE_ENV_FILE")
COMPOSE_PROFILE=()
if [[ -f "$AI_IMAGE_ENV_FILE" ]]; then
  COMPOSE_ENV+=(--env-file "$AI_IMAGE_ENV_FILE")
  COMPOSE_PROFILE=(--profile ai)
fi

docker compose "${COMPOSE_ENV[@]}" "${COMPOSE_PROFILE[@]}" -f docker-compose.prod.yml \
  run --rm backend alembic upgrade head
docker compose "${COMPOSE_ENV[@]}" "${COMPOSE_PROFILE[@]}" -f docker-compose.prod.yml \
  up -d --no-build --remove-orphans

for _ in {1..20}; do
  if docker compose "${COMPOSE_ENV[@]}" "${COMPOSE_PROFILE[@]}" -f docker-compose.prod.yml \
    exec -T backend python -c \
      "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready', timeout=3)"; then
    echo "Backend deployment is healthy."
    exit 0
  fi
  sleep 3
done

docker compose "${COMPOSE_ENV[@]}" "${COMPOSE_PROFILE[@]}" -f docker-compose.prod.yml logs --tail=100 backend
exit 1
