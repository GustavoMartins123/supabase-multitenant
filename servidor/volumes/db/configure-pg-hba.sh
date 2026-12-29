#!/usr/bin/env bash
set -euo pipefail

HBA_PATH="${PG_HBA_OUTPUT_PATH:-/etc/postgresql/pg_hba.conf}"
PROC_ROUTE_PATH="${PG_HBA_PROC_ROUTE_PATH:-/proc/net/route}"
HBA_DIR="$(dirname "$HBA_PATH")"
TMP_FILE="${HBA_PATH}.tmp.$$"

mkdir -p "$HBA_DIR"

trim_ws() {
  printf '%s' "$1" | tr -d ' \t\r\n'
}

valid_cidr() {
  local cidr="$1" addr prefix prefix_num
  case "$cidr" in
    0.0.0.0/0|::/0|::0/0|"") return 1 ;;
    */*)
      addr="${cidr%/*}"
      prefix="${cidr##*/}"
      [[ -n "$addr" && "$prefix" =~ ^[0-9]+$ ]] || return 1
      prefix_num=$((10#$prefix))
      if [[ "$addr" == *:* ]]; then
        [[ "$prefix_num" -ge 1 && "$prefix_num" -le 128 ]] || return 1
      else
        [[ "$prefix_num" -ge 1 && "$prefix_num" -le 32 ]] || return 1
      fi
      return 0
      ;;
    *) return 1 ;;
  esac
}

append_unique_cidrs() {
  local cidr
  for cidr in "$@"; do
    cidr="$(trim_ws "$cidr")"
    valid_cidr "$cidr" || continue
    if grep -Fxq "$cidr" "$TMP_DENY_CIDRS" 2>/dev/null; then
      continue
    fi
    if ! grep -Fxq "$cidr" "$TMP_CIDRS" 2>/dev/null; then
      printf '%s\n' "$cidr" >> "$TMP_CIDRS"
    fi
  done
}

append_unique_deny_cidrs() {
  local cidr
  for cidr in "$@"; do
    cidr="$(trim_ws "$cidr")"
    valid_cidr "$cidr" || continue
    if ! grep -Fxq "$cidr" "$TMP_DENY_CIDRS" 2>/dev/null; then
      printf '%s\n' "$cidr" >> "$TMP_DENY_CIDRS"
    fi
  done
}

detect_proc_route_cidrs() {
  [[ -r "$PROC_ROUTE_PATH" ]] || return 0
  awk '
    function hex_to_dec(s,    i, ch, pos, val) {
      s = tolower(s)
      val = 0
      for (i = 1; i <= length(s); i++) {
        ch = substr(s, i, 1)
        pos = index("0123456789abcdef", ch)
        if (pos == 0) return -1
        val = val * 16 + (pos - 1)
      }
      return val
    }
    NR == 1 { next }
    $3 == "00000000" && $8 != "00000000" {
      dest = hex_to_dec($2)
      mask = hex_to_dec($8)
      if (dest < 0 || mask <= 0) next
      a = dest % 256
      b = int(dest / 256) % 256
      c = int(dest / 65536) % 256
      d = int(dest / 16777216) % 256
      if (a == 127) next
      bits = 0
      m = mask
      while (m > 0) {
        if (m % 2 == 1) bits++
        m = int(m / 2)
      }
      if (bits > 0 && bits <= 32) {
        printf "%d.%d.%d.%d/%d\n", a, b, c, d, bits
      }
    }
  ' "$PROC_ROUTE_PATH" 2>/dev/null || true
}

TMP_CIDRS="$(mktemp)"
TMP_DENY_CIDRS="$(mktemp)"
trap 'rm -f "$TMP_CIDRS" "$TMP_DENY_CIDRS" "$TMP_FILE"' EXIT

if [[ -n "${PG_HBA_DENY_CIDRS:-}" ]]; then
  IFS=',' read -r -a deny_cidrs <<< "$PG_HBA_DENY_CIDRS"
  append_unique_deny_cidrs "${deny_cidrs[@]}"
fi

EXPLICIT_ALLOWLIST=0
if [[ -n "$(trim_ws "${SUPABASE_NETWORK_SUBNET:-}")" \
   || -n "$(trim_ws "${FUNCTIONS_DB_SUBNET:-}")" \
   || -n "$(trim_ws "${ANALYTICS_INTERNAL_SUBNET:-}")" \
   || -n "$(trim_ws "${STORAGE_CONTROL_SUBNET:-}")" \
   || -n "$(trim_ws "${CLIENT_CONFIGURATION_DATA_SUBNET:-}")" \
   || -n "$(trim_ws "${PG_HBA_ALLOWED_CIDRS:-}")" ]]; then
  EXPLICIT_ALLOWLIST=1
fi

if [[ "$EXPLICIT_ALLOWLIST" -eq 1 ]]; then
  append_unique_cidrs \
    "${SUPABASE_NETWORK_SUBNET:-}" \
    "${FUNCTIONS_DB_SUBNET:-}" \
    "${ANALYTICS_INTERNAL_SUBNET:-}" \
    "${STORAGE_CONTROL_SUBNET:-}" \
    "${CLIENT_CONFIGURATION_DATA_SUBNET:-}"
  if [[ -n "${PG_HBA_ALLOWED_CIDRS:-}" ]]; then
    IFS=',' read -r -a extra_cidrs <<< "$PG_HBA_ALLOWED_CIDRS"
    append_unique_cidrs "${extra_cidrs[@]}"
  fi
elif command -v ip >/dev/null 2>&1; then
  while IFS= read -r cidr; do
    append_unique_cidrs "$cidr"
  done < <(ip -4 route show proto kernel scope link 2>/dev/null | awk '{print $1}')
else
  while IFS= read -r cidr; do
    append_unique_cidrs "$cidr"
  done < <(detect_proc_route_cidrs)
fi

if [[ ! -s "$TMP_CIDRS" ]]; then
  echo "configure-pg-hba.sh: no allowed CIDRs resolved; refusing to write empty allowlist" >&2
  exit 1
fi

{
  echo "# Generated at container startup by configure-pg-hba.sh (SEC-11)"
  echo "local   all             supabase_admin                          trust"
  echo "local   all             all                                     peer map=supabase_map"
  echo "host    all             all             127.0.0.1/32            scram-sha-256"
  echo "host    all             all             ::1/128                 scram-sha-256"
  while IFS= read -r cidr; do
    [[ -n "$cidr" ]] || continue
    printf 'host    all             all             %-23s reject\n' "$cidr"
  done < "$TMP_DENY_CIDRS"
  while IFS= read -r cidr; do
    [[ -n "$cidr" ]] || continue
    printf 'host    all             all             %-23s scram-sha-256\n' "$cidr"
  done < "$TMP_CIDRS"
  echo "host    all             all             0.0.0.0/0               reject"
  echo "host    all             all             ::/0                    reject"
} > "$TMP_FILE"

chmod 0640 "$TMP_FILE"
if [[ "$(id -u)" == "0" ]] && id postgres >/dev/null 2>&1; then
  chown postgres:postgres "$TMP_FILE"
fi
mv "$TMP_FILE" "$HBA_PATH"
