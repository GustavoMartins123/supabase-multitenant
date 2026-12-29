#!/usr/bin/env bash
umask 077

BACKUP_CORE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

backup_progress() {
  printf 'HOST_AGENT_PROGRESS=backup:%s\n' "$1"
}

backup_generate_jwt() {
  local payload="$1" secret="$2" header='{"alg":"HS256","typ":"JWT"}'
  local header_b64 payload_b64 signature
  header_b64=$(printf '%s' "$header" | openssl base64 -A | tr '+/' '-_' | tr -d '=')
  payload_b64=$(printf '%s' "$payload" | openssl base64 -A | tr '+/' '-_' | tr -d '=')
  signature=$(printf '%s' "$header_b64.$payload_b64" \
    | openssl dgst -binary -sha256 -hmac "$secret" \
    | openssl base64 -A | tr '+/' '-_' | tr -d '=')
  printf '%s' "$header_b64.$payload_b64.$signature"
}

backup_http_code() {
  local container="$1" method="$2" path="$3" token="$4" payload="${5:-}"
  local args=(exec "$container" curl -sS -o /dev/null -w '%{http_code}'
    -X "$method" "http://localhost:4000$path" -H "Authorization: Bearer $token")
  [[ -z "$payload" ]] || args+=(-H 'Content-Type: application/json' -d "$payload")
  docker "${args[@]}"
}

backup_accepted_code() {
  local code="$1"; shift
  local accepted
  for accepted in "$@"; do [[ "$code" == "$accepted" ]] && return 0; done
  return 1
}

backup_stop_project_containers() {
  local project="$1"
  local service name state
  for service in nginx rest auth meta; do
    name="supabase-$service-$project"
    state="$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null || true)"
    if [[ "$state" == "true" ]]; then
      docker stop "$name" >/dev/null
      echo "$name"
    fi
  done
}

backup_start_project_containers() {
  local project="$1" only="${2:-}"
  local service name health waited
  # Start nginx first and wait for it to become healthy because auth/rest
  # connect to the pooler through supabase-nginx-<project>:5432 on project-internal.
  for service in nginx meta auth rest; do
    name="supabase-$service-$project"
    if [[ -n "$only" ]] && ! grep -qx "$name" <<< "$only"; then
      continue
    fi
    docker inspect "$name" >/dev/null 2>&1 || continue
    docker start "$name" >/dev/null || return 1
    if [[ "$service" == "nginx" ]]; then
      waited=0
      while (( waited < 30 )); do
        health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$name" 2>/dev/null || true)"
        if [[ "$health" == "healthy" || "$health" == "none" ]]; then
          break
        fi
        sleep 1
        waited=$((waited + 1))
      done
    fi
  done
}

backup_decrypt_config_snapshot() {
  local archive_path="$1" dest_dir="${2:-}" expected_uuid="${3:-}" verify_flag="${4:-}"
  local args=(decrypt --archive "$archive_path")
  if [[ "$verify_flag" == "--verify-only" || "$dest_dir" == "--verify-only" ]]; then
    args+=(--verify-only)
  else
    [[ -n "$(printf '%s' "$dest_dir" | tr -d ' \t\r\n')" ]] \
      || { echo "backup_decrypt_config_snapshot: dest_dir vazio" >&2; return 1; }
    args+=(--dest "$dest_dir")
  fi
  if [[ -n "$expected_uuid" && "$expected_uuid" != "--verify-only" ]]; then
    args+=(--project-uuid "$expected_uuid")
  fi
  python3 "$BACKUP_CORE_DIR/backup_config_crypto.py" "${args[@]}"
}

backup_prune_safety_snapshots() {
  local tenant_backups_dir="$1" current_safety_id="${2:-}" expected_uuid="${3:-}"
  local keep_count="${RESTORE_SAFETY_RETENTION_COUNT:-3}"
  local max_age_days="${RESTORE_SAFETY_RETENTION_DAYS:-}"
  python3 - "$tenant_backups_dir" "$current_safety_id" "$expected_uuid" "$keep_count" "$max_age_days" <<'PY'
import json
import os
import pathlib
import re
import shutil
import sys
import time

backups_dir = pathlib.Path(sys.argv[1])
current_id = sys.argv[2].strip().lower()
expected_uuid = sys.argv[3].strip().lower()
keep_raw = sys.argv[4].strip() or "3"
days_raw = sys.argv[5].strip()

uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
if not re.fullmatch(r"[0-9]+", keep_raw):
    raise SystemExit(f"invalid RESTORE_SAFETY_RETENTION_COUNT: {keep_raw!r}")
keep_count = int(keep_raw)
max_age_seconds = None
if days_raw:
    if not re.fullmatch(r"[0-9]+", days_raw):
        raise SystemExit(f"invalid RESTORE_SAFETY_RETENTION_DAYS: {days_raw!r}")
    days = int(days_raw)
    if days > 0:
        max_age_seconds = days * 86400

if not backups_dir.is_dir() or backups_dir.is_symlink():
    raise SystemExit(0)

candidates = []
now = time.time()
for entry in backups_dir.iterdir():
    name = entry.name.lower()
    if entry.name != name or not uuid_re.fullmatch(name):
        continue
    if entry.is_symlink() or not entry.is_dir():
        continue
    if (backups_dir / f"{entry.name}.tmp").exists():
        continue
    manifest_path = entry / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        continue
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        continue
    if not isinstance(manifest, dict):
        continue
    is_safety = manifest.get("kind") == "safety" or manifest.get("is_safety_backup") is True
    if not is_safety:
        continue
    manifest_uuid = str(manifest.get("project_uuid", "")).strip().lower()
    if expected_uuid and manifest_uuid != expected_uuid:
        continue
    created_raw = manifest.get("created_at")
    try:
        created_ts = float(created_raw) if created_raw is not None else entry.stat().st_mtime
    except (TypeError, ValueError):
        created_ts = entry.stat().st_mtime
    candidates.append((created_ts, entry.stat().st_mtime_ns, name, entry))

candidates.sort(key=lambda item: (item[0], item[1], item[2]))
to_prune = {}

if keep_count > 0 and len(candidates) > keep_count:
    excess = len(candidates) - keep_count
    pruned_for_count = 0
    for created_ts, _, name, entry in candidates:
        if pruned_for_count >= excess:
            break
        if name == current_id:
            continue
        to_prune[name] = entry
        pruned_for_count += 1

if max_age_seconds is not None:
    for created_ts, _, name, entry in candidates:
        if name == current_id or name in to_prune:
            continue
        if (now - created_ts) > max_age_seconds:
            to_prune[name] = entry

for name in sorted(to_prune):
    target = to_prune[name]
    if target.is_symlink() or not target.is_dir():
        continue
    shutil.rmtree(target)
    print(f"SAFETY_SNAPSHOT_PRUNED {name}", file=sys.stderr)
PY
}

backup_capture() {
  local project="$1" dest_dir="$2" capture_config="${3:-${BACKUP_CAPTURE_CONFIG:-auto}}"
  local backup_kind="${BACKUP_KIND:-manual}"
  local db="_supabase_$project"
  local tmp_dir="${dest_dir}.tmp"
  local realtime_tables pg_version created_at storage_namespace
  local project_dir config_snapshot_included="false" config_snapshot_file=""
  local is_safety_backup="false"

  [[ "$backup_kind" == "manual" || "$backup_kind" == "safety" ]] \
    || { echo "BACKUP_KIND invalido: $backup_kind" >&2; return 1; }
  if [[ "$backup_kind" == "safety" ]]; then
    is_safety_backup="true"
  fi

  project_dir="$PROJECT_ROOT/projects/$project"
  local should_capture_config=0
  case "$capture_config" in
    1|true|yes)
      should_capture_config=1
      ;;
    0|false|no)
      should_capture_config=0
      ;;
    auto)
      if [[ -e "$project_dir/.env" || -L "$project_dir/.env" || -f "$project_dir/docker-compose.yml" ]]; then
        should_capture_config=1
      fi
      ;;
    *)
      echo "Modo de captura de configuracao invalido: $capture_config" >&2
      return 1
      ;;
  esac

  if [[ "$should_capture_config" -eq 1 && -z "${PROJECT_SECRETS_MASTER_KEY:-}" ]]; then
    echo "PROJECT_SECRETS_MASTER_KEY ausente para snapshot criptografado de configuracao" >&2
    return 1
  fi

  rm -rf "$tmp_dir"
  mkdir -p "$tmp_dir"

  backup_progress database_started
  docker exec supabase-db pg_dump -U supabase_admin -d "$db" \
    --exclude-schema=realtime --exclude-schema=studio_storage_guard \
    --exclude-schema=studio_vector_fdw_guard \
    | python3 "$BACKUP_CORE_DIR/pg_dump_filter.py" sql \
    | gzip > "$tmp_dir/db.sql.gz"
  backup_progress database_dumped
  docker exec supabase-db pg_dump -U supabase_admin -d "$db" \
    --schema=realtime --schema-only | gzip > "$tmp_dir/realtime-structure.sql.gz"
  docker exec supabase-db pg_dump -U supabase_admin -d "$db" --data-only \
    -t 'realtime.schema_migrations' | gzip > "$tmp_dir/realtime-migrations.sql.gz"
  backup_progress realtime_dumped

  realtime_tables=$(docker exec supabase-db psql -U supabase_admin -d "$db" -tAc \
    "SELECT string_agg(format('%I.%I', schemaname, tablename), ',') FROM pg_publication_tables WHERE pubname = 'supabase_realtime';")
  pg_version=$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SHOW server_version;" | tr -d '[:space:]')
  created_at=$(date +%s)

  backup_progress storage_started
  storage_namespace="$(storage_assert_namespace_target "$PROJECT_UUID")"
  [[ -d "$storage_namespace" ]] \
    || { echo "Namespace Storage do tenant ausente" >&2; return 1; }
  storage_validate_file_tree "$storage_namespace" "namespace do backup" \
    || return 1
  (cd "$storage_namespace" && tar --xattrs --xattrs-include='user.supabase.*' --no-acls --numeric-owner -cpf - .) \
    | gzip > "$tmp_dir/storage.tar.gz"
  storage_validate_namespace_archive "$tmp_dir/storage.tar.gz"
  backup_progress storage_archived

  local functions_studio_dir functions_studio_included="false"
  functions_studio_dir="$PROJECT_ROOT/.functions-studio/$PROJECT_UUID"
  if [[ -L "$functions_studio_dir" ]]; then
    echo "Diretorio .functions-studio do tenant e symlink" >&2
    return 1
  fi
  if [[ -d "$functions_studio_dir" ]]; then
    if [[ -n "$(find "$functions_studio_dir" \( -type l -o \( ! -type d -a ! -type f \) \))" ]]; then
      echo "Arvore .functions-studio contem entradas inseguras" >&2
      return 1
    fi
    (cd "$functions_studio_dir" && tar --no-acls --numeric-owner -cpf - .) \
      | gzip > "$tmp_dir/functions-studio.tar.gz"
    functions_studio_included="true"
  fi

  if [[ "$should_capture_config" -eq 1 ]]; then
    if ! python3 "$BACKUP_CORE_DIR/backup_config_crypto.py" capture \
      --project-dir "$project_dir" \
      --output "$tmp_dir/config-snapshot.enc" \
      --project-uuid "$PROJECT_UUID" \
      --project-ref "$project" >/dev/null; then
      rm -rf "$tmp_dir"
      return 1
    fi
    chmod 0600 "$tmp_dir/config-snapshot.enc"
    config_snapshot_included="true"
    config_snapshot_file="config-snapshot.enc"
  fi

  jq -n \
    --arg uuid "$PROJECT_UUID" \
    --arg ref "$project" \
    --arg pg "$pg_version" \
    --arg tables "${realtime_tables:-}" \
    --arg kind "$backup_kind" \
    --arg config_file "$config_snapshot_file" \
    --argjson created "$created_at" \
    --argjson is_safety_backup "$is_safety_backup" \
    --argjson functions_studio_included "$functions_studio_included" \
    --argjson config_snapshot_included "$config_snapshot_included" \
    '{format: 2, project_uuid: $uuid, storage_tenant_id: $uuid, storage_layout: "tenant-namespace", project_ref: $ref, pg_version: $pg, realtime_tables: $tables, created_at: $created, kind: $kind, is_safety_backup: $is_safety_backup, functions_studio_included: $functions_studio_included, config_snapshot_included: $config_snapshot_included} + (if $config_file != "" then {config_snapshot_file: $config_file} else {} end)' \
    > "$tmp_dir/manifest.json"

  mv "$tmp_dir" "$dest_dir"
  backup_progress backup_published
}
