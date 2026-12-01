#!/usr/bin/env bash
# Restore a backup made by backup.sh. Works on a running or brand-new stack.
#
# Usage: bash scripts/restore.sh <backup.dump> [env-file]
#
# Nothing is deleted:
#   1. The backup is loaded into a NEW database, in one transaction. If that
#      fails, the script stops and the live database is untouched.
#   2. The API is stopped, and the two databases swap names. The old one is
#      kept as <name>_before_<timestamp>.
#   3. Migrations run and the API starts. If either fails, the old database is
#      swapped back.
# Everything saved after the backup was taken will be missing afterwards.
set -euo pipefail
BACKUP="${1:?usage: bash scripts/restore.sh <backup.dump> [env-file]}"
[ -f "$BACKUP" ] || {
  echo "ERROR: no such file: $BACKUP" >&2
  exit 1
}
BACKUP="$(cd "$(dirname "$BACKUP")" && pwd)/$(basename "$BACKUP")"
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ $# -ge 2 ] && ENV_FILE="$2"
# shellcheck source=scripts/lib-compose.sh
. scripts/lib-compose.sh

STAMP="$(date -u +%Y%m%d%H%M%S)"
DB="$(in_postgres 'printf %s "$POSTGRES_DB"')" ||
  die "cannot reach the postgres container (is it running?)"
NEW="${DB}_restore_${STAMP}"
OLD="${DB}_before_${STAMP}"

in_postgres 'pg_restore --file=/dev/null' <"$BACKUP" ||
  die "'$BACKUP' is not a complete backup; nothing was changed"

echo "This replaces the data in database '$DB' with: $BACKUP"
echo "The current data will be kept as '$OLD'."
confirm CONFIRM_RESTORE "$DB"

sql() { # run SQL against the maintenance database
  in_postgres 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "$1"' "$1"
}

rename_db() { # $1 -> $2, after closing connections to $1
  sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity
       WHERE datname = '$1' AND pid <> pg_backend_pid()" >/dev/null
  sql "ALTER DATABASE \"$1\" RENAME TO \"$2\""
}

echo "--- loading the backup into '$NEW'"
sql "CREATE DATABASE \"$NEW\""
if ! in_postgres \
  'pg_restore --exit-on-error --single-transaction --no-owner -U "$POSTGRES_USER" -d "$1"' \
  "$NEW" <"$BACKUP"; then
  sql "DROP DATABASE \"$NEW\"" # created above, by this run
  die "restore failed; the live database '$DB' was not touched"
fi
in_postgres \
  'psql -tA -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1" -c "select version_num from alembic_version" | grep -q .' \
  "$NEW" || {
  sql "DROP DATABASE \"$NEW\""
  die "the backup has no schema version; the live database was not touched"
}

echo "--- swapping databases (the app is unavailable for a moment)"
compose stop api
rename_db "$DB" "$OLD"
rename_db "$NEW" "$DB"

swap_back() {
  echo "--- swapping the previous database back" >&2
  compose stop api >&2 || true
  rename_db "$DB" "$NEW"
  rename_db "$OLD" "$DB"
  compose up -d --no-deps --wait api >&2 || true
  die "$1. The previous data is live again; the restored copy is '$NEW'."
}

compose run --rm --no-deps migrate || swap_back "migrations failed on the restored data"
compose up -d --no-deps --wait api || swap_back "the API did not become healthy"

echo
echo "Restore complete. Sign in and check your data."
echo "The previous database is kept as '$OLD'. Delete it yourself once satisfied."
