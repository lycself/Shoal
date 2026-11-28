#!/usr/bin/env bash
# Nightly backup of the Shoal server (docs/server-deployment.md §6). Cron as user shoal:
#   15 3 * * * /srv/shoal/Shoal/deploy/backup.sh /mnt/backup/shoal
# Keeps the database (online .backup) and every user's projects without result files (they can be recomputed).
set -euo pipefail
DEST=${1:-/srv/shoal/backup}
WS=${SHOAL_WORKSPACE:-/srv/shoal/workspace}
STAMP=$(date +%Y%m%d)
mkdir -p "$DEST/db"
sqlite3 "$WS/shoal.db" ".backup '$DEST/db/shoal-$STAMP.db'"
find "$DEST/db" -name 'shoal-*.db' -mtime +14 -delete
rsync -a --delete --exclude 'result.nc' --exclude 'restart.nc' --exclude '*.nc.tmp' "$WS/users/" "$DEST/users/"
echo "backup done: $DEST"
