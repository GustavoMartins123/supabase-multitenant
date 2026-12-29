#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVER_ROOT="${SERVER_ROOT:-$(dirname "$SCRIPT_DIR")}"
ENV_FILE="${WAL_ENV_FILE:-$SERVER_ROOT/.env}"
DB_CONTAINER="${WAL_DB_CONTAINER:-supabase-db}"
WAL_ARCHIVE_DIR="${POSTGRES_WAL_ARCHIVE_DIR:-/var/lib/postgresql/wal-archive}"
WAL_ARCHIVE_SCRIPT="${WAL_ARCHIVE_SCRIPT:-$SERVER_ROOT/volumes/db/archive-wal.sh}"

die() {
  echo "wal_archiving.sh: $*" >&2
  return 1
}

read_env_key() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  awk -F= -v k="$key" '$1 == k { val = substr($0, length(k) + 2) } END { print val }' "$file"
}

set_env_key_atomic() {
  local file="$1" key="$2" value="$3"
  [[ -f "$file" && ! -L "$file" ]] || die "env file missing or symlink: $file"
  local tmp
  tmp="$(mktemp "${file}.tmp.XXXXXX")"
  trap 'rm -f -- "$tmp"' RETURN
  python3 - "$file" "$tmp" "$key" "$value" <<'PY'
import os, pathlib, sys
src_path, tmp_path, key, value = sys.argv[1:5]
if any(ch in value for ch in ("\r", "\n")):
    raise SystemExit("env value must be single-line")
src = pathlib.Path(src_path)
lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
updated = False
out = []
prefix = f"{key}="
for line in lines:
    if line.startswith(prefix):
        out.append(f"{key}={value}\n")
        updated = True
    else:
        out.append(line)
if not updated:
    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append(f"{key}={value}\n")
with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
    handle.writelines(out)
    handle.flush()
    os.fsync(handle.fileno())
os.chmod(tmp_path, 0o600)
PY
  mv -- "$tmp" "$file"
  chmod 0600 "$file"
  trap - RETURN
}

wal_archiving_enable() {
  local retention_hours="${1:-}"
  set_env_key_atomic "$ENV_FILE" "POSTGRES_ARCHIVE_MODE" "on"
  if [[ -n "$retention_hours" ]]; then
    [[ "$retention_hours" =~ ^[0-9]+$ ]] || die "invalid retention hours: $retention_hours"
    set_env_key_atomic "$ENV_FILE" "POSTGRES_WAL_ARCHIVE_RETENTION_HOURS" "$retention_hours"
  fi
  echo "POSTGRES_ARCHIVE_MODE=on saved in $ENV_FILE"
  echo "Apply with: docker compose -f \"$SERVER_ROOT/docker-compose.yml\" --env-file \"$ENV_FILE\" up -d db"
}

wal_archiving_disable() {
  set_env_key_atomic "$ENV_FILE" "POSTGRES_ARCHIVE_MODE" "off"
  echo "POSTGRES_ARCHIVE_MODE=off saved in $ENV_FILE"
  echo "Apply with: docker compose -f \"$SERVER_ROOT/docker-compose.yml\" --env-file \"$ENV_FILE\" up -d db"
}

wal_archiving_status() {
  local mode retention
  mode="$(read_env_key "$ENV_FILE" "POSTGRES_ARCHIVE_MODE")"
  retention="$(read_env_key "$ENV_FILE" "POSTGRES_WAL_ARCHIVE_RETENTION_HOURS")"
  echo "env_archive_mode=${mode:-off}"
  echo "env_retention_hours=${retention:-168}"
  if command -v docker >/dev/null 2>&1 && docker inspect "$DB_CONTAINER" >/dev/null 2>&1; then
    docker exec "$DB_CONTAINER" psql -U "${POSTGRES_USER:-supabase_admin}" \
      -d "${POSTGRES_DB:-postgres}" -Atc \
      "SELECT 'db_archive_mode=' || current_setting('archive_mode');
       SELECT 'db_archive_command=' || current_setting('archive_command');
       SELECT 'archived_count=' || archived_count || ' failed_count=' || failed_count ||
              ' last_archived_wal=' || COALESCE(last_archived_wal, '') ||
              ' last_failed_wal=' || COALESCE(last_failed_wal, '')
         FROM pg_stat_archiver;"
  fi
}

wal_archiving_verify() {
  command -v docker >/dev/null 2>&1 || die "docker not available"
  docker inspect "$DB_CONTAINER" >/dev/null 2>&1 || die "container $DB_CONTAINER not found"
  docker exec "$DB_CONTAINER" test -x /usr/local/bin/archive-wal.sh \
    || die "/usr/local/bin/archive-wal.sh is not executable in $DB_CONTAINER"
  docker exec -u postgres "$DB_CONTAINER" test -d "$WAL_ARCHIVE_DIR" \
    || die "$WAL_ARCHIVE_DIR is missing in $DB_CONTAINER"
  docker exec -u postgres "$DB_CONTAINER" test -w "$WAL_ARCHIVE_DIR" \
    || die "$WAL_ARCHIVE_DIR is not writable by postgres in $DB_CONTAINER"
  local failed_count
  failed_count="$(docker exec "$DB_CONTAINER" psql -U "${POSTGRES_USER:-supabase_admin}" \
    -d "${POSTGRES_DB:-postgres}" -Atc "SELECT failed_count FROM pg_stat_archiver;" | tr -d '[:space:]')"
  wal_archiving_status
  if [[ -n "$failed_count" && "$failed_count" != "0" ]]; then
    die "pg_stat_archiver reports failed_count=$failed_count"
  fi
  echo "WAL_ARCHIVING_VERIFY=ok"
}

wal_archiving_prune() {
  local hours="${1:-$(read_env_key "$ENV_FILE" "POSTGRES_WAL_ARCHIVE_RETENTION_HOURS")}"
  hours="${hours:-168}"
  [[ "$hours" =~ ^[0-9]+$ ]] || die "invalid retention hours: $hours"
  if [[ "${WAL_PRUNE_LOCAL:-0}" == "1" ]]; then
    POSTGRES_WAL_ARCHIVE_DIR="$WAL_ARCHIVE_DIR" "$WAL_ARCHIVE_SCRIPT" --prune "$hours"
  else
    command -v docker >/dev/null 2>&1 || die "docker not available"
    docker exec -u postgres "$DB_CONTAINER" /usr/local/bin/archive-wal.sh --prune "$hours"
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  action="${1:-status}"
  shift || true
  case "$action" in
    enable) wal_archiving_enable "$@" ;;
    disable) wal_archiving_disable ;;
    status) wal_archiving_status ;;
    verify) wal_archiving_verify ;;
    prune) wal_archiving_prune "$@" ;;
    *) die "usage: $0 {enable [retention_hours]|disable|status|verify|prune [retention_hours]}" ;;
  esac
fi
