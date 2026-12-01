#!/usr/bin/env bash
# Back up the production database to ./backups/. Never deletes earlier backups.
#
# Usage: bash scripts/backup.sh [env-file]        (default: .env.production)
#
# The file contains all users' documents and chats: keep it private, and copy
# it somewhere OFF this server. It does not contain your env file; store that
# separately and securely.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ $# -ge 1 ] && ENV_FILE="$1"
# shellcheck source=scripts/lib-compose.sh
. scripts/lib-compose.sh

umask 077 # backups are readable by their owner only
mkdir -p backups
OUT="backups/aika-$(date -u +%Y%m%d-%H%M%SZ)-$$.dump"
PARTIAL="$OUT.partial"
trap 'rm -f "$PARTIAL"' EXIT # never leave something that looks like a backup

in_postgres 'pg_dump --format=custom -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  >"$PARTIAL" || die "pg_dump failed; no backup was written"

# Read the whole archive back: this catches empty and truncated files.
in_postgres 'pg_restore --file=/dev/null' <"$PARTIAL" ||
  die "the dump could not be read back; no backup was written"

mv "$PARTIAL" "$OUT"
echo "Backup written and verified readable: $OUT ($(wc -c <"$OUT") bytes)"
