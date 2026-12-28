#!/bin/sh
set -eu
: "${ACCESS_RATE_REDIS_PASSWORD:?Missing traffic Redis password}"
case "$ACCESS_RATE_REDIS_PASSWORD" in *[!a-f0-9]*|'') exit 1;; esac
[ "${#ACCESS_RATE_REDIS_PASSWORD}" -eq 64 ] || exit 1
: "${INTERNAL_HMAC_REDIS_PASSWORD:?Missing internal HMAC Redis password}"
case "$INTERNAL_HMAC_REDIS_PASSWORD" in *[!a-f0-9]*|'') exit 1;; esac
[ "${#INTERNAL_HMAC_REDIS_PASSWORD}" -eq 64 ] || exit 1
if [ "$INTERNAL_HMAC_REDIS_PASSWORD" = "$ACCESS_RATE_REDIS_PASSWORD" ]; then
    echo "INTERNAL_HMAC_REDIS_PASSWORD must differ from ACCESS_RATE_REDIS_PASSWORD" >&2
    exit 1
fi

detect_maxmemory_mib() {
    if [ -n "${TRAFFIC_REDIS_MAXMEMORY_MIB:-}" ]; then
        case "$TRAFFIC_REDIS_MAXMEMORY_MIB" in *[!0-9]*|''|0|0?*) exit 1;; esac
        printf '%s\n' "$TRAFFIC_REDIS_MAXMEMORY_MIB"
        return 0
    fi
    cgroup_bytes=""
    if [ -r /sys/fs/cgroup/memory.max ]; then
        raw="$(cat /sys/fs/cgroup/memory.max)"
        if [ "$raw" != "max" ]; then
            cgroup_bytes="$raw"
        fi
    elif [ -r /sys/fs/cgroup/memory/memory.limit_in_bytes ]; then
        raw="$(cat /sys/fs/cgroup/memory/memory.limit_in_bytes)"
        case "$raw" in *[!0-9]*|'') ;; *) cgroup_bytes="$raw" ;; esac
    fi
    mem_kib="$(awk '/^MemTotal:/ { print $2; exit }' /proc/meminfo)"
    limit_mib=$((mem_kib / 1024))
    if [ -n "$cgroup_bytes" ]; then
        case "$cgroup_bytes" in
            *[!0-9]*|'') ;;
            *)
                cgroup_mib=$((cgroup_bytes / 1048576))
                if [ "$cgroup_mib" -gt 0 ] && [ "$cgroup_mib" -lt "$limit_mib" ]; then
                    limit_mib="$cgroup_mib"
                fi
                ;;
        esac
    fi
    maxmem_mib=$((limit_mib * 45 / 100))
    if [ "$maxmem_mib" -lt 1 ]; then
        maxmem_mib=1
    fi
    printf '%s\n' "$maxmem_mib"
}

maxmemory_mib="$(detect_maxmemory_mib)"
defrag_ignore_bytes=$((maxmemory_mib * 52428))
if [ "$defrag_ignore_bytes" -lt 1048576 ]; then
    defrag_ignore_bytes=1048576
fi

umask 077
rm -f /tmp/traffic.conf
printf 'bind 0.0.0.0\nprotected-mode yes\nuser default on >%s ~* &* +@all\nuser internal_hmac on >%s ~internal:hmac:* -@all +set +ping\ndir /data\nappendonly yes\nappendfsync everysec\nmaxmemory %smb\nmaxmemory-policy noeviction\nactivedefrag yes\nactive-defrag-ignore-bytes %s\nlazyfree-lazy-expire yes\nlazyfree-lazy-eviction yes\nlazyfree-lazy-server-del yes\n' "$ACCESS_RATE_REDIS_PASSWORD" "$INTERNAL_HMAC_REDIS_PASSWORD" "$maxmemory_mib" "$defrag_ignore_bytes" > /tmp/traffic.conf
chown redis:redis /tmp/traffic.conf
exec /usr/local/bin/docker-entrypoint.sh redis-server /tmp/traffic.conf
