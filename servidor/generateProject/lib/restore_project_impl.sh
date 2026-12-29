#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

die() { echo "❌  $*" >&2; return 1; }
say() { echo "ℹ️  $*"; }
ok() { echo "✅ $*"; }

PROJECT="${1:-}"
BACKUP_ID="${2:-}"
SAFETY_BACKUP_ID="${3:-}"
[[ -n "$PROJECT" && -n "$BACKUP_ID" && -n "$SAFETY_BACKUP_ID" ]] \
  || die "Uso: $0 <project> <backup_id> <safety_backup_id>"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib/functions_config.sh"
PROJECTS_ROOT="$PROJECT_ROOT/projects"
BACKUPS_ROOT="$PROJECT_ROOT/backups"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib/backup_core.sh"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib/vector_lifecycle.sh"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib/realtime_slots.sh"
source "$SCRIPT_DIR/lib/tenant_reader_role.sh"
source "$SCRIPT_DIR/lib/tenant_meta_role.sh"
source "$SCRIPT_DIR/lib/tenant_service_roles.sh"
source "$SCRIPT_DIR/lib/project_public_ref.sh"
source "$SCRIPT_DIR/lib/protected_databases.sh"

NAME_RE='^[a-z_][a-z0-9_]{2,39}$'
UUID_RE='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
PROJECT="$(echo "$PROJECT" | tr '[:upper:]' '[:lower:]')"
BACKUP_ID="$(echo "$BACKUP_ID" | tr '[:upper:]' '[:lower:]')"
SAFETY_BACKUP_ID="$(echo "$SAFETY_BACKUP_ID" | tr '[:upper:]' '[:lower:]')"
[[ "$PROJECT" =~ $NAME_RE ]] || die "Projeto invalido"
[[ "$BACKUP_ID" =~ $UUID_RE ]] || die "backup_id invalido"
[[ "$SAFETY_BACKUP_ID" =~ $UUID_RE ]] || die "safety_backup_id invalido"
[[ "$BACKUP_ID" != "$SAFETY_BACKUP_ID" ]] || die "Ids de backup identicos"

for command in docker jq openssl python3 tar gzip; do
  command -v "$command" >/dev/null || die "Comando obrigatorio ausente: $command"
done

functions_config_lock "$PROJECT"
PROJECT_DIR="$PROJECTS_ROOT/$PROJECT"
DB="_supabase_$PROJECT"
PRERESTORE_DB="${DB}_prerestore"
protected_database_assert_droppable "$DB" \
  || die "Projeto aponta para um banco interno da plataforma"
[[ -d "$PROJECT_DIR" ]] || die "Projeto nao encontrado: $PROJECT_DIR"
[[ -f "$PROJECT_ROOT/.env" ]] || die "Arquivo $PROJECT_ROOT/.env ausente"
[[ -f "$PROJECT_DIR/.env" ]] || die "Arquivo .env do projeto ausente"

set -a
source "$PROJECT_ROOT/.env"
set +a
SERVER_PROJECT_SECRETS_MASTER_KEY="${PROJECT_SECRETS_MASTER_KEY:-}"
SERVER_PROJECT_SECRETS_PREVIOUS_MASTER_KEYS="${PROJECT_SECRETS_PREVIOUS_MASTER_KEYS:-}"
SERVER_RESTORE_SAFETY_RETENTION_COUNT="${RESTORE_SAFETY_RETENTION_COUNT:-3}"
SERVER_RESTORE_SAFETY_RETENTION_DAYS="${RESTORE_SAFETY_RETENTION_DAYS:-}"
set -a
source "$PROJECT_DIR/.env"
set +a
# The project env defines PROJECT_ROOT for Compose's host bind mounts. It is
# not the server root used by lifecycle locks and tenant SQL provisioning.
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
PROJECT_SECRETS_MASTER_KEY="$SERVER_PROJECT_SECRETS_MASTER_KEY"
PROJECT_SECRETS_PREVIOUS_MASTER_KEYS="$SERVER_PROJECT_SECRETS_PREVIOUS_MASTER_KEYS"
RESTORE_SAFETY_RETENTION_COUNT="$SERVER_RESTORE_SAFETY_RETENTION_COUNT"
RESTORE_SAFETY_RETENTION_DAYS="$SERVER_RESTORE_SAFETY_RETENTION_DAYS"
unset SERVER_PROJECT_SECRETS_MASTER_KEY SERVER_PROJECT_SECRETS_PREVIOUS_MASTER_KEYS \
  SERVER_RESTORE_SAFETY_RETENTION_COUNT SERVER_RESTORE_SAFETY_RETENTION_DAYS
export PROJECT_SECRETS_MASTER_KEY PROJECT_SECRETS_PREVIOUS_MASTER_KEYS \
  RESTORE_SAFETY_RETENTION_COUNT RESTORE_SAFETY_RETENTION_DAYS
for variable in JWT_SECRET PROJECT_UUID ANON_KEY_PROJETO SERVICE_ROLE_KEY_PROJETO \
  S3_PROTOCOL_CREDENTIAL_ID S3_PROTOCOL_ACCESS_KEY_ID \
  S3_PROTOCOL_ACCESS_KEY_SECRET S3_PROTOCOL_ENABLED VECTOR_BUCKETS_ENABLED \
  PROJECT_SECRETS_MASTER_KEY; do
  [[ -n "${!variable:-}" ]] || die "$variable ausente"
done
PROJECT_UUID="$(echo "$PROJECT_UUID" | tr '[:upper:]' '[:lower:]')"
PROJECT_PUBLIC_REF="$(project_public_ref_read "$PROJECT_DIR/.env")" \
  || die "Referencia publica ausente ou invalida"
project_public_ref_assert "$PROJECT" "$PROJECT_UUID" "$PROJECT_PUBLIC_REF" \
  || die "Referencia publica diverge do control plane"
[[ "$PROJECT_UUID" =~ $UUID_RE ]] || die "PROJECT_UUID invalido"
EXPECTED_AUTH_DB_USER="$(tenant_auth_role_name "$PROJECT_UUID")" || die "PROJECT_UUID invalido"
EXPECTED_POSTGREST_DB_USER="$(tenant_rest_role_name "$PROJECT_UUID")" || die "PROJECT_UUID invalido"
[[ "${AUTH_DB_USER:-}" == "$EXPECTED_AUTH_DB_USER" ]] \
  || die "AUTH_DB_USER ausente ou divergente no .env do projeto; execute tools/sync_existing_projects_security.py --apply"
[[ "${POSTGREST_DB_USER:-}" == "$EXPECTED_POSTGREST_DB_USER" ]] \
  || die "POSTGREST_DB_USER ausente ou divergente no .env do projeto; execute tools/sync_existing_projects_security.py --apply"
validate_tenant_service_password "${AUTH_DB_PASSWORD:-}" \
  || die "AUTH_DB_PASSWORD ausente ou invalida no .env do projeto"
validate_tenant_service_password "${POSTGREST_DB_PASSWORD:-}" \
  || die "POSTGREST_DB_PASSWORD ausente ou invalida no .env do projeto"
[[ "$AUTH_DB_PASSWORD" != "$POSTGREST_DB_PASSWORD" ]] \
  || die "AUTH_DB_PASSWORD e POSTGREST_DB_PASSWORD nao podem ser identicas"
export PROJECT_UUID SERVICE_ROLE_KEY_PROJETO S3_PROTOCOL_CREDENTIAL_ID \
  S3_PROTOCOL_ACCESS_KEY_ID S3_PROTOCOL_ACCESS_KEY_SECRET VECTOR_BUCKETS_ENABLED
storage_validate_bool VECTOR_BUCKETS_ENABLED "$VECTOR_BUCKETS_ENABLED" \
  || die "VECTOR_BUCKETS_ENABLED invalido"
storage_validate_bool S3_PROTOCOL_ENABLED "$S3_PROTOCOL_ENABLED" \
  || die "S3_PROTOCOL_ENABLED invalido"
vector_validate_s3_credentials || die "Credenciais SigV4 invalidas"
storage_assert_project_identity "$PROJECT" "$PROJECT_UUID" \
  || die "Identidade Storage diverge do control plane"

SRC_DIR="$BACKUPS_ROOT/$PROJECT_UUID/$BACKUP_ID"
SAFETY_DIR="$BACKUPS_ROOT/$PROJECT_UUID/$SAFETY_BACKUP_ID"
[[ -d "$SRC_DIR" ]] || die "Ponto de restauracao nao encontrado: $SRC_DIR"
[[ -f "$SRC_DIR/manifest.json" ]] || die "manifest.json ausente no ponto $BACKUP_ID"
[[ -s "$SRC_DIR/db.sql.gz" ]] || die "db.sql.gz ausente no ponto $BACKUP_ID"
[[ -s "$SRC_DIR/storage.tar.gz" ]] || die "storage.tar.gz ausente no ponto $BACKUP_ID"
[[ -s "$SRC_DIR/realtime-structure.sql.gz" ]] || die "realtime-structure.sql.gz ausente"
[[ -s "$SRC_DIR/realtime-migrations.sql.gz" ]] || die "realtime-migrations.sql.gz ausente"
[[ ! -e "$SAFETY_DIR" ]] || die "Ponto de seguranca $SAFETY_BACKUP_ID ja existe"

MANIFEST_UUID="$(jq -r '.project_uuid // empty' "$SRC_DIR/manifest.json" | tr '[:upper:]' '[:lower:]')"
[[ "$MANIFEST_UUID" == "$PROJECT_UUID" ]] \
  || die "Manifest pertence a outro projeto ($MANIFEST_UUID != $PROJECT_UUID)"
[[ "$(jq -r '.format // empty' "$SRC_DIR/manifest.json")" == "2" ]] \
  || die "Formato de backup nao suportado; converta-o com a ferramenta de migracao"
[[ "$(jq -r '.storage_tenant_id // empty' "$SRC_DIR/manifest.json" | tr '[:upper:]' '[:lower:]')" == "$PROJECT_UUID" ]] \
  || die "Manifest possui tenant Storage divergente"
[[ "$(jq -r '.storage_layout // empty' "$SRC_DIR/manifest.json")" == "tenant-namespace" ]] \
  || die "Layout de Storage do backup invalido"
storage_validate_namespace_archive "$SRC_DIR/storage.tar.gz" \
  || die "Archive Storage do backup invalido"
REALTIME_TABLES="$(jq -r '.realtime_tables // empty' "$SRC_DIR/manifest.json")"

for container in supabase-db supabase-pooler realtime-dev.supabase-realtime; do
  docker inspect "$container" >/dev/null 2>&1 || die "Container $container ausente"
done
[[ "$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM pg_database WHERE datname = '$DB';" | tr -d '[:space:]')" == "1" ]] \
  || die "Banco $DB nao encontrado"
[[ "$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM pg_database WHERE datname = '$PRERESTORE_DB';" | tr -d '[:space:]')" == "0" ]] \
  || die "Banco $PRERESTORE_DB ja existe; limpe restauracao anterior"
storage_wait_global || die "Storage compartilhado indisponivel"
storage_validate_tenant "$PROJECT_UUID" "$SERVICE_ROLE_KEY_PROJETO" \
  "$S3_PROTOCOL_ACCESS_KEY_ID" "$S3_PROTOCOL_ACCESS_KEY_SECRET" \
  "$S3_PROTOCOL_ENABLED" "$VECTOR_BUCKETS_ENABLED" \
  || die "Tenant Storage atual nao esta saudavel"

STORAGE_TARGET="$(storage_assert_namespace_target "$PROJECT_UUID")"
STORAGE_PRERESTORE="${STORAGE_TARGET}.prerestore.$$"
[[ -d "$STORAGE_TARGET" ]] || die "Namespace Storage atual ausente"
[[ ! -e "$STORAGE_PRERESTORE" ]] || die "Staging anterior de Storage ainda existe"

FUNCTIONS_STUDIO_DIR="$PROJECT_ROOT/.functions-studio/$PROJECT_UUID"
FUNCTIONS_PRERESTORE="${FUNCTIONS_STUDIO_DIR}.prerestore.$$"
[[ ! -L "$FUNCTIONS_STUDIO_DIR" ]] || die "Diretorio .functions-studio do tenant e symlink"
[[ ! -e "$FUNCTIONS_PRERESTORE" ]] || die "Staging anterior de Edge Functions ainda existe"

SLOT="$(realtime_primary_slot "$PROJECT")"
# shellcheck disable=SC2034
MSG_SLOT="$(realtime_slot_candidate "supabase_realtime_messages_replication_slot_" "$PROJECT")"
SLOT_PLUGIN=""

MUTATION_STARTED=0
SLOT_DROPPED=0
DB_RENAMED=0
NEW_DB_CREATED=0
STORAGE_SWAPPED=0
FUNCTIONS_SWAPPED=0
STORAGE_TENANT_QUIESCED=0

terminate_db_conns() {
  docker exec supabase-db psql -U supabase_admin -d postgres -c \
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$1' AND pid <> pg_backend_pid();" >/dev/null
}

drop_slot_if_exists() {
  local slot="$1" pid
  [[ "$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM pg_replication_slots WHERE slot_name = '$slot';" | tr -d '[:space:]')" == "1" ]] || return 0
  pid=$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc \
    "SELECT active_pid FROM pg_replication_slots WHERE slot_name = '$slot';" | tr -d '[:space:]')
  [[ -z "$pid" ]] || docker exec supabase-db psql -U supabase_admin -d postgres -c \
    "SELECT pg_terminate_backend($pid);" >/dev/null
  docker exec supabase-db psql -U supabase_admin -d postgres -c \
    "SELECT pg_drop_replication_slot('$slot');" >/dev/null
}

create_main_slot() {
  local db="$1"
  [[ -n "$SLOT_PLUGIN" ]] || return 0
  docker exec supabase-db psql -U supabase_admin -d "$db" -c \
    "SELECT pg_create_logical_replication_slot('$SLOT', '$SLOT_PLUGIN');" >/dev/null
}

rollback_on_error() {
  local status="${1:-$?}"
  trap - ERR TERM INT HUP
  set +e
  if [[ "$MUTATION_STARTED" -eq 0 ]]; then exit "$status"; fi

  local rollback_failed=0
  functions_config_withdraw "$PROJECT" || rollback_failed=1
  echo "❌ Restore falhou; revertendo alteracoes..." >&2

  backup_stop_project_containers "$PROJECT" >/dev/null 2>&1

  if [[ "$FUNCTIONS_SWAPPED" -eq 1 && -d "$FUNCTIONS_PRERESTORE" ]]; then
    if [[ ! -L "$FUNCTIONS_STUDIO_DIR" ]]; then
      rm -rf -- "$FUNCTIONS_STUDIO_DIR" || rollback_failed=1
      mv "$FUNCTIONS_PRERESTORE" "$FUNCTIONS_STUDIO_DIR" || rollback_failed=1
    else
      rollback_failed=1
    fi
  fi
  if [[ "$STORAGE_SWAPPED" -eq 1 && -d "$STORAGE_PRERESTORE" ]]; then
    storage_remove_tenant_namespace "$PROJECT_UUID" >/dev/null 2>&1 \
      || rollback_failed=1
    if [[ ! -e "$STORAGE_TARGET" ]]; then
      mv "$STORAGE_PRERESTORE" "$STORAGE_TARGET" || rollback_failed=1
    else
      rollback_failed=1
    fi
  fi
  if [[ "$NEW_DB_CREATED" -eq 1 ]]; then
    terminate_db_conns "$DB" 2>/dev/null
    docker exec supabase-db psql -U supabase_admin -d postgres -c \
      "DROP DATABASE IF EXISTS \"$DB\";" >/dev/null 2>&1 || rollback_failed=1
  fi
  if [[ "$DB_RENAMED" -eq 1 ]]; then
    terminate_db_conns "$PRERESTORE_DB" 2>/dev/null
    docker exec supabase-db psql -U supabase_admin -d postgres -c \
      "ALTER DATABASE \"$PRERESTORE_DB\" RENAME TO \"$DB\";" >/dev/null 2>&1 || rollback_failed=1
  fi
  if [[ "$STORAGE_TENANT_QUIESCED" -eq 1 ]]; then
    storage_patch_tenant_connection "$PROJECT_UUID" "$PROJECT" \
      >/dev/null 2>&1 || rollback_failed=1
    storage_assert_tenant_health "$PROJECT_UUID" \
      >/dev/null 2>&1 || rollback_failed=1
  fi
  if [[ "$SLOT_DROPPED" -eq 1 && -n "$SLOT_PLUGIN" ]]; then
    create_main_slot "$DB" >/dev/null 2>&1 || rollback_failed=1
  fi
  backup_start_project_containers "$PROJECT" >/dev/null 2>&1 || rollback_failed=1

  if [[ "$rollback_failed" -eq 0 ]]; then
    functions_config_publish "$PROJECT" || rollback_failed=1
  fi

  [[ "$rollback_failed" -eq 0 ]] \
    && echo "ROLLBACK_COMPLETE ${PROJECT}=${BACKUP_ID}" >&2 \
    || echo "ROLLBACK_INCOMPLETE ${PROJECT}=${BACKUP_ID}" >&2
  exit "$status"
}
trap rollback_on_error ERR
trap 'rollback_on_error 143' TERM
trap 'rollback_on_error 130' INT
trap 'rollback_on_error 129' HUP

now=$(date +%s)
GLOBAL_SERVICE_ROLE_TOKEN="$(backup_generate_jwt "{\"role\":\"service_role\",\"iss\":\"supabase\",\"iat\":$now,\"exp\":$((now + 3600))}" "$JWT_SECRET")"

echo "HOST_AGENT_PROGRESS=restore:pause_services"
say "Parando servicos do projeto $PROJECT..."
functions_config_withdraw "$PROJECT"
MUTATION_STARTED=1
backup_stop_project_containers "$PROJECT" >/dev/null
code="$(backup_http_code realtime-dev.supabase-realtime POST "/api/tenants/$PROJECT_UUID/shutdown" "$GLOBAL_SERVICE_ROLE_TOKEN")"
backup_accepted_code "$code" 200 202 204 404 || die "Realtime nao aceitou shutdown (HTTP $code)"
code="$(backup_http_code supabase-pooler GET "/api/tenants/$PROJECT/terminate" "$GLOBAL_SERVICE_ROLE_TOKEN")"
backup_accepted_code "$code" 200 204 404 || die "Supavisor nao encerrou pools (HTTP $code)"
STORAGE_TENANT_QUIESCED=1
storage_quiesce_tenant "$PROJECT_UUID" "$PROJECT" "$SERVICE_ROLE_KEY_PROJETO" \
  || die "Storage nao bloqueou a data plane do tenant"
docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DB' AND usename = 'supabase_storage_admin' AND pid <> pg_backend_pid();" \
  >/dev/null

echo "HOST_AGENT_PROGRESS=restore:capture_safety_backup"
say "Criando ponto de seguranca com o estado atual..."
BACKUP_CAPTURE_CONFIG=1 BACKUP_KIND=safety backup_capture "$PROJECT" "$SAFETY_DIR"
echo "SAFETY_BACKUP_COMPLETE ${SAFETY_BACKUP_ID}" >&2

echo "HOST_AGENT_PROGRESS=restore:safety_backup_ready"
mapfile -t KNOWN_SLOTS < <(realtime_slot_candidates_unique "$PROJECT")
for candidate_slot in "${KNOWN_SLOTS[@]}"; do
  if [[ "$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM pg_replication_slots WHERE slot_name = '$candidate_slot';" | tr -d '[:space:]')" == "1" ]]; then
    if [[ "$candidate_slot" != *"messages"* && -z "$SLOT_PLUGIN" ]]; then
      SLOT_PLUGIN=$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc \
        "SELECT plugin FROM pg_replication_slots WHERE slot_name = '$candidate_slot';" | tr -d '[:space:]')
    fi
    if [[ "$candidate_slot" != *"messages"* ]]; then
      SLOT_DROPPED=1
    fi
    drop_slot_if_exists "$candidate_slot"
  fi
done

echo "HOST_AGENT_PROGRESS=restore:replace_database"
say "Substituindo banco $DB..."
docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DB' AND pid <> pg_backend_pid(); ALTER DATABASE \"$DB\" RENAME TO \"$PRERESTORE_DB\";" >/dev/null
DB_RENAMED=1

docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "CREATE DATABASE $DB;"
NEW_DB_CREATED=1
docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "REVOKE CONNECT, TEMPORARY, CREATE ON DATABASE $DB FROM PUBLIC, authenticator, supabase_auth_admin;"

echo "HOST_AGENT_PROGRESS=restore:restore_database"
say "Restaurando dump do banco..."
gunzip -c "$SRC_DIR/db.sql.gz" \
  | python3 "$SCRIPT_DIR/lib/pg_dump_filter.py" sql \
  | docker exec -i supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" >/dev/null
# Ensure the canonical least-privilege Realtime owner role exists before restoring
# realtime-structure.sql.gz (which may reference OWNER TO supabase_realtime_admin).
docker exec -i supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" <<'SQL' >/dev/null
DO $realtime_admin$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'supabase_realtime_admin') THEN
    BEGIN
      CREATE ROLE supabase_realtime_admin WITH NOINHERIT NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL;
    END;
  END IF;
END
$realtime_admin$;
SQL
gunzip -c "$SRC_DIR/realtime-structure.sql.gz" \
  | docker exec -i supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" >/dev/null
gunzip -c "$SRC_DIR/realtime-migrations.sql.gz" \
  | docker exec -i supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" >/dev/null
echo "HOST_AGENT_PROGRESS=restore:configure_database"
docker exec -i supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" \
  < "$PROJECT_ROOT/volumes/db/graphql.sql"

docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
UPDATE auth.schema_migrations SET dirty = false WHERE dirty = true;
UPDATE storage.migrations SET dirty = false WHERE dirty = true;
SQL

docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "ALTER DATABASE \"$DB\" SET search_path TO public, auth, storage, extensions;"
docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "ALTER ROLE supabase_storage_admin IN DATABASE \"$DB\" SET search_path = storage, public;"

docker exec supabase-db psql -U supabase_admin -d "$DB" -c \
  "TRUNCATE realtime.subscription RESTART IDENTITY CASCADE;" >/dev/null

docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" <<'SQL'
DO $part$
DECLARE d date; partition_name text;
BEGIN
  FOR d IN SELECT generate_series((current_date - interval '1 day')::date,(current_date + interval '3 days')::date,'1 day')::date
  LOOP
    partition_name := 'messages_' || to_char(d, 'YYYY_MM_DD');
    BEGIN
      EXECUTE format('CREATE TABLE IF NOT EXISTS realtime.%I PARTITION OF realtime.messages FOR VALUES FROM (%L) TO (%L)', partition_name, d::text, (d + 1)::text);
    EXCEPTION WHEN duplicate_table THEN NULL;
    END;
  END LOOP;
END
$part$;
DROP PUBLICATION IF EXISTS supabase_realtime;
DROP PUBLICATION IF EXISTS supabase_realtime_messages;
DROP PUBLICATION IF EXISTS supabase_realtime_messages_publication;
CREATE PUBLICATION supabase_realtime;
CREATE PUBLICATION supabase_realtime_messages_publication FOR TABLE realtime.messages;
SQL

if [[ -n "$REALTIME_TABLES" ]]; then
  IFS=',' read -ra tables <<< "$REALTIME_TABLES"
  local_table_re='^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$'
  for table_name in "${tables[@]}"; do
    table_name="$(printf '%s' "$table_name" | tr -d '[:space:]')"
    [[ -n "$table_name" ]] || continue
    [[ "$table_name" =~ $local_table_re ]] \
      || die "Tabela realtime invalida no manifest: '$table_name'"
    docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$DB" -c \
      "ALTER PUBLICATION supabase_realtime ADD TABLE $table_name;"
  done
fi

# Transfer supabase_realtime ownership strictly to the target tenant's metadata
# role when it already exists, while keeping supabase_realtime_messages_publication
# platform-owned.
target_tenant_meta_role="tenant_meta_${PROJECT_UUID//-/}"
if [[ "$target_tenant_meta_role" =~ ^tenant_meta_[0-9a-f]{32}$ ]]; then
  TARGET_TENANT_META_ROLE="$target_tenant_meta_role" docker exec -i -e TARGET_TENANT_META_ROLE supabase-db \
    psql -X -q -v ON_ERROR_STOP=1 -1 -U supabase_admin -d "$DB" <<'EOSQL' \
    || die "Failed to set supabase_realtime publication ownership"
\getenv meta_role TARGET_TENANT_META_ROLE
SELECT set_config('platform.realtime_pub_owner', :'meta_role', true);
DO $realtime_pub_owner$
DECLARE
  target_role text := current_setting('platform.realtime_pub_owner');
BEGIN
  IF target_role !~ '^tenant_meta_[0-9a-f]{32}$' THEN
    RAISE EXCEPTION 'invalid tenant metadata SQL identity';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = target_role)
     AND EXISTS (
       SELECT 1
       FROM pg_catalog.pg_publication p
       WHERE p.pubname = 'supabase_realtime'
         AND NOT p.puballtables
         AND NOT EXISTS (
           SELECT 1
           FROM pg_catalog.pg_publication_namespace pn
           WHERE pn.pnpubid = p.oid
         )
     ) THEN
    EXECUTE format('ALTER PUBLICATION supabase_realtime OWNER TO %I', target_role);
  END IF;
END
$realtime_pub_owner$;
EOSQL
fi

docker exec supabase-db psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -c \
  "REVOKE CONNECT, TEMPORARY, CREATE ON DATABASE $DB FROM PUBLIC, authenticator, supabase_auth_admin; GRANT CONNECT, TEMPORARY ON DATABASE $DB TO pgbouncer; GRANT CONNECT, TEMPORARY, CREATE ON DATABASE $DB TO supabase_storage_admin;"
provision_tenant_service_roles "$DB" "$PROJECT_UUID" "$AUTH_DB_PASSWORD" "$POSTGREST_DB_PASSWORD" \
  || die "Falha ao reprovisionar roles de servico isoladas apos restore"
reassign_tenant_auth_objects_to_auth_admin "$DB" \
  || die "Falha ao normalizar ownership de objetos Auth apos restore"
provision_platform_reader_role \
  || die "Falha ao provisionar a role platform_reader apos restore"

vector_validate_database "$DB" || die "Banco restaurado sem contrato pgvector valido"

if [[ "$SLOT_DROPPED" -eq 1 && -n "$SLOT_PLUGIN" ]]; then
  create_main_slot "$DB"
fi

echo "HOST_AGENT_PROGRESS=restore:restore_storage"
say "Restaurando storage..."
mv "$STORAGE_TARGET" "$STORAGE_PRERESTORE"
STORAGE_SWAPPED=1
storage_extract_namespace_archive "$PROJECT_UUID" "$SRC_DIR/storage.tar.gz" \
  || die "Falha ao restaurar namespace Storage do tenant"

if [[ -L "$SRC_DIR/functions-studio.tar.gz" ]]; then
  die "Arquivo functions-studio.tar.gz do ponto de backup e symlink"
fi
if [[ -f "$SRC_DIR/functions-studio.tar.gz" ]]; then
  say "Restaurando drafts de Edge Functions sem republicacao automatica..."
  [[ -d "$PROJECT_ROOT/.functions-studio" ]] || mkdir -m 700 "$PROJECT_ROOT/.functions-studio"
  FUNCTIONS_STAGE="$(mktemp -d "${FUNCTIONS_STUDIO_DIR}.stage.XXXXXX")"
  python3 - "$SRC_DIR/functions-studio.tar.gz" "$FUNCTIONS_STAGE" "$PROJECT" "$PROJECT_UUID" <<'PY' \
    || { rm -rf -- "$FUNCTIONS_STAGE"; die "Falha ao restaurar drafts de Edge Functions"; }
import json, pathlib, stat, sys, tarfile
archive_path, stage_dir, project_name, project_uuid = sys.argv[1:5]
stage = pathlib.Path(stage_dir)
with tarfile.open(archive_path, "r:gz") as tf:
    for member in tf.getmembers():
        if member.issym() or member.islnk() or member.isdev() or not (member.isdir() or member.isreg()):
            raise RuntimeError(f"Unsupported entry in functions archive: {member.name}")
        rel = pathlib.PurePosixPath(member.name)
        if rel.is_absolute() or ".." in rel.parts:
            raise RuntimeError(f"Unsafe path in functions archive: {member.name}")
    tf.extractall(stage, filter="data")
(stage / "publication.json").unlink(missing_ok=True)
state_file = stage / "state.json"
if state_file.is_file() and not state_file.is_symlink():
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if state.get("uuid") != project_uuid:
        raise RuntimeError("Functions state uuid mismatch")
    state["project"] = project_name
    for slug, ptrs in list(state.get("functions", {}).items()):
        if isinstance(ptrs, dict):
            ptrs["published"] = None
    state_file.write_text(json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
PY
  if [[ -d "$FUNCTIONS_STUDIO_DIR" ]]; then
    mv "$FUNCTIONS_STUDIO_DIR" "$FUNCTIONS_PRERESTORE"
    FUNCTIONS_SWAPPED=1
  fi
  chmod 700 "$FUNCTIONS_STAGE"
  mv "$FUNCTIONS_STAGE" "$FUNCTIONS_STUDIO_DIR"
fi

echo "HOST_AGENT_PROGRESS=restore:migrate_storage"
storage_patch_tenant_connection "$PROJECT_UUID" "$PROJECT" \
  || die "Storage nao reconectou ao banco restaurado"
storage_run_and_assert_migrations "$PROJECT_UUID" \
  || die "Migrations Storage falharam no banco restaurado"

echo "HOST_AGENT_PROGRESS=restore:restart_services"
say "Religando servicos do projeto..."
backup_start_project_containers "$PROJECT" || die "Falha ao religar servicos do projeto"
storage_validate_tenant "$PROJECT_UUID" "$SERVICE_ROLE_KEY_PROJETO" \
  "$S3_PROTOCOL_ACCESS_KEY_ID" "$S3_PROTOCOL_ACCESS_KEY_SECRET" \
  "$S3_PROTOCOL_ENABLED" "$VECTOR_BUCKETS_ENABLED" \
  || die "Tenant Storage nao ficou saudavel apos restauracao"
storage_assert_project_gateway "$PROJECT_UUID" "$PROJECT" "$SERVICE_ROLE_KEY_PROJETO" \
  || die "Nginx nao resolveu o tenant Storage restaurado"
echo "HOST_AGENT_PROGRESS=restore:configure_wrappers"
vector_sync_project_wrappers "$PROJECT" || die "Falha ao sincronizar wrappers vetoriais"
echo "HOST_AGENT_PROGRESS=restore:configure_identity"
grant_platform_reader_on_tenant "$DB" \
  || die "Falha ao conceder leitura de telemetria ao platform_reader apos restore"
reassign_tenant_auth_objects_to_auth_admin "$DB" \
  || die "Falha ao normalizar ownership de objetos Auth apos restore"
provision_tenant_meta_role "$DB" "$PROJECT_UUID" \
  || die "Falha ao provisionar identidade SQL isolada apos restore"

[[ "$(docker exec supabase-db psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM pg_database WHERE datname = '$DB';" | tr -d '[:space:]')" == "1" ]] \
  || die "Verificacao final do database falhou"

echo "HOST_AGENT_PROGRESS=restore:publish_configuration"
functions_config_publish "$PROJECT"

echo "HOST_AGENT_PROGRESS=restore:cleanup_transaction"
trap - ERR TERM INT HUP
cleanup_failed=0
terminate_db_conns "$PRERESTORE_DB" 2>/dev/null || cleanup_failed=1
docker exec supabase-db psql -U supabase_admin -d postgres -c \
  "DROP DATABASE IF EXISTS \"$PRERESTORE_DB\";" >/dev/null 2>&1 \
  || cleanup_failed=1
rm -rf -- "$STORAGE_PRERESTORE" "$FUNCTIONS_PRERESTORE" || cleanup_failed=1
if [[ "$cleanup_failed" -ne 0 ]]; then
  echo "RESTORE_CLEANUP_INCOMPLETE ${PROJECT}=${BACKUP_ID}" >&2
  die "Restore validado, mas a limpeza transacional ficou incompleta"
fi

backup_prune_safety_snapshots "$BACKUPS_ROOT/$PROJECT_UUID" "$SAFETY_BACKUP_ID" "$PROJECT_UUID" \
  || echo "⚠️ Aviso: falha ao podar snapshots de seguranca antigos de $PROJECT" >&2

ok "RESTORED ${PROJECT} ponto=${BACKUP_ID} seguranca=${SAFETY_BACKUP_ID}"
