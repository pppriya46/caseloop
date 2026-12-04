#!/usr/bin/env bash
# Database backup to the GCS bucket (PLAN.md Phase 6, "Operations").
#
#   deploy/backup.sh            run by the caseloop-backup timer (deploy/systemd/), or by hand
#
# Dumps Postgres from the running stack, checks the dump can be read back, then copies
# it to gs://$GCS_BUCKET/backups/. On the VM, gcloud signs in as the VM's service
# account, so no key file is needed. Restore (into an empty database):
#   gcloud storage cp gs://<bucket>/backups/<file>.dump - | docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists'
set -euo pipefail
export PATH="/snap/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
cd "$(dirname "$0")/.."

BUCKET=$(grep -E '^GCS_BUCKET=' .env | cut -d= -f2 | awk '{print $1}')
[ -n "$BUCKET" ] || { echo "GCS_BUCKET is not set in .env" >&2; exit 1; }
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
TMP=$(mktemp /tmp/caseloop-backup.XXXXXX)
trap 'rm -f "$TMP"' EXIT

# Right after the VM starts, the timer can fire before Postgres is up: wait up to 3 minutes.
for _ in $(seq 1 36); do
  docker compose exec -T postgres sh -c 'pg_isready -q -U "$POSTGRES_USER"' 2>/dev/null && break
  sleep 5
done

docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$TMP"
TABLES=$(docker compose exec -T postgres pg_restore --list < "$TMP" | grep -c " TABLE " || true)
[ "$TABLES" -gt 0 ] || { echo "dump looks empty or unreadable" >&2; exit 1; }

gcloud storage cp --quiet "$TMP" "gs://$BUCKET/backups/caseloop-$STAMP.dump"
echo "$(date -u +%FT%TZ) backup ok: gs://$BUCKET/backups/caseloop-$STAMP.dump ($(du -h "$TMP" | cut -f1), $TABLES tables)"
