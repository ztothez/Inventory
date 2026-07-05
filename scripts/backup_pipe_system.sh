#!/usr/bin/env bash
set -euo pipefail

DB_PATH="/opt/pipe-system/data/pipe_system.db"
BACKUP_DIR="/opt/pipe-system/backups"
STAMP="$(date +%F-%H%M%S)"
DEST="$BACKUP_DIR/pipe_system-$STAMP.db"

mkdir -p "$BACKUP_DIR"
sqlite3 "$DB_PATH" ".backup '$DEST'"
chmod 600 "$DEST"

# Keep the most recent 14 backups.
ls -1t "$BACKUP_DIR"/pipe_system-*.db | tail -n +15 | xargs -r rm -f
