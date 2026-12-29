#!/usr/bin/env bash
set -euo pipefail

if [[ -d /var/lib/postgresql/wal-archive && "$(id -u)" == "0" ]] && id postgres >/dev/null 2>&1; then
  chown postgres:postgres /var/lib/postgresql/wal-archive
  chmod 0700 /var/lib/postgresql/wal-archive
fi

if [[ -x /usr/local/bin/configure-pg-hba.sh ]]; then
  /usr/local/bin/configure-pg-hba.sh
fi

exec /usr/local/bin/docker-entrypoint.sh "$@"
