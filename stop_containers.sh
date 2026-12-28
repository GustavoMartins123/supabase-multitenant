#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

print_stop_usage() {
    cat <<'EOF'
Uso:
  bash stop_containers.sh
  bash stop_containers.sh -h | --help

Para todos os servicos da plataforma nesta maquina.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    print_stop_usage
    exit 0
fi

if [[ $# -gt 0 ]]; then
    echo "Erro: argumento nao suportado: $1" >&2
    print_stop_usage >&2
    exit 1
fi

run_systemctl() {
    if [ "$(id -u)" -eq 0 ]; then
        systemctl "$@"
    else
        sudo systemctl "$@"
    fi
}

stop_studio() {
    cd "$ROOT_DIR/studio"
    docker compose down
}

stop_studio

if [ -f /etc/systemd/system/supabase-host-agent.service ]; then
    echo "Parando host-agent..."
    run_systemctl stop supabase-host-agent \
        || echo "Aviso: nao foi possivel parar supabase-host-agent." >&2
fi

cd "$ROOT_DIR/servidor"
API_COMPOSE=(docker compose -f docker-compose-api.yml --env-file .env)

echo "Parando projetos Supabase..."
shopt -s nullglob
for project_dir in projects/*/; do
    project_name="$(basename "$project_dir")"
    [ -f "$project_dir/docker-compose.yml" ] || continue

    docker compose -p "$project_name" \
        -f "$project_dir/docker-compose.yml" \
        --env-file .env \
        --env-file "$project_dir/.env" \
        down
done

echo "Parando Traefik..."
docker compose -f traefik/docker-compose.yml --env-file .env down

echo "Parando Projects API e servicos compartilhados..."
"${API_COMPOSE[@]}" down
docker compose -f docker-compose.yml --env-file .env down

echo "Plataforma parada com sucesso."
