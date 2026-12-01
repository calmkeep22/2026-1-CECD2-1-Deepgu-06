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

The backend and media hosts must use the same `CALLBACK_SECRET`. Keep
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` empty on the backend host and
attach an EC2 IAM role that grants access only to the production S3 bucket.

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

## Verify

```bash
curl https://api.deepgu.cloud/ready
curl https://media.deepgu.cloud/live/test/index.m3u8
sudo docker compose --env-file deploy/backend/.deploy-image -f deploy/backend/docker-compose.prod.yml ps
sudo docker compose --env-file deploy/media/.deploy-image -f deploy/media/docker-compose.prod.yml ps
```

The HLS verification returns 404 until an RTMP publisher is active. Publish to
`rtmp://media.deepgu.cloud/live/<stream-key>` and open WHEP at
`https://media.deepgu.cloud/live/<stream-key>/whep`.
