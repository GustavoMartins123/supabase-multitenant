#!/usr/bin/env bash
set -euo pipefail
umask 077

WAL_ARCHIVE_DIR="${POSTGRES_WAL_ARCHIVE_DIR:-/var/lib/postgresql/wal-archive}"
WAL_RETENTION_HOURS="${POSTGRES_WAL_ARCHIVE_RETENTION_HOURS:-168}"
WAL_NAME_RE='^[0-9A-Fa-f]{8,24}(\.[0-9A-Fa-f]{8}\.backup|\.history|\.partial)?$'
WAL_SEGMENT_RE='^[0-9A-Fa-f]{24}(\.partial)?$'

die() {
  echo "archive-wal.sh: $*" >&2
  exit 1
}

validate_archive_dir() {
  local dir="$1"
  [[ -n "$dir" ]] || die "archive directory must not be empty"
  [[ "$dir" == /* ]] || die "archive directory must be absolute: $dir"
  [[ "$dir" != "/" ]] || die "archive directory must not be root: $dir"
  [[ "$dir" != *".."* ]] || die "archive directory must not contain '..': $dir"
  [[ ! -L "$dir" ]] || die "archive directory must not be a symlink: $dir"
}

validate_wal_name() {
  local name="$1"
  [[ -n "$name" ]] || die "WAL filename must not be empty"
  [[ "$name" != *"/"* && "$name" != *"\\"* && "$name" != *".."* ]] \
    || die "path traversal rejected in WAL filename: $name"
  [[ "$name" =~ $WAL_NAME_RE ]] || die "invalid WAL filename: $name"
}

validate_retention_hours() {
  local hours="$1"
  [[ "$hours" =~ ^[0-9]+$ ]] || die "invalid retention hours: $hours"
}

fsync_path() {
  local target="$1"
  if command -v sync >/dev/null 2>&1; then
    sync "$target" 2>/dev/null || sync
  fi
}

prune_wal_archive() {
  local dir="$1" hours="$2"
  validate_archive_dir "$dir"
  validate_retention_hours "$hours"
  if [[ "$hours" == "0" ]]; then
    echo "WAL_PRUNED=0"
    return 0
  fi
  [[ -d "$dir" ]] || { echo "WAL_PRUNED=0"; return 0; }
  local cutoff_minutes=$((hours * 60))
  local pruned=0 entry base
  while IFS= read -r -d '' entry; do
    base="$(basename -- "$entry")"
    [[ "$base" =~ $WAL_SEGMENT_RE ]] || continue
    rm -f -- "$entry"
    pruned=$((pruned + 1))
  done < <(find "$dir" -maxdepth 1 -type f ! -name '.*' -mmin "+${cutoff_minutes}" -print0)
  echo "WAL_PRUNED=${pruned}"
}

if [[ "${1:-}" == "--prune" ]]; then
  hours="${2:-$WAL_RETENTION_HOURS}"
  prune_wal_archive "$WAL_ARCHIVE_DIR" "$hours"
  exit 0
fi

SRC_PATH="${1:-}"
WAL_NAME="${2:-}"
[[ -n "$SRC_PATH" && -n "$WAL_NAME" ]] \
  || die "usage: $0 <source_path> <wal_filename> | --prune [retention_hours]"

validate_archive_dir "$WAL_ARCHIVE_DIR"
validate_wal_name "$WAL_NAME"
validate_retention_hours "$WAL_RETENTION_HOURS"

[[ ! -L "$SRC_PATH" ]] || die "source WAL path must not be a symlink: $SRC_PATH"
[[ -f "$SRC_PATH" && -r "$SRC_PATH" ]] || die "source WAL file is missing or unreadable: $SRC_PATH"

mkdir -p "$WAL_ARCHIVE_DIR"
validate_archive_dir "$WAL_ARCHIVE_DIR"
[[ -d "$WAL_ARCHIVE_DIR" ]] || die "archive directory is not a directory: $WAL_ARCHIVE_DIR"

DEST_PATH="${WAL_ARCHIVE_DIR}/${WAL_NAME}"
if [[ -e "$DEST_PATH" || -L "$DEST_PATH" ]]; then
  [[ ! -L "$DEST_PATH" && -f "$DEST_PATH" ]] \
    || die "existing archive target is not a regular file: $DEST_PATH"
  if cmp -s -- "$SRC_PATH" "$DEST_PATH"; then
    exit 0
  fi
  die "refusing to overwrite divergent archived WAL segment: $WAL_NAME"
fi

TMP_FILE="$(mktemp "${WAL_ARCHIVE_DIR}/.${WAL_NAME}.tmp.XXXXXX")"
trap 'rm -f -- "$TMP_FILE"' EXIT

cp -- "$SRC_PATH" "$TMP_FILE"
chmod 0600 "$TMP_FILE"
fsync_path "$TMP_FILE"

if ln -- "$TMP_FILE" "$DEST_PATH" 2>/dev/null; then
  rm -f -- "$TMP_FILE"
elif [[ -e "$DEST_PATH" || -L "$DEST_PATH" ]]; then
  [[ ! -L "$DEST_PATH" && -f "$DEST_PATH" ]] \
    || die "existing archive target is not a regular file: $DEST_PATH"
  if cmp -s -- "$SRC_PATH" "$DEST_PATH"; then
    exit 0
  fi
  die "refusing to overwrite divergent archived WAL segment: $WAL_NAME"
else
  if mv -n -- "$TMP_FILE" "$DEST_PATH" 2>/dev/null && [[ ! -L "$DEST_PATH" && -f "$DEST_PATH" ]] && cmp -s -- "$SRC_PATH" "$DEST_PATH"; then
    :
  elif [[ -e "$DEST_PATH" || -L "$DEST_PATH" ]]; then
    [[ ! -L "$DEST_PATH" && -f "$DEST_PATH" ]] \
      || die "existing archive target is not a regular file: $DEST_PATH"
    if cmp -s -- "$SRC_PATH" "$DEST_PATH"; then
      exit 0
    fi
    die "refusing to overwrite divergent archived WAL segment: $WAL_NAME"
  else
    die "failed to atomically publish WAL segment: $WAL_NAME"
  fi
fi

fsync_path "$WAL_ARCHIVE_DIR"
trap - EXIT

if [[ "$WAL_RETENTION_HOURS" -gt 0 ]]; then
  prune_wal_archive "$WAL_ARCHIVE_DIR" "$WAL_RETENTION_HOURS" >/dev/null
fi
