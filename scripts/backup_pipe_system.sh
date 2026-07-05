#!/usr/bin/env bash
set -euo pipefail

DB_PATH="/opt/pipe-system/data/pipe_system.db"
BACKUP_DIR="/opt/pipe-system/backups"
STAMP="$(date +%F-%H%M%S)"
DEST="$BACKUP_DIR/pipe_system-$STAMP.db"
TMP_DEST="$DEST.tmp"

if [[ ! -r "$DB_PATH" ]]; then
  echo "Database is not readable: $DB_PATH" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"
CHECK_RESULT="$(sqlite3 "$DB_PATH" "PRAGMA quick_check;")"
if [[ "$CHECK_RESULT" != "ok" ]]; then
  echo "SQLite integrity check failed: $CHECK_RESULT" >&2
  exit 1
fi
sqlite3 "$DB_PATH" ".backup '$TMP_DEST'"
mv "$TMP_DEST" "$DEST"
chmod 600 "$DEST"

# Keep the most recent 14 backups.
ls -1t "$BACKUP_DIR"/pipe_system-*.db | tail -n +15 | xargs -r rm -f
