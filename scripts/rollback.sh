#!/usr/bin/env bash
# Roll the deployment back to an earlier release tag.
#
# Usage: bash scripts/rollback.sh <tag> [env-file]
#
# Older code cannot start on a database that newer migrations have changed, so
# this first downgrades the database USING THE CURRENT VERSION (which knows how
# to undo its own migrations). A downgrade removes whatever those migrations
# added, including the data in new tables or columns. A backup is taken first.
set -euo pipefail

# Everything is inside main() so that bash has read the whole script before
# `git switch` replaces the files on disk.
main() {
  local tag="${1:?usage: bash scripts/rollback.sh <tag> [env-file]}"
  cd "$(dirname "${BASH_SOURCE[0]}")/.."
  [ $# -ge 2 ] && ENV_FILE="$2"
  # shellcheck source=scripts/lib-compose.sh
  . scripts/lib-compose.sh

  git rev-parse -q --verify "refs/tags/$tag" >/dev/null || die "no such tag: $tag"
  [ -z "$(git status --porcelain --untracked-files=no)" ] ||
    die "tracked files have uncommitted changes; nothing was changed"
  local came_from
  came_from="$(git symbolic-ref -q --short HEAD || git rev-parse --short HEAD)"

  # The tag's schema version: the one revision that nothing else builds on.
  local files revisions parents target
  files="$(git ls-tree -r --name-only "refs/tags/$tag" -- alembic/versions | grep '\.py$')" ||
    die "tag $tag has no migrations"
  revisions="$(for f in $files; do git show "refs/tags/$tag:$f" |
    sed -nE "s/^revision[^=]*=[[:space:]]*[\"']([^\"']+)[\"'].*/\1/p"; done | sort -u)"
  parents="$(for f in $files; do git show "refs/tags/$tag:$f" |
    sed -nE "s/^down_revision[^=]*=[[:space:]]*[\"']([^\"']+)[\"'].*/\1/p"; done | sort -u)"
  target="$(comm -23 <(echo "$revisions") <(echo "$parents"))"
  [ "$(echo "$target" | grep -c .)" = 1 ] ||
    die "could not find a single schema version in tag $tag"

  local current
  current="$(in_postgres 'psql -tA -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select version_num from alembic_version"')" ||
    die "cannot read the database version (is postgres running?)"

  echo "Roll back from '$came_from' to tag '$tag'."
  if [ "$current" = "$target" ]; then
    echo "The database version ($current) already matches; no data change."
  else
    echo "The database will be DOWNGRADED from $current to $target."
    echo "Data stored in anything those newer migrations added will be removed."
  fi
  confirm CONFIRM_ROLLBACK "$tag"

  echo "--- backup"
  bash scripts/backup.sh "$ENV_FILE"

  if [ "$current" != "$target" ]; then
    echo "--- downgrading the database with the current version"
    compose stop api
    if ! compose run --rm --no-deps migrate alembic downgrade "$target"; then
      compose up -d --no-deps --wait api || true
      die "downgrade failed; still on '$came_from'"
    fi
  fi

  echo "--- starting version $tag"
  git -c advice.detachedHead=false switch --detach "refs/tags/$tag"
  compose up -d --build --wait --remove-orphans || die \
    "version $tag did not start. To go forward again:
  git switch $came_from
  docker compose --env-file $ENV_FILE -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait"

  echo
  echo "Rolled back to $tag. Run the smoke test now."
  echo "To go forward again: git switch $came_from, then rebuild with 'up -d --build'."
}

main "$@"
exit
