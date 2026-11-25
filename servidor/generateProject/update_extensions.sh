#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Uso: bash generateProject/update_extensions.sh [--apply] [--database NOME ...]

Depois de trocar a imagem do PostgreSQL, as extensões dos bancos continuam na
versão antiga até alguém pedir a atualização. Este script faz isso para
pg_net, vector, supabase_vault e pg_graphql.

Sem --apply: lista o que está desatualizado em cada banco e não altera nada.
--apply: atualiza cada extensão em uma transação própria. O banco modelo
         _supabase_template é liberado para conexão só durante a atualização.
--database NOME: limita a um ou mais bancos (repita a opção).
EOF
}

APPLY=0
SELECTED=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --database) [[ $# -ge 2 ]] || { usage; exit 64; }; SELECTED+=("$2"); shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opção desconhecida: $1" >&2; usage; exit 64 ;;
  esac
  shift
done

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVER_ROOT="$(dirname "$SCRIPT_DIR")"
[[ -f "$SERVER_ROOT/.env" ]] || { echo "Arquivo .env não encontrado em $SERVER_ROOT" >&2; exit 1; }
set -a
# shellcheck disable=SC1090
source "$SERVER_ROOT/.env"
set +a
: "${POSTGRES_USER:?POSTGRES_USER precisa estar definido no .env}"
CONTROL_DB="${POSTGRES_DB:-postgres}"
DB_CONTAINER="${POSTGRES_CONTAINER_NAME:-supabase-db}"
EXTENSIONS="'pg_net','vector','supabase_vault','pg_graphql'"
TEMPLATE_DB="_supabase_template"

psql_at() {
  docker exec "$DB_CONTAINER" psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1" -c "$2" </dev/null
}

TEMPLATE_OPENED=0
close_template() {
  if [[ $TEMPLATE_OPENED -eq 1 ]]; then
    psql_at "$CONTROL_DB" "ALTER DATABASE $TEMPLATE_DB WITH ALLOW_CONNECTIONS false" >/dev/null
    TEMPLATE_OPENED=0
  fi
}
trap close_template EXIT

if [[ ${#SELECTED[@]} -gt 0 ]]; then
  DATABASES=("${SELECTED[@]}")
else
  mapfile -t DATABASES < <(psql_at "$CONTROL_DB" "SELECT datname FROM pg_database WHERE (datallowconn AND NOT datistemplate) OR datname = '$TEMPLATE_DB' ORDER BY datname")
fi

pending=0
updated=0
skipped=0
failed=0
for db in "${DATABASES[@]}"; do
  [[ -n "$db" ]] || continue
  if [[ "$db" == "$TEMPLATE_DB" ]]; then
    if [[ $APPLY -eq 0 ]]; then
      echo "$db: banco modelo, só é verificado com --apply"
      continue
    fi
    if [[ "$(psql_at "$CONTROL_DB" "SELECT datallowconn FROM pg_database WHERE datname = '$TEMPLATE_DB'")" != "t" ]]; then
      psql_at "$CONTROL_DB" "ALTER DATABASE $TEMPLATE_DB WITH ALLOW_CONNECTIONS true" >/dev/null
      TEMPLATE_OPENED=1
    fi
  fi
  if ! rows="$(psql_at "$db" "SELECT e.extname || '|' || e.extversion || '|' || a.default_version FROM pg_extension e JOIN pg_available_extensions a ON a.name = e.extname WHERE e.extname IN ($EXTENSIONS) AND e.extversion <> a.default_version ORDER BY e.extname")"; then
    echo "$db: não foi possível ler as extensões" >&2
    failed=$((failed + 1))
    close_template
    continue
  fi
  while IFS='|' read -r ext current target; do
    [[ -n "$ext" && "$ext" =~ ^[a-z_]+$ && "$current" =~ ^[0-9A-Za-z._-]+$ && "$target" =~ ^[0-9A-Za-z._-]+$ ]] || continue
    pending=$((pending + 1))
    echo "$db: $ext $current -> $target"
    if [[ -z "$(psql_at "$db" "SELECT 1 FROM pg_extension_update_paths('$ext') WHERE source = '$current' AND target = '$target' AND path IS NOT NULL")" ]]; then
      skipped=$((skipped + 1))
      echo "  $db: $ext: sem caminho de atualização de $current para $target; mantido (só recriando a extensão)"
      continue
    fi
    [[ $APPLY -eq 1 ]] || continue
    if psql_at "$db" "ALTER EXTENSION \"$ext\" UPDATE" >/dev/null; then
      updated=$((updated + 1))
      echo "  atualizada"
    else
      failed=$((failed + 1))
      echo "  falhou; a versão anterior foi mantida" >&2
    fi
  done <<<"$rows"
  if [[ "$db" == "$TEMPLATE_DB" ]]; then
    close_template
  fi
done

echo
if [[ $APPLY -eq 0 ]]; then
  echo "Extensões desatualizadas: $pending. Para atualizar, repita o comando com --apply."
else
  echo "Atualizadas: $updated. Sem caminho de atualização: $skipped. Falhas: $failed."
fi
[[ $failed -eq 0 ]]
