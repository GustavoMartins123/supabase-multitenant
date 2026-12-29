#!/usr/bin/env bash
set -euo pipefail

SERVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SERVER_DIR")"
SERVER_ENV="$SERVER_DIR/.env"
ANALYTICS_ENV="$SERVER_DIR/.analytics.env"
STUDIO_ENV="$ROOT_DIR/studio/.env"
STUDIO_ANALYTICS_ENV="$ROOT_DIR/studio/.analytics.env"

fail() { echo "ERRO: $*" >&2; exit 1; }
ok() { echo "OK: $*"; }

env_value() {
  local file="$1" key="$2"
  local assignment_count canonical_count value
  assignment_count="$(grep -Ec "^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=" "$file" || true)"
  canonical_count="$(grep -c "^${key}=" "$file" || true)"
  [[ "$assignment_count" == "1" && "$canonical_count" == "1" ]] \
    || fail "$file: $key deve ter exatamente uma atribuicao canonica"
  value="$(sed -n "s/^${key}=//p" "$file")"
  [[ "$value" != *$'\r'* && -n "$value" && "$value" == "${value# }" && "$value" == "${value% }" ]] \
    || fail "$file: $key possui valor nao canonico"
  printf '%s' "$value"
}

[[ -f "$SERVER_ENV" ]] || fail "servidor/.env não encontrado"
[[ -f "$ANALYTICS_ENV" ]] || fail "servidor/.analytics.env não encontrado"
[[ -f "$STUDIO_ENV" ]] || fail "studio/.env não encontrado"
[[ -f "$STUDIO_ANALYTICS_ENV" ]] || fail "studio/.analytics.env não encontrado"

server_transport_key="$(env_value "$SERVER_ENV" STUDIO_SERVICE_KEY_ENCRYPTION_KEY)"
studio_transport_key="$(env_value "$STUDIO_ENV" STUDIO_SERVICE_KEY_ENCRYPTION_KEY)"
[[ "$server_transport_key" =~ ^[A-Za-z0-9_-]{43}=$ ]] \
  || fail "STUDIO_SERVICE_KEY_ENCRYPTION_KEY inválida no servidor"
[[ "$studio_transport_key" =~ ^[A-Za-z0-9_-]{43}=$ ]] \
  || fail "STUDIO_SERVICE_KEY_ENCRYPTION_KEY inválida no Studio"
[[ "$server_transport_key" == "$studio_transport_key" ]] \
  || fail "STUDIO_SERVICE_KEY_ENCRYPTION_KEY diverge entre servidor e Studio"

for key in NGINX_HMAC_SECRET INTERNAL_HMAC_SECRET STUDIO_GATEWAY_HMAC_SECRET PROJECTS_API_HMAC_SECRET; do
  server_value="$(env_value "$SERVER_ENV" "$key")"
  studio_value="$(env_value "$STUDIO_ENV" "$key")"
  [[ -n "$server_value" && "$server_value" == "$studio_value" ]] \
    || fail "$key ausente ou divergente entre servidor e Studio"
done
studio_gateway_hmac="$(env_value "$SERVER_ENV" STUDIO_GATEWAY_HMAC_SECRET)"
projects_api_hmac="$(env_value "$SERVER_ENV" PROJECTS_API_HMAC_SECRET)"
[[ "$studio_gateway_hmac" != "$projects_api_hmac" ]] \
  || fail "STUDIO_GATEWAY_HMAC_SECRET e PROJECTS_API_HMAC_SECRET devem ser distintos"

studio_analytics_hmac="$(env_value "$STUDIO_ENV" STUDIO_ANALYTICS_HMAC_SECRET)"
[[ "$studio_analytics_hmac" =~ ^[0-9A-Fa-f]{64}$ ]] \
  || fail "STUDIO_ANALYTICS_HMAC_SECRET deve conter 32 bytes em hexadecimal"
[[ "$studio_analytics_hmac" != "$studio_gateway_hmac" ]] \
  || fail "STUDIO_ANALYTICS_HMAC_SECRET deve ser distinto de STUDIO_GATEWAY_HMAC_SECRET"
[[ "$studio_analytics_hmac" != "$projects_api_hmac" ]] \
  || fail "STUDIO_ANALYTICS_HMAC_SECRET deve ser distinto de PROJECTS_API_HMAC_SECRET"
ok "segredos HMAC estão presentes, consistentes e separados por serviço"

access_admission_secret="$(env_value "$SERVER_ENV" ACCESS_ADMISSION_SECRET)"
[[ "$access_admission_secret" =~ ^[0-9A-Fa-f]{64}$ ]] \
  || fail "ACCESS_ADMISSION_SECRET deve conter 32 bytes em hexadecimal"
guard_http_listen="$(grep -E '^[[:space:]]*(export[[:space:]]+)?TRAEFIK_GUARD_HTTP_LISTEN[[:space:]]*=' "$SERVER_ENV" | tail -n1 | sed -E 's/^[^=]*=//' || true)"
guard_http_listen="${guard_http_listen%$'\r'}"
guard_http_listen="${guard_http_listen#"${guard_http_listen%%[![:space:]]*}"}"
guard_http_listen="${guard_http_listen%"${guard_http_listen##*[![:space:]]}"}"
if [[ "$guard_http_listen" == \"*\" && ${#guard_http_listen} -ge 2 ]]; then
  guard_http_listen="${guard_http_listen#\"}"
  guard_http_listen="${guard_http_listen%\"}"
elif [[ "$guard_http_listen" == \'*\' && ${#guard_http_listen} -ge 2 ]]; then
  guard_http_listen="${guard_http_listen#\'}"
  guard_http_listen="${guard_http_listen%\'}"
fi
guard_http_listen="${guard_http_listen#"${guard_http_listen%%[![:space:]]*}"}"
guard_http_listen="${guard_http_listen%"${guard_http_listen##*[![:space:]]}"}"
if [[ -n "$guard_http_listen" ]]; then
  guard_api_token="$(env_value "$SERVER_ENV" TRAEFIK_GUARD_API_TOKEN)"
  [[ "$guard_api_token" =~ ^[0-9a-f]{64}$ ]] \
    || fail "TRAEFIK_GUARD_API_TOKEN deve conter 64 caracteres hexadecimais minusculos quando TRAEFIK_GUARD_HTTP_LISTEN estiver definido"
fi
access_rate_redis_password="$(env_value "$SERVER_ENV" ACCESS_RATE_REDIS_PASSWORD)"
[[ "$access_rate_redis_password" =~ ^[0-9a-f]{64}$ ]] \
  || fail "ACCESS_RATE_REDIS_PASSWORD deve conter 64 caracteres hexadecimais minusculos"

assistant_execution_hmac="$(env_value "$SERVER_ENV" ASSISTANT_EXECUTION_HMAC_SECRET)"
[[ "$assistant_execution_hmac" =~ ^[0-9a-f]{64}$ ]] \
  || fail "ASSISTANT_EXECUTION_HMAC_SECRET deve conter 64 caracteres hexadecimais minusculos"
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?ASSISTANT_EXECUTION_HMAC_SECRET[[:space:]]*=' "$STUDIO_ENV"; then
  fail "ASSISTANT_EXECUTION_HMAC_SECRET nao pode constar em studio/.env"
fi
for hmac_key in NGINX_HMAC_SECRET INTERNAL_HMAC_SECRET HOST_AGENT_HMAC_SECRET STUDIO_GATEWAY_HMAC_SECRET PROJECTS_API_HMAC_SECRET ACCESS_ADMISSION_SECRET ACCESS_RATE_REDIS_PASSWORD; do
  hmac_value="$(env_value "$SERVER_ENV" "$hmac_key")"
  [[ "$assistant_execution_hmac" != "$hmac_value" ]] \
    || fail "ASSISTANT_EXECUTION_HMAC_SECRET deve ser distinto de $hmac_key"
done
[[ "$assistant_execution_hmac" != "$studio_analytics_hmac" ]] \
  || fail "ASSISTANT_EXECUTION_HMAC_SECRET deve ser distinto de STUDIO_ANALYTICS_HMAC_SECRET"

edge_bundler_hmac="$(env_value "$SERVER_ENV" EDGE_BUNDLER_HMAC_SECRET)"
[[ "$edge_bundler_hmac" =~ ^[0-9a-f]{64}$ ]] \
  || fail "EDGE_BUNDLER_HMAC_SECRET deve conter 64 caracteres hexadecimais minusculos"
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?EDGE_BUNDLER_HMAC_SECRET[[:space:]]*=' "$STUDIO_ENV"; then
  fail "EDGE_BUNDLER_HMAC_SECRET nao pode constar em studio/.env"
fi
for hmac_key in NGINX_HMAC_SECRET INTERNAL_HMAC_SECRET HOST_AGENT_HMAC_SECRET STUDIO_GATEWAY_HMAC_SECRET PROJECTS_API_HMAC_SECRET ASSISTANT_EXECUTION_HMAC_SECRET ACCESS_ADMISSION_SECRET ACCESS_RATE_REDIS_PASSWORD; do
  hmac_value="$(env_value "$SERVER_ENV" "$hmac_key")"
  [[ "$edge_bundler_hmac" != "$hmac_value" ]] \
    || fail "EDGE_BUNDLER_HMAC_SECRET deve ser distinto de $hmac_key"
done
[[ "$edge_bundler_hmac" != "$studio_analytics_hmac" ]] \
  || fail "EDGE_BUNDLER_HMAC_SECRET deve ser distinto de STUDIO_ANALYTICS_HMAC_SECRET"

assistant_secrets_dir="$ROOT_DIR/studio/secrets/assistant"
assistant_exec_file="$assistant_secrets_dir/EXECUTION_HMAC_SECRET"
[[ -f "$assistant_exec_file" ]] \
  || fail "studio/secrets/assistant/EXECUTION_HMAC_SECRET ausente"
assistant_exec_file_value="$(tr -d '[:space:]' < "$assistant_exec_file")"
[[ "$assistant_exec_file_value" =~ ^[0-9a-f]{64}$ ]] \
  || fail "studio/secrets/assistant/EXECUTION_HMAC_SECRET deve conter 64 caracteres hexadecimais minusculos"
[[ "$assistant_exec_file_value" == "$assistant_execution_hmac" ]] \
  || fail "ASSISTANT_EXECUTION_HMAC_SECRET diverge entre servidor/.env e studio/secrets/assistant/EXECUTION_HMAC_SECRET"
for assistant_key_name in MASTER_KEY GATEWAY_KEY; do
  assistant_key_file="$assistant_secrets_dir/$assistant_key_name"
  [[ -f "$assistant_key_file" ]] \
    || fail "studio/secrets/assistant/$assistant_key_name ausente"
  assistant_key_value="$(tr -d '[:space:]' < "$assistant_key_file")"
  [[ "$assistant_exec_file_value" != "$assistant_key_value" ]] \
    || fail "ASSISTANT_EXECUTION_HMAC_SECRET deve ser distinto de $assistant_key_name"
done
ok "segredos de admissao e Redis estao presentes, validos e distintos"

key_authorizer_password="$(env_value "$SERVER_ENV" KEY_AUTHORIZER_DB_PASSWORD)"
[[ "$key_authorizer_password" =~ ^[A-Za-z0-9_-]{32,128}$ ]] \
  || fail "KEY_AUTHORIZER_DB_PASSWORD ausente ou fora do formato esperado"

logflare_public="$(env_value "$ANALYTICS_ENV" LOGFLARE_PUBLIC_ACCESS_TOKEN)"
logflare_private="$(env_value "$ANALYTICS_ENV" LOGFLARE_PRIVATE_ACCESS_TOKEN)"
logflare_encryption="$(env_value "$ANALYTICS_ENV" LOGFLARE_DB_ENCRYPTION_KEY)"
studio_logflare_private="$(env_value "$STUDIO_ANALYTICS_ENV" LOGFLARE_PRIVATE_ACCESS_TOKEN)"
[[ ${#logflare_public} -ge 32 ]] \
  || fail "LOGFLARE_PUBLIC_ACCESS_TOKEN ausente ou curto"
[[ ${#logflare_private} -ge 32 ]] \
  || fail "LOGFLARE_PRIVATE_ACCESS_TOKEN ausente ou curto"
[[ "$logflare_public" != "$logflare_private" ]] \
  || fail "tokens publico e privado do Logflare devem ser distintos"
[[ "$logflare_private" == "$studio_logflare_private" ]] \
  || fail "LOGFLARE_PRIVATE_ACCESS_TOKEN diverge entre servidor e Studio"
[[ "$logflare_encryption" =~ ^[A-Za-z0-9+/]{43}=$ ]] \
  || fail "LOGFLARE_DB_ENCRYPTION_KEY deve ser uma chave Base64 de 32 bytes"
ok "tokens do Supabase Analytics estao presentes, distintos e consistentes"

shopt -s nullglob
for project_env in "$SERVER_DIR"/projects/*/.env; do
  project_dir="$(dirname "$project_env")"
  project_name="$(basename "$project_dir")"
  for key in PROJECT_UUID ANON_KEY_PROJETO SERVICE_ROLE_KEY_PROJETO \
    JWT_SECRET_PROJETO API_GATEWAY_TOKEN_PROJETO; do
    [[ -n "$(env_value "$project_env" "$key")" ]] \
      || fail "$project_name: $key ausente"
  done

  gateway_token="$(env_value "$project_env" API_GATEWAY_TOKEN_PROJETO)"
  [[ "$gateway_token" =~ ^[0-9a-f]{64}$ ]] \
    || fail "$project_name: API_GATEWAY_TOKEN_PROJETO fora do formato esperado"

  project_uuid="$(env_value "$project_env" PROJECT_UUID)"
  jwt_secret="$(env_value "$project_env" JWT_SECRET_PROJETO)"
  anon_key="$(env_value "$project_env" ANON_KEY_PROJETO)"
  service_key="$(env_value "$project_env" SERVICE_ROLE_KEY_PROJETO)"
  [[ "$project_uuid" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] \
    || fail "$project_name: PROJECT_UUID fora do formato esperado"
  [[ "$jwt_secret" =~ ^[A-Za-z0-9_-]{43}=?$ ]] \
    || fail "$project_name: JWT_SECRET_PROJETO fora do formato esperado"
  [[ "$anon_key" =~ ^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$ ]] \
    || fail "$project_name: anon key não é JWT canônico"
  [[ "$service_key" =~ ^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$ ]] \
    || fail "$project_name: service role não é JWT canônico"

  nginx_config="$project_dir/nginx/nginx_${project_name}.conf"
  [[ -f "$nginx_config" ]] || fail "$project_name: configuração Nginx ausente"
  grep -Fq '${SERVICE_ROLE_KEY_PROJETO}' "$nginx_config" \
    || fail "$project_name: placeholder runtime da service role ausente no Nginx"
  grep -Fq '${ANON_KEY_PROJETO}' "$nginx_config" \
    || fail "$project_name: placeholder runtime da anon key ausente no Nginx"
  grep -Fq '${API_GATEWAY_TOKEN_PROJETO}' "$nginx_config" \
    || fail "$project_name: placeholder runtime do token do gateway ausente no Nginx"
  if grep -Fq "$service_key" "$nginx_config" \
    || grep -Fq "$anon_key" "$nginx_config" \
    || grep -Fq "$gateway_token" "$nginx_config"; then
    fail "$project_name: chave secreta foi incorporada na configuração Nginx"
  fi
  ok "$project_name: chaves e templates consistentes"
done

ok "verificação concluída sem expor valores secretos"
