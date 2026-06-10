#!/usr/bin/env bash
# Nightly pg_dump to S3. Install on the EC2 host crontab, e.g.:
#   0 3 * * * /home/ubuntu/rwa-backend/scripts/backup.sh >> /var/log/rwa-backup.log 2>&1
# Requires: aws cli configured (instance role with s3:PutObject is cleanest).
set -euo pipefail

BUCKET="${RWA_BACKUP_BUCKET:?set RWA_BACKUP_BUCKET}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
COMPOSE_DIR="$(cd "$(dirname "$0")/.." && pwd)"

cd "$COMPOSE_DIR"
docker compose exec -T db pg_dump -U rwa -Fc rwa | \
    aws s3 cp - "s3://${BUCKET}/rwa/rwa-${STAMP}.dump"
echo "backup ok: rwa-${STAMP}.dump"
