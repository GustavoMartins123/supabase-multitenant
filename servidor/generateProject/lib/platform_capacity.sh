#!/usr/bin/env bash

platform_capacity_error() {
    echo "Erro: $*" >&2
    return 1
}

PLATFORM_BASELINE_REFERENCE_CPUS=20
PLATFORM_CPU_SCALED_MIN_PERCENT=75

PLATFORM_LIMIT_HEADROOM_PERCENT=100

PLATFORM_LIMIT_FLOOR_MIB=128
PLATFORM_LIMIT_FLOOR_PIDS=128

PLATFORM_CPU_SHARE_UNIT=256

PLATFORM_SERVICE_CONTAINER=(
    "analytics:supabase-analytics"
    "supavisor:supabase-pooler"
    "realtime:realtime-dev.supabase-realtime"
    "studio:supabase-studio"
    "storage:supabase-storage-global"
    "postgres-meta:postgres-meta-global"
    "studio-nginx:nginx"
    "vector:supabase-vector-global"
    "projects-api:projects-api"
    "authelia:authelia"
    "edge-functions:supabase-edge-functions"
    "traffic-redis:traffic-redis"
    "key-authorizer:key-authorizer"
    "client-configuration:client-configuration"
    "storage-data-plane:shared-storage-data-plane"
    "storage-vector-proxy:supabase-storage-vector-proxy"
    "imgproxy:supabase-imgproxy-global"
    "traefik:traefik-traefik-1"
    "geoip:traefik-geoip-api-1"
    "traefik-config:supabase-traefik-config-watcher"
    "deny-service:traefik-deny-service"
    "template-service:servidor-template-service-1"
    "edge-bundler:servidor-edge-bundler-1"
    "redis-sessions:studio-redis-sessions-1"
    "studio-assistant:studio-studio-assistant-1"
)

PLATFORM_SERVICE_COMPOSE=(
    "analytics:servidor:analytics"
    "supavisor:servidor:supavisor"
    "realtime:servidor:realtime"
    "storage:servidor:storage"
    "vector:servidor:vector"
    "edge-functions:servidor:functions"
    "imgproxy:servidor:imgproxy"
    "storage-data-plane:servidor:storage-data-plane"
    "storage-vector-proxy:servidor:storage-vector-proxy"
    "projects-api:api:projects-api"
    "traffic-redis:api:traffic-redis"
    "key-authorizer:api:key-authorizer"
    "client-configuration:api:client-configuration"
    "postgres-meta:api:postgres-meta-global"
    "template-service:api:template-service"
    "edge-bundler:api:edge-bundler"
    "studio:studio:studio"
    "studio-nginx:studio:nginx"
    "authelia:studio:authelia"
    "redis-sessions:studio:redis-sessions"
    "studio-assistant:studio:studio-assistant"
    "traefik:traefik:traefik"
    "geoip:traefik:geoip-api"
    "traefik-config:traefik:traefik-config-watcher"
    "deny-service:traefik:deny-service"
)

PLATFORM_CPU_SCALED_SERVICES=(analytics realtime supavisor studio-nginx)

PLATFORM_STUDIO_SERVICES=(studio studio-nginx authelia redis-sessions studio-assistant)

PLATFORM_SHARED_BASELINE_MIB=(
    "analytics:592"
    "supavisor:227"
    "realtime:334"
    "studio:256"
    "storage:214"
    "postgres-meta:162"
    "studio-nginx:128"
    "vector:34"
    "projects-api:78"
    "authelia:192"
    "edge-functions:155"
    "traffic-redis:384"
    "key-authorizer:63"
    "client-configuration:64"
    "storage-data-plane:21"
    "storage-vector-proxy:21"
    "imgproxy:96"
    "traefik:60"
    "geoip:18"
    "traefik-config:35"
    "deny-service:13"
    "template-service:48"
    "edge-bundler:128"
    "redis-sessions:384"
    "studio-assistant:192"
)

PLATFORM_SHARED_PER_PROJECT_MIB=(
    "realtime:24"
    "supavisor:12"
    "storage:8"
)

PLATFORM_SHARED_CPU_WEIGHT=(
    "supavisor:8"
    "traffic-redis:6"
    "traefik:6"
    "key-authorizer:6"
    "realtime:5"
    "storage:4"
    "storage-data-plane:4"
    "studio:4"
    "studio-nginx:4"
    "projects-api:4"
    "client-configuration:4"
    "redis-sessions:4"
    "authelia:3"
    "edge-functions:3"
    "postgres-meta:2"
    "storage-vector-proxy:2"
    "template-service:2"
    "edge-bundler:2"
    "imgproxy:2"
    "studio-assistant:2"
    "geoip:2"
    "traefik-config:2"
    "deny-service:2"
    "analytics:2"
    "vector:1"
)

PLATFORM_SHARED_PIDS_BASELINE=(
    "analytics:92"
    "supavisor:72"
    "realtime:65"
    "edge-functions:48"
    "edge-bundler:48"
    "storage-data-plane:28"
    "storage-vector-proxy:24"
    "vector:29"
    "authelia:25"
    "studio:24"
    "studio-assistant:24"
    "postgres-meta:24"
    "studio-nginx:40"
    "storage:19"
    "imgproxy:14"
    "projects-api:12"
    "template-service:12"
    "traffic-redis:64"
    "redis-sessions:64"
    "key-authorizer:12"
    "client-configuration:12"
    "traefik:24"
    "geoip:8"
    "traefik-config:7"
    "deny-service:21"
)

PLATFORM_PG_CONTROL_ROLES=(
    "platform_app:20:4"
    "key_authorizer:10:2"
    "platform_reader:5:1"
    "platform_meta_admin:5:1"
    "host_agent_rw:10:0"
    "meta_guest:5:0"
)
PLATFORM_PG_SYSTEM_CONNECTIONS=20
PLATFORM_PG_POOL_PER_PROJECT=40
PLATFORM_PG_TENANT_TOOLS_PER_PROJECT=4
PLATFORM_PG_TENANT_TOOLS_MAX_TENANTS=16

platform_validate_profile() {
    case "$1" in
        single-node|split-node-server|split-node-studio) return 0 ;;
        *)
            platform_capacity_error "DEPLOYMENT_PROFILE invalido: $1 (use single-node, split-node-server ou split-node-studio)"
            return 1
            ;;
    esac
}

platform_is_studio_service() {
    local service="$1" item
    for item in "${PLATFORM_STUDIO_SERVICES[@]}"; do
        [ "$item" = "$service" ] && return 0
    done
    return 1
}

platform_service_in_profile() {
    local service="$1" profile="${2:-single-node}"
    case "$profile" in
        single-node) return 0 ;;
        split-node-server)
            platform_is_studio_service "$service" && return 1 || return 0
            ;;
        split-node-studio)
            platform_is_studio_service "$service" && return 0 || return 1
            ;;
        *) return 1 ;;
    esac
}

platform_active_service_count() {
    local profile="${1:-single-node}" entry service count=0
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        service="${entry%%:*}"
        platform_service_in_profile "$service" "$profile" && count=$(( count + 1 ))
    done
    printf '%s' "$count"
}

platform_container_cgroup() {
    local container="$1" id base
    command -v docker >/dev/null 2>&1 || return 1
    id="$(docker inspect -f '{{.Id}}' "$container" 2>/dev/null)" || return 1
    [ -n "$id" ] || return 1
    for base in \
        "/sys/fs/cgroup/system.slice/docker-$id.scope" \
        "/sys/fs/cgroup/docker/$id" \
        "/sys/fs/cgroup/memory/docker/$id"; do
        [ -r "$base/memory.stat" ] && { printf '%s' "$base"; return 0; }
    done
    return 1
}

platform_container_peak_mib() {
    local container="$1" base peak limit
    base="$(platform_container_cgroup "$container")" || return 1
    if [ -r "$base/memory.peak" ]; then
        peak="$(awk '{printf "%d", int($1/1048576)}' "$base/memory.peak")"
    else
        peak="$(awk '/^anon /{printf "%d", int($2/1048576); found=1} END{exit !found}' \
            "$base/memory.stat")" || return 1
    fi
    [ -n "$peak" ] && [ "$peak" -gt 0 ] || return 1

    limit="$(docker inspect -f '{{.HostConfig.Memory}}' "$container" 2>/dev/null)"
    if [ -n "$limit" ] && [ "$limit" -gt 0 ]; then
        limit=$(( limit / 1048576 ))
        [ "$peak" -ge $(( limit * 95 / 100 )) ] && return 1
    fi
    printf '%s' "$peak"
}

platform_container_peak_pids() {
    local container="$1" base peak limit
    base="$(platform_container_cgroup "$container")" || return 1
    if [ -r "$base/pids.peak" ]; then
        peak="$(cat "$base/pids.peak")"
    else
        [ -r "$base/pids.current" ] || return 1
        peak="$(cat "$base/pids.current")"
    fi
    [ -n "$peak" ] && [ "$peak" -gt 0 ] || return 1

    limit="$(docker inspect -f '{{.HostConfig.PidsLimit}}' "$container" 2>/dev/null)"
    if [ -n "$limit" ] && [ "$limit" -gt 0 ] 2>/dev/null; then
        [ "$peak" -ge $(( limit * 95 / 100 )) ] && return 1
    fi
    printf '%s' "$peak"
}

platform_service_container() {
    local service="$1" entry
    for entry in "${PLATFORM_SERVICE_CONTAINER[@]}"; do
        [ "${entry%%:*}" = "$service" ] && { printf '%s' "${entry#*:}"; return 0; }
    done
    return 1
}

platform_service_baseline_mib() {
    local service="$1" host_cpus="${2:-0}" entry reference=0 measured container
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        [ "${entry%%:*}" = "$service" ] && reference="${entry#*:}"
    done
    [ "$reference" -gt 0 ] \
        || { platform_capacity_error "servico sem baseline de referencia: $service"; return 1; }

    local floor="$reference"
    if [ "$host_cpus" -gt 0 ]; then
        for entry in "${PLATFORM_CPU_SCALED_SERVICES[@]}"; do
            if [ "$entry" = "$service" ]; then
                floor=$(( reference * host_cpus / PLATFORM_BASELINE_REFERENCE_CPUS ))
                [ "$floor" -lt $(( reference * PLATFORM_CPU_SCALED_MIN_PERCENT / 100 )) ] \
                    && floor=$(( reference * PLATFORM_CPU_SCALED_MIN_PERCENT / 100 ))
                break
            fi
        done
    fi

    if container="$(platform_service_container "$service")"; then
        if measured="$(platform_container_peak_mib "$container")" \
            && [ "$measured" -gt "$floor" ]; then
            printf '%s' "$measured"
            return 0
        fi
    fi
    printf '%s' "$floor"
}

platform_service_baseline_source() {
    local service="$1" host_cpus="${2:-0}" container measured floor
    floor="$(platform_service_baseline_mib "$service" "$host_cpus")" || return 1
    if container="$(platform_service_container "$service")"; then
        if measured="$(platform_container_peak_mib "$container")" \
            && [ "$measured" -ge "$floor" ] && [ "$measured" -gt 0 ]; then
            printf 'medido'
            return 0
        fi
    fi
    printf 'referencia'
}

platform_detect_disk_mib() {
    local declared="${1:-auto}" path="${2:-.}" mib
    if [ "$declared" != "auto" ] && [ -n "$declared" ]; then
        case "${declared,,}" in
            *m) mib="$(platform_size_to_mib "$declared" 1)" ;;
            *g) mib="$(platform_size_to_mib "$declared" 1024)" ;;
            *t) mib="$(platform_size_to_mib "$declared" 1048576)" ;;
            *) platform_capacity_error "PLATFORM_HOST_DISK precisa de sufixo m, g ou t"; return 1 ;;
        esac
        [ -n "$mib" ] \
            || { platform_capacity_error "PLATFORM_HOST_DISK invalido: $declared"; return 1; }
        printf '%s' "$mib"
        return 0
    fi
    df -Pm "$path" 2>/dev/null | awk 'NR==2 {printf "%d", $4}'
}

platform_service_cpu_shares() {
    local service="$1" entry weight=0
    for entry in "${PLATFORM_SHARED_CPU_WEIGHT[@]}"; do
        [ "${entry%%:*}" = "$service" ] && weight="${entry#*:}"
    done
    [ "$weight" -gt 0 ] \
        || { platform_capacity_error "servico sem peso de CPU: $service"; return 1; }
    printf '%s' "$(( weight * PLATFORM_CPU_SHARE_UNIT ))"
}

platform_postgres_cpu_shares() {
    local share_percent="${1:-60}"
    case "$share_percent" in
        ''|*[!0-9]*|0) share_percent=60 ;;
    esac
    local shares=$(( 1024 * share_percent / 15 ))
    [ "$shares" -lt 2048 ] && shares=2048
    printf '%s' "$shares"
}

platform_service_pids() {
    local service="$1" _reserve_percent="$2" entry baseline=0 container measured
    for entry in "${PLATFORM_SHARED_PIDS_BASELINE[@]}"; do
        [ "${entry%%:*}" = "$service" ] && baseline="${entry#*:}"
    done
    [ "$baseline" -gt 0 ] \
        || { platform_capacity_error "servico sem baseline de PIDs: $service"; return 1; }

    if container="$(platform_service_container "$service")"; then
        if measured="$(platform_container_peak_pids "$container" 2>/dev/null)" \
            && [ -n "$measured" ] && [ "$measured" -gt "$baseline" ]; then
            baseline="$measured"
        fi
    fi

    local raw=$(( baseline * 4 ))
    [ "$raw" -lt "$PLATFORM_LIMIT_FLOOR_PIDS" ] && raw="$PLATFORM_LIMIT_FLOOR_PIDS"
    printf '%s' "$(( (raw + 15) / 16 * 16 ))"
}

platform_role_connection_limit() {
    local role="$1" projects="$2" entry minimum per_project
    for entry in "${PLATFORM_PG_CONTROL_ROLES[@]}"; do
        [ "${entry%%:*}" = "$role" ] || continue
        minimum="$(printf '%s' "$entry" | cut -d: -f2)"
        per_project="$(printf '%s' "$entry" | cut -d: -f3)"
        printf '%s' "$(( minimum + per_project * projects ))"
        return 0
    done
    platform_capacity_error "role sem orcamento de conexoes: $role"
    return 1
}

platform_control_connections() {
    local projects="$1" entry total=0 minimum per_project tool_tenants="$1"
    for entry in "${PLATFORM_PG_CONTROL_ROLES[@]}"; do
        minimum="$(printf '%s' "$entry" | cut -d: -f2)"
        per_project="$(printf '%s' "$entry" | cut -d: -f3)"
        total=$(( total + minimum + per_project * projects ))
    done
    [ "$tool_tenants" -le "$PLATFORM_PG_TENANT_TOOLS_MAX_TENANTS" ] \
        || tool_tenants="$PLATFORM_PG_TENANT_TOOLS_MAX_TENANTS"
    total=$(( total + tool_tenants * PLATFORM_PG_TENANT_TOOLS_PER_PROJECT ))
    printf '%s' "$total"
}

platform_env_value() {
    sed -n "s/^$1=//p" "$2" 2>/dev/null | head -1 | tr -d '\r"'"'"''
}

platform_env_int() {
    local raw="$1" default="$2" minimum="$3" maximum="$4"
    raw="${raw//$'\r'/}"
    raw="${raw//[[:space:]]/}"
    if [[ "$raw" =~ ^[0-9]+$ ]] && [ "$raw" -ge "$minimum" ] && [ "$raw" -le "$maximum" ]; then
        printf '%s' "$raw"
    else
        printf '%s' "$default"
    fi
}

platform_size_to_mib() {
    local declared="$1" multiplier="$2" lower number whole frac
    lower="${declared,,}"
    number="${lower%[mgt]}"
    [[ "$number" =~ ^([0-9]+)(\.([0-9]{1,2}))?$ ]] || return 1
    whole="${BASH_REMATCH[1]}"
    frac="${BASH_REMATCH[3]:-0}"
    while [ "${#frac}" -lt 2 ]; do frac="${frac}0"; done
    printf '%s' "$(( whole * multiplier + frac * multiplier / 100 ))"
}

platform_detect_memory_mib() {
    local declared="${1:-auto}"
    if [ "$declared" != "auto" ] && [ -n "$declared" ]; then
        local mib
        case "${declared,,}" in
            *m) mib="$(platform_size_to_mib "$declared" 1)" ;;
            *g) mib="$(platform_size_to_mib "$declared" 1024)" ;;
            *) platform_capacity_error "PLATFORM_HOST_MEMORY precisa de sufixo m ou g"; return 1 ;;
        esac
        [ -n "$mib" ] \
            || { platform_capacity_error "PLATFORM_HOST_MEMORY invalido: $declared"; return 1; }
        printf '%s' "$mib"
        return 0
    fi
    [ -r /proc/meminfo ] \
        || { platform_capacity_error "/proc/meminfo ilegivel; declare PLATFORM_HOST_MEMORY"; return 1; }
    awk '/^MemTotal:/ {printf "%d", $2/1024; exit}' /proc/meminfo
}

platform_detect_cpus() {
    local declared="${1:-auto}"
    if [ "$declared" != "auto" ] && [ -n "$declared" ]; then
        printf '%s' "$declared"
        return 0
    fi
    nproc 2>/dev/null || printf '1'
}

platform_shared_baseline_total() {
    local _reserve_percent="$1" host_cpus="${2:-0}" profile="${3:-single-node}"
    local entry service total=0 value
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        service="${entry%%:*}"
        platform_service_in_profile "$service" "$profile" || continue
        value="$(platform_service_baseline_mib "$service" "$host_cpus")" || return 1
        total=$(( total + value ))
    done
    printf '%s' "$total"
}

platform_shared_per_project_total() {
    local _reserve_percent="$1" entry total=0
    for entry in "${PLATFORM_SHARED_PER_PROJECT_MIB[@]}"; do
        total=$(( total + ${entry#*:} ))
    done
    printf '%s' "$total"
}

platform_service_limit_mib() {
    local service="$1" projects="$2" _reserve_percent="$3" host_cpus="${4:-0}"
    local allocatable_mib="${5:-${PLATFORM_CAP_ALLOCATABLE_MIB:-0}}"
    local profile="${6:-${PLATFORM_CAP_DEPLOYMENT_PROFILE:-single-node}}"
    local entry base=0 increment=0
    base="$(platform_service_baseline_mib "$service" "$host_cpus")" || return 1
    for entry in "${PLATFORM_SHARED_PER_PROJECT_MIB[@]}"; do
        [ "${entry%%:*}" = "$service" ] && increment="${entry#*:}"
    done
    [ "$base" -gt 0 ] \
        || { platform_capacity_error "servico sem baseline: $service"; return 1; }
    local raw=$(( (base + increment * projects) \
        * (100 + PLATFORM_LIMIT_HEADROOM_PERCENT) / 100 ))
    local floor="$PLATFORM_LIMIT_FLOOR_MIB"
    if [ "$allocatable_mib" -gt 0 ]; then
        local service_count
        service_count="$(platform_active_service_count "$profile")"
        [ "$service_count" -gt 0 ] || service_count=1
        local proportional_floor=$(( allocatable_mib / service_count ))
        floor="$proportional_floor"
    fi
    [ "$raw" -lt "$floor" ] && raw="$floor"
    printf '%s' "$(( (raw + 15) / 16 * 16 ))"
}

platform_service_memswap_mib() {
    local service="$1" memory="$2" entry declared=0
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        [ "${entry%%:*}" = "$service" ] && declared=1
    done
    [ "$declared" -eq 1 ] \
        || { platform_capacity_error "servico sem politica de swap: $service"; return 1; }
    case "$memory" in
        ''|*[!0-9]*|0)
            platform_capacity_error "limite de memoria invalido: $memory"
            return 1
            ;;
    esac
    printf '%s' "$(( memory * 2 ))"
}

platform_db_memswap_mib() {
    local memory="$1"
    case "$memory" in
        ''|*[!0-9]*|0)
            platform_capacity_error "limite de memoria do banco invalido: $memory"
            return 1
            ;;
    esac
    local swap=$(( memory * 3 / 2 ))
    [ "$swap" -le "$memory" ] && swap=$(( memory + 1 ))
    printf '%s' "$swap"
}

platform_beam_schedulers() {
    local service="$1" host_cpus="${2:-1}"
    case "$host_cpus" in
        ''|*[!0-9]*|0) host_cpus=1 ;;
    esac
    local n
    if [ "$service" = analytics ]; then
        n=$(( (host_cpus + 3) / 4 ))
        [ "$n" -lt 1 ] && n=1
    else
        n=$(( (host_cpus + 1) / 2 ))
        if [ "$host_cpus" -ge 2 ] && [ "$n" -lt 2 ]; then
            n=2
        elif [ "$n" -lt 1 ]; then
            n=1
        fi
    fi
    printf '%s' "$n"
}

platform_beam_erl_aflags() {
    local service="$1" host_cpus="${2:-1}" schedulers
    schedulers="$(platform_beam_schedulers "$service" "$host_cpus")"
    printf '%s' "-proto_dist inet_tcp +MBas aobf +MBlmbcs 512 +sbwt none +S ${schedulers}:${schedulers}"
}

platform_imgproxy_workers() {
    local host_cpus="${1:-1}"
    case "$host_cpus" in
        ''|*[!0-9]*|0) host_cpus=1 ;;
    esac
    local workers=$(( (host_cpus + 3) / 4 ))
    [ "$workers" -lt 1 ] && workers=1
    printf '%s' "$workers"
}

platform_imgproxy_max_src_resolution() {
    local memory_mib="$1"
    local mp=$(( (memory_mib * 55 / 100) / 8 ))
    [ "$mp" -lt 16 ] && mp=16
    printf '%s' "$mp"
}

platform_format_mib() {
    local mib="$1"
    if [ "$mib" -ge 1024 ]; then
        printf '%d,%01d GiB' "$((mib / 1024))" "$(( (mib % 1024) * 10 / 1024 ))"
    else
        printf '%d MiB' "$mib"
    fi
}

platform_resolve_profile() {
    local root_env="$1" profile
    profile="${DEPLOYMENT_PROFILE:-$(platform_env_value DEPLOYMENT_PROFILE "$root_env")}"
    profile="${profile//$'\r'/}"
    profile="${profile//[[:space:]]/}"
    profile="${profile:-single-node}"
    platform_validate_profile "$profile" || return 1
    printf '%s' "$profile"
}

platform_compute_capacity() {
    local root_env="$1"
    [ -f "$root_env" ] || { platform_capacity_error ".env raiz ausente: $root_env"; return 1; }

    local profile
    profile="$(platform_resolve_profile "$root_env")" || return 1
    PLATFORM_CAP_DEPLOYMENT_PROFILE="$profile"

    local reserve host_declared cpus_declared postgres_share_raw work_mem_nodes
    reserve="$(platform_env_value PLATFORM_RESERVE_PERCENT "$root_env")"
    reserve="${reserve:-25}"
    host_declared="$(platform_env_value PLATFORM_HOST_MEMORY "$root_env")"
    host_declared="${host_declared:-auto}"
    cpus_declared="$(platform_env_value PLATFORM_HOST_CPUS "$root_env")"
    cpus_declared="${cpus_declared:-auto}"
    postgres_share_raw="$(platform_env_value PLATFORM_POSTGRES_SHARE_PERCENT "$root_env")"
    postgres_share_raw="${postgres_share_raw//$'\r'/}"
    postgres_share_raw="${postgres_share_raw//[[:space:]]/}"
    work_mem_nodes="$(platform_env_value PLATFORM_WORK_MEM_NODES "$root_env")"
    work_mem_nodes="${work_mem_nodes:-2}"
    local active_percent
    active_percent="$(platform_env_value PLATFORM_ACTIVE_CONNECTION_PERCENT "$root_env")"
    active_percent="$(platform_env_int "$active_percent" 25 5 100)"
    PLATFORM_CAP_ACTIVE_PERCENT="$active_percent"
    local disk_declared disk_path
    disk_declared="$(platform_env_value PLATFORM_HOST_DISK "$root_env")"
    disk_declared="${disk_declared:-auto}"
    disk_path="$(dirname "$root_env")"

    reserve="$(platform_env_int "$reserve" 25 10 60)"

    local default_pg_share=60
    [ "$profile" = split-node-server ] && default_pg_share=75
    local postgres_share
    if [ -z "$postgres_share_raw" ] || [ "${postgres_share_raw,,}" = "auto" ]; then
        postgres_share="$default_pg_share"
    else
        postgres_share="$(platform_env_int "$postgres_share_raw" "$default_pg_share" 20 85)"
    fi
    PLATFORM_CAP_POSTGRES_SHARE_PERCENT="$postgres_share"

    PLATFORM_CAP_RESERVE_PERCENT="$reserve"
    local degraded=""
    PLATFORM_CAP_HOST_MIB="$(platform_detect_memory_mib "$host_declared" 2>/dev/null)" || true
    case "$PLATFORM_CAP_HOST_MIB" in
        ''|*[!0-9]*|0)
            PLATFORM_CAP_HOST_MIB=4096
            degraded="memoria do host nao detectada (assumido 4096 MiB)"
            ;;
    esac
    PLATFORM_CAP_HOST_CPUS="$(platform_detect_cpus "$cpus_declared")"
    PLATFORM_CAP_RESERVED_MIB=$(( PLATFORM_CAP_HOST_MIB * reserve / 100 ))
    PLATFORM_CAP_ALLOCATABLE_MIB=$(( PLATFORM_CAP_HOST_MIB - PLATFORM_CAP_RESERVED_MIB ))

    local allocatable_centi
    allocatable_centi=$(( PLATFORM_CAP_HOST_CPUS * 100 * (100 - reserve) / 100 ))
    PLATFORM_CAP_ALLOCATABLE_CPUS=$(( allocatable_centi / 100 ))

    local shared_base
    shared_base="$(platform_shared_baseline_total "$reserve" "$PLATFORM_CAP_HOST_CPUS" "$profile")" || return 1

    PLATFORM_CAP_DISK_MIB="$(platform_detect_disk_mib "$disk_declared" "$disk_path" 2>/dev/null)" || true
    case "$PLATFORM_CAP_DISK_MIB" in
        ''|*[!0-9]*|0)
            PLATFORM_CAP_DISK_MIB=20480
            degraded="${degraded:+$degraded; }disco nao detectado (assumido 20480 MiB)"
            ;;
    esac
    PLATFORM_CAP_DISK_RESERVED_MIB=$(( PLATFORM_CAP_DISK_MIB * reserve / 100 ))
    PLATFORM_CAP_DISK_ALLOCATABLE_MIB=$(( PLATFORM_CAP_DISK_MIB - PLATFORM_CAP_DISK_RESERVED_MIB ))

    if [ "$profile" = split-node-studio ]; then
        PLATFORM_CAP_SHARED_TOTAL_MIB="$shared_base"
        if [ "$shared_base" -gt "$PLATFORM_CAP_ALLOCATABLE_MIB" ]; then
            degraded="${degraded:+$degraded; }servicos do Studio excedem a memoria alocavel do no"
        fi
        PLATFORM_CAP_POSTGRES_MIB=0
        PLATFORM_CAP_DB_MEMSWAP_MIB=0
        PLATFORM_CAP_POSTGRES_CPU_SHARES=0
        PLATFORM_CAP_PROJECT_MIB=0
        PLATFORM_CAP_BY_MEMORY=0
        PLATFORM_CAP_BY_CONNECTIONS=0
        PLATFORM_CAP_BY_CPU=0
        PLATFORM_CAP_PROJECTS=0
        PLATFORM_CAP_BINDING="studio"
        PLATFORM_CAP_SHARED_BUFFERS_MIB=0
        PLATFORM_CAP_EFFECTIVE_CACHE_MIB=0
        PLATFORM_CAP_MAINTENANCE_MIB=0
        PLATFORM_CAP_WORK_MEM_MIB=0
        PLATFORM_CAP_WORK_MEM_NODES="$work_mem_nodes"
        PLATFORM_CAP_HASH_MEM_MULTIPLIER=2
        PLATFORM_CAP_PARALLEL_PER_GATHER=0
        PLATFORM_CAP_ALLOCATIONS_PER_CONNECTION=0
        PLATFORM_CAP_MAX_CONNECTIONS=0
        PLATFORM_CAP_ACTIVE_CONNECTIONS=0
        PLATFORM_CAP_REPLICATION_SLOTS=0
        PLATFORM_CAP_WAL_SENDERS=0
        PLATFORM_CAP_LOGICAL_WORKERS=0
        PLATFORM_CAP_AUTOVACUUM_WORKERS=0
        PLATFORM_CAP_MAX_PARALLEL_WORKERS=0
        PLATFORM_CAP_MAX_PARALLEL_MAINTENANCE=0
        PLATFORM_CAP_MAX_WORKER_PROCESSES=0
        PLATFORM_CAP_MAX_WAL_MIB=0
        PLATFORM_CAP_MIN_WAL_MIB=0
        PLATFORM_CAP_SLOT_WAL_KEEP_MIB=0
        PLATFORM_CAP_TEMP_FILE_LIMIT_MIB=0
        PLATFORM_CAP_PROJECT_DISK_MIB=0
        PLATFORM_CAP_CPU_OVERSUBSCRIBE_MAX="$(platform_env_int "$(platform_env_value PLATFORM_CPU_OVERSUBSCRIBE_MAX "$root_env")" 100 100 1000000)"
        PLATFORM_CAP_CPU_OVERSUBSCRIBE=100
        PLATFORM_CAP_CPU_FIT="proporcional (cpu_shares)"
        PLATFORM_CAP_DEGRADED="$degraded"
        return 0
    fi

    local project_ref_mem project_mib
    project_ref_mem="$(platform_env_value PLATFORM_PROJECT_REFERENCE_MEMORY "$root_env")"
    project_ref_mem="${project_ref_mem:-1g}"
    case "${project_ref_mem,,}" in
        *g) project_mib=$(( ${project_ref_mem%[gG]} * 1024 )) ;;
        *m) project_mib=${project_ref_mem%[mM]} ;;
        *) platform_capacity_error "PLATFORM_PROJECT_REFERENCE_MEMORY invalido: $project_ref_mem"; return 1 ;;
    esac
    PLATFORM_CAP_PROJECT_MIB="$project_mib"

    local shared_increment
    shared_increment="$(platform_shared_per_project_total "$reserve")"

    local work_mem_floor_mib=4 autovacuum=4
    PLATFORM_CAP_WORK_MEM_NODES="$work_mem_nodes"
    PLATFORM_CAP_AUTOVACUUM_WORKERS="$autovacuum"

    local hash_multiplier=2
    PLATFORM_CAP_HASH_MEM_MULTIPLIER="$hash_multiplier"

    local budget_for_rest postgres_budget shared_total capacity_by_memory projects
    budget_for_rest=$(( PLATFORM_CAP_ALLOCATABLE_MIB - shared_base ))
    if [ "$budget_for_rest" -le 0 ]; then
        degraded="${degraded:+$degraded; }camada compartilhada nao cabe no alocavel (limites compartilhados proporcionalmente menores)"
        shared_base=$(( PLATFORM_CAP_ALLOCATABLE_MIB * 60 / 100 ))
        budget_for_rest=$(( PLATFORM_CAP_ALLOCATABLE_MIB - shared_base ))
        postgres_budget=$(( budget_for_rest * postgres_share / 100 ))
        capacity_by_memory=0
        projects=1
    else
        postgres_budget=$(( budget_for_rest * postgres_share / 100 ))
        capacity_by_memory=$(( (budget_for_rest - postgres_budget) / (project_mib + shared_increment) ))
        [ "$capacity_by_memory" -lt 0 ] && capacity_by_memory=0
        projects="$capacity_by_memory"
    fi

    [ "$postgres_budget" -gt 0 ] || {
        degraded="${degraded:+$degraded; }orcamento do Postgres zerado (assumido 20% do alocavel)"
        postgres_budget=$(( PLATFORM_CAP_ALLOCATABLE_MIB * 20 / 100 ))
    }

    shared_total=$(( shared_base + shared_increment * projects ))
    if [ $(( shared_total + postgres_budget + projects * project_mib )) -gt "$PLATFORM_CAP_ALLOCATABLE_MIB" ]; then
        shared_total="$shared_base"
    fi

    PLATFORM_CAP_POSTGRES_MIB="$postgres_budget"
    PLATFORM_CAP_DB_MEMSWAP_MIB="$(platform_db_memswap_mib "$postgres_budget")" || return 1
    PLATFORM_CAP_POSTGRES_CPU_SHARES="$(platform_postgres_cpu_shares "$postgres_share")"
    PLATFORM_CAP_SHARED_TOTAL_MIB="$shared_total"
    PLATFORM_CAP_BY_MEMORY="$capacity_by_memory"

    local shared_buffers_mib maintenance_mib effective_cache_mib
    local max_connections work_mem_mib available_for_sorts active_connections
    shared_buffers_mib=$(( postgres_budget * 25 / 100 ))
    maintenance_mib=$(( postgres_budget / 16 ))
    [ "$maintenance_mib" -gt 1024 ] && maintenance_mib=1024
    [ "$maintenance_mib" -lt 64 ] && maintenance_mib=64

    if [ "$profile" = split-node-server ]; then
        effective_cache_mib=$(( PLATFORM_CAP_HOST_MIB * 72 / 100 ))
    else
        effective_cache_mib=$(( PLATFORM_CAP_HOST_MIB * 55 / 100 ))
    fi
    [ "$effective_cache_mib" -lt "$shared_buffers_mib" ] && effective_cache_mib="$shared_buffers_mib"

    available_for_sorts=$(( postgres_budget - shared_buffers_mib - maintenance_mib * autovacuum ))
    if [ "$available_for_sorts" -le 0 ]; then
        degraded="${degraded:+$degraded; }orcamento do Postgres comprimido (shared_buffers/manutencao minimos)"
        shared_buffers_mib=$(( postgres_budget / 4 ))
        [ "$shared_buffers_mib" -lt 32 ] && shared_buffers_mib=32
        maintenance_mib=$(( postgres_budget / 16 ))
        [ "$maintenance_mib" -lt 16 ] && maintenance_mib=16
        available_for_sorts=$(( postgres_budget - shared_buffers_mib - maintenance_mib * autovacuum ))
        [ "$available_for_sorts" -gt 0 ] || available_for_sorts=32
    fi

    local parallel_per_gather=2
    [ "$projects" -gt 8 ] && parallel_per_gather=1
    PLATFORM_CAP_PARALLEL_PER_GATHER="$parallel_per_gather"

    local allocations_per_connection=$(( work_mem_nodes \
        * (1 + parallel_per_gather) * hash_multiplier ))
    PLATFORM_CAP_ALLOCATIONS_PER_CONNECTION="$allocations_per_connection"

    while [ "$projects" -gt 0 ]; do
        max_connections=$(( $(platform_control_connections "$projects") \
            + PLATFORM_PG_SYSTEM_CONNECTIONS \
            + projects * PLATFORM_PG_POOL_PER_PROJECT ))
        active_connections=$(( max_connections * active_percent / 100 ))
        [ "$active_connections" -lt 1 ] && active_connections=1
        work_mem_mib=$(( available_for_sorts \
            / (active_connections * allocations_per_connection) ))
        [ "$work_mem_mib" -ge "$work_mem_floor_mib" ] && break
        projects=$(( projects - 1 ))
    done
    if [ "$projects" -eq 0 ]; then
        degraded="${degraded:+$degraded; }piso de work_mem nao alcancavel (iniciando com 1 projeto e work_mem minimo)"
        projects=1
        max_connections=$(( $(platform_control_connections "$projects") \
            + PLATFORM_PG_SYSTEM_CONNECTIONS \
            + projects * PLATFORM_PG_POOL_PER_PROJECT ))
        active_connections=$(( max_connections * active_percent / 100 ))
        [ "$active_connections" -lt 1 ] && active_connections=1
        work_mem_mib=$(( available_for_sorts \
            / (active_connections * allocations_per_connection) ))
        [ "$work_mem_mib" -ge 1 ] || work_mem_mib=1
    fi
    PLATFORM_CAP_DEGRADED="$degraded"

    PLATFORM_CAP_SHARED_BUFFERS_MIB="$shared_buffers_mib"
    PLATFORM_CAP_EFFECTIVE_CACHE_MIB="$effective_cache_mib"
    PLATFORM_CAP_MAINTENANCE_MIB="$maintenance_mib"
    PLATFORM_CAP_WORK_MEM_MIB="$work_mem_mib"
    PLATFORM_CAP_MAX_CONNECTIONS="$max_connections"
    PLATFORM_CAP_ACTIVE_CONNECTIONS="$active_connections"
    PLATFORM_CAP_BY_CONNECTIONS="$projects"

    PLATFORM_CAP_REPLICATION_SLOTS=$(( projects + projects * reserve / 100 + 4 ))
    PLATFORM_CAP_WAL_SENDERS=$(( PLATFORM_CAP_REPLICATION_SLOTS + 8 ))
    PLATFORM_CAP_LOGICAL_WORKERS=$(( PLATFORM_CAP_REPLICATION_SLOTS / 2 ))
    [ "$PLATFORM_CAP_LOGICAL_WORKERS" -lt 4 ] && PLATFORM_CAP_LOGICAL_WORKERS=4

    PLATFORM_CAP_PROJECTS="$projects"
    if [ "$PLATFORM_CAP_BY_CONNECTIONS" -lt "$PLATFORM_CAP_BY_MEMORY" ]; then
        PLATFORM_CAP_BINDING="work_mem"
    else
        PLATFORM_CAP_BINDING="memoria"
    fi

    local cpu_max_oversubscribe
    cpu_max_oversubscribe="$(platform_env_value PLATFORM_CPU_OVERSUBSCRIBE_MAX "$root_env")"
    cpu_max_oversubscribe="$(platform_env_int "$cpu_max_oversubscribe" 100 100 1000000)"
    PLATFORM_CAP_CPU_OVERSUBSCRIBE_MAX="$cpu_max_oversubscribe"
    PLATFORM_CAP_CPU_OVERSUBSCRIBE=100
    PLATFORM_CAP_CPU_FIT="proporcional (cpu_shares)"
    PLATFORM_CAP_BY_CPU="$PLATFORM_CAP_PROJECTS"

    PLATFORM_CAP_MAX_WAL_MIB=$(( PLATFORM_CAP_DISK_ALLOCATABLE_MIB / 32 ))
    [ "$PLATFORM_CAP_MAX_WAL_MIB" -gt 16384 ] && PLATFORM_CAP_MAX_WAL_MIB=16384
    [ "$PLATFORM_CAP_MAX_WAL_MIB" -lt 1024 ] && PLATFORM_CAP_MAX_WAL_MIB=1024
    PLATFORM_CAP_MIN_WAL_MIB=$(( PLATFORM_CAP_MAX_WAL_MIB / 4 ))
    PLATFORM_CAP_SLOT_WAL_KEEP_MIB=$(( PLATFORM_CAP_MAX_WAL_MIB / 2 ))

    local disk_for_temp
    disk_for_temp=$(( (PLATFORM_CAP_DISK_ALLOCATABLE_MIB - PLATFORM_CAP_MAX_WAL_MIB) / 4 ))
    PLATFORM_CAP_TEMP_FILE_LIMIT_MIB=$(( disk_for_temp / active_connections ))
    [ "$PLATFORM_CAP_TEMP_FILE_LIMIT_MIB" -lt 64 ] && PLATFORM_CAP_TEMP_FILE_LIMIT_MIB=64
    [ "$PLATFORM_CAP_TEMP_FILE_LIMIT_MIB" -gt 8192 ] && PLATFORM_CAP_TEMP_FILE_LIMIT_MIB=8192

    local disk_for_projects
    disk_for_projects=$(( PLATFORM_CAP_DISK_ALLOCATABLE_MIB - PLATFORM_CAP_MAX_WAL_MIB - disk_for_temp ))
    PLATFORM_CAP_PROJECT_DISK_MIB=$(( disk_for_projects / (PLATFORM_CAP_PROJECTS > 0 ? PLATFORM_CAP_PROJECTS : 1) ))

    PLATFORM_CAP_AUTOVACUUM_WORKERS=$(( (PLATFORM_CAP_PROJECTS + 2) / 3 ))
    [ "$PLATFORM_CAP_AUTOVACUUM_WORKERS" -lt 4 ] && PLATFORM_CAP_AUTOVACUUM_WORKERS=4
    [ "$PLATFORM_CAP_AUTOVACUUM_WORKERS" -gt 8 ] && PLATFORM_CAP_AUTOVACUUM_WORKERS=8

    PLATFORM_CAP_MAX_PARALLEL_WORKERS=$(( PLATFORM_CAP_ALLOCATABLE_CPUS / 4 ))
    [ "$PLATFORM_CAP_MAX_PARALLEL_WORKERS" -lt 2 ] && PLATFORM_CAP_MAX_PARALLEL_WORKERS=2
    PLATFORM_CAP_MAX_PARALLEL_MAINTENANCE=$(( PLATFORM_CAP_MAX_PARALLEL_WORKERS / 2 ))
    [ "$PLATFORM_CAP_MAX_PARALLEL_MAINTENANCE" -lt 1 ] && PLATFORM_CAP_MAX_PARALLEL_MAINTENANCE=1
    PLATFORM_CAP_MAX_WORKER_PROCESSES=$(( PLATFORM_CAP_MAX_PARALLEL_WORKERS \
        + PLATFORM_CAP_LOGICAL_WORKERS + 4 ))
    return 0
}

platform_render_postgres_conf() {
    local root_env="$1" output="$2"
    platform_compute_capacity "$root_env" || return 1
    if [ "$PLATFORM_CAP_DEPLOYMENT_PROFILE" = split-node-studio ]; then
        platform_capacity_error "split-node-studio nao hospeda Postgres"
        return 1
    fi

    local temporary
    temporary="$(mktemp "${output}.XXXXXX")" || return 1
    {
        printf '# Gerado por lib/platform_capacity.sh — NAO EDITE A MAO.\n'
        printf '# Regenere com: bash lib/platform_capacity.sh --render-postgres <root_env> <saida>\n'
        printf '# Perfil: %s. Host medido: %s MiB, %s nucleos. Folga de %s%%. Teto informativo: %s projetos (%s).\n\n' \
            "$PLATFORM_CAP_DEPLOYMENT_PROFILE" "$PLATFORM_CAP_HOST_MIB" \
            "$PLATFORM_CAP_HOST_CPUS" "$PLATFORM_CAP_RESERVE_PERCENT" \
            "$PLATFORM_CAP_PROJECTS" "$PLATFORM_CAP_BINDING"

        printf '# --- exigem RESTART: provisionados no teto ---\n'
        printf 'max_connections = %s\n' "$PLATFORM_CAP_MAX_CONNECTIONS"
        printf 'shared_buffers = %sMB\n' "$PLATFORM_CAP_SHARED_BUFFERS_MIB"
        printf 'max_worker_processes = %s\n' "$PLATFORM_CAP_MAX_WORKER_PROCESSES"
        printf 'max_replication_slots = %s\n' "$PLATFORM_CAP_REPLICATION_SLOTS"
        printf 'max_wal_senders = %s\n' "$PLATFORM_CAP_WAL_SENDERS"
        printf 'autovacuum_max_workers = %s\n\n' "$PLATFORM_CAP_AUTOVACUUM_WORKERS"

        printf '# --- aceitam reload: ajustaveis a quente conforme projetos entram ---\n'
        printf 'work_mem = %sMB\n' "$PLATFORM_CAP_WORK_MEM_MIB"
        printf 'maintenance_work_mem = %sMB\n' "$PLATFORM_CAP_MAINTENANCE_MIB"
        printf 'temp_file_limit = %sMB\n' "$PLATFORM_CAP_TEMP_FILE_LIMIT_MIB"
        printf 'max_wal_size = %sMB\n' "$PLATFORM_CAP_MAX_WAL_MIB"
        printf 'min_wal_size = %sMB\n' "$PLATFORM_CAP_MIN_WAL_MIB"
        printf 'max_slot_wal_keep_size = %sMB\n' "$PLATFORM_CAP_SLOT_WAL_KEEP_MIB"
        printf 'effective_cache_size = %sMB\n' "$PLATFORM_CAP_EFFECTIVE_CACHE_MIB"
        printf 'max_parallel_workers = %s\n' "$PLATFORM_CAP_MAX_PARALLEL_WORKERS"
        printf 'max_parallel_workers_per_gather = %s\n' "$PLATFORM_CAP_PARALLEL_PER_GATHER"
        printf 'max_parallel_maintenance_workers = %s\n' "$PLATFORM_CAP_MAX_PARALLEL_MAINTENANCE"
    } > "$temporary" || { rm -f "$temporary"; return 1; }
    chmod 644 "$temporary"
    mv "$temporary" "$output"
}

platform_render_service_runtime_env() {
    local service="$1" memory="$2" host_cpus="$3"
    case "$service" in
        analytics|realtime|supavisor)
            printf '    environment:\n'
            printf '      ERL_AFLAGS: "%s"\n' "$(platform_beam_erl_aflags "$service" "$host_cpus")"
            ;;
        storage)
            printf '    environment:\n'
            printf '      NODE_OPTIONS: "--require /etc/storage/imgproxy-signer.cjs --max-old-space-size=%s"\n' \
                "$(( memory * 70 / 100 ))"
            printf '      MALLOC_ARENA_MAX: "2"\n'
            ;;
        studio)
            printf '    environment:\n'
            printf '      NODE_OPTIONS: "--require=/usr/local/lib/studio-logflare-hmac.cjs --max-old-space-size=%s"\n' \
                "$(( memory * 70 / 100 ))"
            printf '      MALLOC_ARENA_MAX: "2"\n'
            ;;
        studio-assistant)
            printf '    environment:\n'
            printf '      NODE_OPTIONS: "--max-old-space-size=%s"\n' \
                "$(( memory * 70 / 100 ))"
            printf '      MALLOC_ARENA_MAX: "2"\n'
            ;;
        traefik|authelia)
            printf '    environment:\n'
            printf '      GOMEMLIMIT: "%sMiB"\n' "$(( memory * 80 / 100 ))"
            ;;
        imgproxy)
            printf '    environment:\n'
            printf '      GOMEMLIMIT: "%sMiB"\n' "$(( memory * 45 / 100 ))"
            printf '      MALLOC_ARENA_MAX: "2"\n'
            printf '      IMGPROXY_WORKERS: "%s"\n' "$(platform_imgproxy_workers "$host_cpus")"
            printf '      IMGPROXY_MAX_SRC_RESOLUTION: "%s"\n' "$(platform_imgproxy_max_src_resolution "$memory")"
            ;;
    esac
}

platform_render_compose_override() {
    local root_env="$1" target="$2" output="$3"
    platform_compute_capacity "$root_env" || return 1

    if [ "$PLATFORM_CAP_DEPLOYMENT_PROFILE" = split-node-server ] && [ "$target" = studio ]; then
        platform_capacity_error "split-node-server nao gera override do studio"
        return 1
    fi
    if [ "$PLATFORM_CAP_DEPLOYMENT_PROFILE" = split-node-studio ] && [ "$target" != studio ]; then
        platform_capacity_error "split-node-studio gera apenas override do studio"
        return 1
    fi

    local entry service file compose_name memory swap cpu_shares pids temporary any=0
    temporary="$(mktemp "${output}.XXXXXX")" || return 1
    {
        printf '# Gerado por lib/platform_capacity.sh — NAO EDITE A MAO.\n'
        printf '# Perfil: %s. Limites derivados deste host: %s MiB, %s nucleos, folga %s%%.\n' \
            "$PLATFORM_CAP_DEPLOYMENT_PROFILE" "$PLATFORM_CAP_HOST_MIB" \
            "$PLATFORM_CAP_HOST_CPUS" "$PLATFORM_CAP_RESERVE_PERCENT"
        printf '# Regenere com: bash lib/platform_capacity.sh --render-compose <root_env> %s <saida>\n' "$target"
        printf 'services:\n'

        if [ "$target" = servidor ]; then
            printf '  db:\n'
            printf '    mem_limit: %sm\n' "$PLATFORM_CAP_POSTGRES_MIB"
            printf '    memswap_limit: %sm\n' "$PLATFORM_CAP_DB_MEMSWAP_MIB"
            printf '    cpu_shares: %s\n' "$PLATFORM_CAP_POSTGRES_CPU_SHARES"
            printf '    pids_limit: %s\n' \
                "$(( (PLATFORM_CAP_MAX_CONNECTIONS \
                    + PLATFORM_CAP_MAX_WORKER_PROCESSES \
                    + PLATFORM_CAP_AUTOVACUUM_WORKERS + 32) \
                    * (100 + PLATFORM_CAP_RESERVE_PERCENT) / 100 ))"
            any=1
        fi

        for entry in "${PLATFORM_SERVICE_COMPOSE[@]}"; do
            service="${entry%%:*}"
            file="$(printf '%s' "$entry" | cut -d: -f2)"
            compose_name="$(printf '%s' "$entry" | cut -d: -f3)"
            [ "$file" = "$target" ] || continue
            platform_service_in_profile "$service" "$PLATFORM_CAP_DEPLOYMENT_PROFILE" || continue
            memory="$(platform_service_limit_mib "$service" "$PLATFORM_CAP_PROJECTS" \
                "$PLATFORM_CAP_RESERVE_PERCENT" "$PLATFORM_CAP_HOST_CPUS" \
                "$PLATFORM_CAP_ALLOCATABLE_MIB" "$PLATFORM_CAP_DEPLOYMENT_PROFILE")" || return 1
            swap="$(platform_service_memswap_mib "$service" "$memory")" || return 1
            cpu_shares="$(platform_service_cpu_shares "$service")" || return 1
            pids="$(platform_service_pids "$service" "$PLATFORM_CAP_RESERVE_PERCENT")" || return 1
            printf '  %s:\n' "$compose_name"
            printf '    mem_limit: %sm\n' "$memory"
            printf '    memswap_limit: %sm\n' "$swap"
            printf '    cpu_shares: %s\n' "$cpu_shares"
            printf '    pids_limit: %s\n' "$pids"
            platform_render_service_runtime_env "$service" "$memory" "$PLATFORM_CAP_HOST_CPUS"
            any=1
        done
    } > "$temporary" || { rm -f "$temporary"; return 1; }

    if [ "$any" -eq 0 ]; then
        rm -f "$temporary"
        platform_capacity_error "alvo de compose desconhecido: $target (use servidor, api, studio ou traefik)"
        return 1
    fi
    chmod 644 "$temporary"
    mv "$temporary" "$output"
}

platform_apply_shared_limits() {
    local root_env="$1"
    platform_compute_capacity "$root_env" || return 1
    command -v docker >/dev/null 2>&1 \
        || { platform_capacity_error "docker ausente; nao da para aplicar limites"; return 1; }

    local profile="${PLATFORM_CAP_DEPLOYMENT_PROFILE:-single-node}"
    local entry service container memory swap cpu_shares pids applied=0 skipped=0
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        service="${entry%%:*}"
        platform_service_in_profile "$service" "$profile" || { skipped=$(( skipped + 1 )); continue; }
        container="$(platform_service_container "$service")" \
            || { platform_capacity_error "servico sem container declarado: $service"; return 1; }
        docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null | grep -qx true \
            || { skipped=$(( skipped + 1 )); continue; }

        memory="$(platform_service_limit_mib "$service" "$PLATFORM_CAP_PROJECTS" \
            "$PLATFORM_CAP_RESERVE_PERCENT" "$PLATFORM_CAP_HOST_CPUS" \
            "${PLATFORM_CAP_ALLOCATABLE_MIB:-0}" "$profile")" || return 1
        swap="$(platform_service_memswap_mib "$service" "$memory")" || return 1
        cpu_shares="$(platform_service_cpu_shares "$service")" || return 1
        pids="$(platform_service_pids "$service" "$PLATFORM_CAP_RESERVE_PERCENT")" || return 1

        if docker update \
            --memory "${memory}m" --memory-swap "${swap}m" \
            --cpu-shares "$cpu_shares" \
            --pids-limit "$pids" \
            "$container" >/dev/null 2>&1; then
            applied=$(( applied + 1 ))
        else
            platform_capacity_error "nao foi possivel aplicar limites em $container"
            return 1
        fi
    done
    echo "Limites da camada compartilhada aplicados: $applied ajustados, $skipped ignorados (perfil: $profile)"
}

platform_capacity_report() {
    local root_env="$1"
    platform_compute_capacity "$root_env" || return 1

    printf '\n  CAPACIDADE DA PLATAFORMA (%s)\n' "$PLATFORM_CAP_DEPLOYMENT_PROFILE"
    if [ -n "${PLATFORM_CAP_DEGRADED:-}" ]; then
        printf '  AVISO: modo degradado - %s\n' "$PLATFORM_CAP_DEGRADED"
        printf '  A inicializacao continua; ajuste perfil/reserva ou aumente a maquina.\n\n'
    fi

    printf '  Host\n'
    printf '    memoria total                %18s\n' "$(platform_format_mib "$PLATFORM_CAP_HOST_MIB")"
    printf '    folga reservada (%2d%%)        %18s\n' \
        "$PLATFORM_CAP_RESERVE_PERCENT" "$(platform_format_mib "$PLATFORM_CAP_RESERVED_MIB")"
    printf '    alocavel                     %18s\n' "$(platform_format_mib "$PLATFORM_CAP_ALLOCATABLE_MIB")"
    printf '    CPUs (alocaveis / total)     %18s\n\n' \
        "$PLATFORM_CAP_ALLOCATABLE_CPUS / $PLATFORM_CAP_HOST_CPUS"

    if [ "$PLATFORM_CAP_DEPLOYMENT_PROFILE" != split-node-studio ]; then
        printf '  Reparticao do alocavel\n'
        printf '    camada compartilhada         %18s\n' "$(platform_format_mib "$PLATFORM_CAP_SHARED_TOTAL_MIB")"
        printf '    Postgres (%2d%% do resto)     %18s\n' \
            "$PLATFORM_CAP_POSTGRES_SHARE_PERCENT" "$(platform_format_mib "$PLATFORM_CAP_POSTGRES_MIB")"
        printf '    Postgres memswap             %18s\n' "$(platform_format_mib "$PLATFORM_CAP_DB_MEMSWAP_MIB")"
        printf '    projetos (%2d ref %-6s)     %18s\n\n' \
            "$PLATFORM_CAP_PROJECTS" "$(platform_format_mib "$PLATFORM_CAP_PROJECT_MIB")" \
            "$(platform_format_mib "$(( PLATFORM_CAP_PROJECTS * PLATFORM_CAP_PROJECT_MIB ))")"

        printf '  Postgres derivado\n'
        printf '    shared_buffers (25%%)         %18s\n' "$(platform_format_mib "$PLATFORM_CAP_SHARED_BUFFERS_MIB")"
        printf '    effective_cache_size         %18s\n' "$(platform_format_mib "$PLATFORM_CAP_EFFECTIVE_CACHE_MIB")"
        printf '    maintenance_work_mem         %18s\n' "$(platform_format_mib "$PLATFORM_CAP_MAINTENANCE_MIB")"
        printf '    work_mem (derivado)          %18s\n' "${PLATFORM_CAP_WORK_MEM_MIB} MiB"
        printf '    max_connections              %18s\n' "$PLATFORM_CAP_MAX_CONNECTIONS"
        printf '    conexoes concorrentes (%2d%%)  %18s\n' \
            "$PLATFORM_CAP_ACTIVE_PERCENT" "$PLATFORM_CAP_ACTIVE_CONNECTIONS"
        printf '    alocacoes/conexao (%sx%sx%s)  %18s\n' \
            "$PLATFORM_CAP_WORK_MEM_NODES" "$(( 1 + PLATFORM_CAP_PARALLEL_PER_GATHER ))" \
            "$PLATFORM_CAP_HASH_MEM_MULTIPLIER" "$PLATFORM_CAP_ALLOCATIONS_PER_CONNECTION"
        printf '    cota disco/projeto           %18s\n' "$(platform_format_mib "$PLATFORM_CAP_PROJECT_DISK_MIB")"
        printf '    cpu aptidao                  %18s\n' "$PLATFORM_CAP_CPU_FIT"
        printf '    cpu ref (oversub %s%%/%s%%)   %18s\n' \
            "$PLATFORM_CAP_CPU_OVERSUBSCRIBE" "$PLATFORM_CAP_CPU_OVERSUBSCRIBE_MAX" \
            "$PLATFORM_CAP_BY_CPU"
        printf '    cpu_shares                   %18s\n\n' "$PLATFORM_CAP_POSTGRES_CPU_SHARES"
    fi

    printf '  Limites da camada compartilhada\n'
    printf '    %-22s %8s %8s %10s %8s  %s\n' SERVICO MEMORIA SWAP CPU_SHARES PIDS ORIGEM
    local entry service memory
    for entry in "${PLATFORM_SHARED_BASELINE_MIB[@]}"; do
        service="${entry%%:*}"
        platform_service_in_profile "$service" "$PLATFORM_CAP_DEPLOYMENT_PROFILE" || continue
        memory="$(platform_service_limit_mib "$service" "$PLATFORM_CAP_PROJECTS" "$PLATFORM_CAP_RESERVE_PERCENT" "$PLATFORM_CAP_HOST_CPUS" "$PLATFORM_CAP_ALLOCATABLE_MIB" "$PLATFORM_CAP_DEPLOYMENT_PROFILE")"
        printf '    %-22s %7sm %7sm %10s %8s  %s\n' "$service" \
            "$memory" \
            "$(platform_service_memswap_mib "$service" "$memory")" \
            "$(platform_service_cpu_shares "$service")" \
            "$(platform_service_pids "$service" "$PLATFORM_CAP_RESERVE_PERCENT")" \
            "$(platform_service_baseline_source "$service" "$PLATFORM_CAP_HOST_CPUS")"
    done
    printf '\n'
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    case "${1:-}" in
        --report)
            platform_capacity_report "${2:?uso: platform_capacity.sh --report <root_env>}"
            ;;
        --apply-shared)
            platform_apply_shared_limits \
                "${2:?uso: platform_capacity.sh --apply-shared <root_env>}"
            ;;
        --render-compose)
            platform_render_compose_override \
                "${2:?uso: --render-compose <root_env> <servidor|api|studio|traefik> <saida>}" \
                "${3:?uso: --render-compose <root_env> <servidor|api|studio|traefik> <saida>}" \
                "${4:?uso: --render-compose <root_env> <servidor|api|studio|traefik> <saida>}"
            ;;
        --render-postgres)
            platform_render_postgres_conf \
                "${2:?uso: platform_capacity.sh --render-postgres <root_env> <saida>}" \
                "${3:?uso: platform_capacity.sh --render-postgres <root_env> <saida>}"
            ;;
        *)
            echo "uso: platform_capacity.sh --report <root_env>" >&2
            echo "     platform_capacity.sh --render-postgres <root_env> <saida>" >&2
            echo "     platform_capacity.sh --render-compose <root_env> <servidor|api|studio|traefik> <saida>" >&2
            exit 1
            ;;
    esac
fi
