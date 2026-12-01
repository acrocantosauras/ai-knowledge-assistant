# Shared by backup.sh, restore.sh and rollback.sh. Source it; do not run it.
#
# ENV_FILE (default .env.production) is passed to Docker Compose when it exists.
# If it does not exist, the settings must already be in the environment (CI).
# COMPOSE_PROJECT_NAME, if set, selects the compose project as usual.

ENV_FILE="${ENV_FILE:-.env.production}"

die() {
  echo "ERROR: $*" >&2
  exit 1
}

compose() {
  local args=(-f docker-compose.yml -f docker-compose.prod.yml)
  if [ -f "$ENV_FILE" ]; then
    args=(--env-file "$ENV_FILE" "${args[@]}")
  elif [ -z "${POSTGRES_PASSWORD:-}" ]; then
    die "settings file '$ENV_FILE' not found"
  fi
  docker compose "${args[@]}" "$@"
}

# Run a shell command inside the postgres container. $1 may use the container's
# $POSTGRES_USER and $POSTGRES_DB; further arguments become $1, $2, ... there.
in_postgres() {
  local script="$1"
  shift
  compose exec -T postgres sh -c "$script" sh "$@"
}

# confirm VARIABLE WORD: continue only if VARIABLE=yes or WORD is typed.
confirm() {
  local variable="$1" word="$2" answer=""
  [ "${!variable:-}" = "yes" ] && return 0
  [ -t 0 ] || die "not confirmed (run interactively, or set $variable=yes)"
  read -r -p "Type '$word' to continue: " answer
  [ "$answer" = "$word" ] || die "not confirmed; nothing was changed"
}
