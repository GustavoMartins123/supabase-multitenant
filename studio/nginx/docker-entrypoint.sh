#!/usr/bin/env sh
set -e
umask 077

# garante que o arquivo de opaque identifiers exista antes dos workers do nginx
if [ ! -f /config/ids.yml ]; then
    {
        echo '# yaml-language-server: $schema=https://www.authelia.com/schemas/v4.40/json-schema/export.identifiers.json'
        echo
        echo 'identifiers: []'
    } > /config/ids.yml
fi

AUTHELIA_CLI_SECRETS_DIR="/var/run/authelia-cli-secrets"
install -d -m 700 -o 65534 -g 65534 "$AUTHELIA_CLI_SECRETS_DIR"
for secret_name in JWT_SECRET STORAGE_ENCRYPTION_KEY; do
    source_path="/run/secrets/$secret_name"
    target_path="$AUTHELIA_CLI_SECRETS_DIR/$secret_name"
    if [ ! -s "$source_path" ]; then
        echo "[entrypoint] ERRO: secret do Authelia ausente: $secret_name" >&2
        exit 1
    fi
    install -m 400 -o 65534 -g 65534 "$source_path" "$target_path"
done

if [ ! -s /run/secrets/ASSISTANT_GATEWAY_KEY ]; then
    echo "[entrypoint] ERRO: secret do assistente ausente" >&2
    exit 1
fi
install -m 400 -o 65534 -g 65534 /run/secrets/ASSISTANT_GATEWAY_KEY /var/run/assistant-gateway-key

if [ ! -s /config/configuration.runtime.yml ]; then
    echo "[entrypoint] ERRO: configuration.runtime.yml ausente" >&2
    exit 1
fi
chmod 644 /config/configuration.runtime.yml 2>/dev/null || true

chown 65534:65534 /config 2>/dev/null || true
chmod 750 /config 2>/dev/null || true

for file in /config/users_database.yml /config/ids.yml /config/db.sqlite3 /config/.studio-directory-sequence; do
    [ -e "$file" ] || continue
    if chown 65534:65534 "$file" 2>/dev/null; then
        chmod 600 "$file"
        echo "[entrypoint] $(basename "$file") preparado para escrita pelos workers (mode 600)"
    else
        echo "[entrypoint] WARN: não consegui alterar owner de $(basename "$file"); volume pode estar RO"
        chmod 600 "$file" 2>/dev/null || true
    fi
done

for file in /config/db.sqlite3-shm /config/db.sqlite3-wal /config/db.sqlite3-journal; do
    [ -e "$file" ] || continue
    chown 65534:65534 "$file" 2>/dev/null || true
    chmod 600 "$file" 2>/dev/null || true
done

chmod 755 /config/ssl 2>/dev/null || true

EXTRA_CA_CERT_FILE="${STUDIO_EXTRA_CA_CERT_FILE:-/config/ssl/ca.pem}"
if [ ! -s "$EXTRA_CA_CERT_FILE" ]; then
    echo "[entrypoint] ERRO: certificado CA adicional ausente em $EXTRA_CA_CERT_FILE" >&2
    exit 1
fi

if [ ! -s /config/ssl/server.pem ] || [ ! -s /config/ssl/server.key ]; then
    echo "[entrypoint] ERRO: certificado de servidor ausente em /config/ssl/server.pem; rode tools/configure_studio_runtime.py --force" >&2
    exit 1
fi

if [ -e /config/ssl/ca.key ]; then
    echo "[entrypoint] ERRO: /config/ssl/ca.key ainda presente; rode tools/configure_studio_runtime.py --force para move-la para studio/secrets/authelia/" >&2
    exit 1
fi

if ! openssl x509 -in /config/ssl/server.pem -noout -checkhost nginx >/dev/null 2>&1; then
    echo "[entrypoint] ERRO: o certificado do Studio nao contem o SAN DNS:nginx; regenere-o com tools/configure_studio_runtime.py --force" >&2
    exit 1
fi

case "${SERVER_DOMAIN:-}" in
    https://*)
        case "${SERVICE_KEY_VERIFY_TLS:-true}" in
            0|false|FALSE|no|NO|off|OFF)
                echo "[entrypoint] ERRO: SERVICE_KEY_VERIFY_TLS deve permanecer ativo com SERVER_DOMAIN HTTPS" >&2
                exit 1
                ;;
        esac
        ;;
esac

if [ -z "${STUDIO_GATEWAY_HMAC_SECRET:-}" ] || [ -z "${PROJECTS_API_HMAC_SECRET:-}" ]; then
    echo "[entrypoint] ERRO: HMAC interno por servico ausente; rode tools/migrate_internal_hmac_v1.py antes do upgrade" >&2
    exit 1
fi
if [ -z "${STUDIO_ANALYTICS_HMAC_SECRET:-}" ]; then
    echo "[entrypoint] ERRO: HMAC Studio Analytics ausente; rode tools/migrate_studio_analytics_hmac.py antes do upgrade" >&2
    exit 1
fi
if ! printf '%s' "$STUDIO_ANALYTICS_HMAC_SECRET" | grep -Eq '^[0-9A-Fa-f]{64}$'; then
    echo "[entrypoint] ERRO: STUDIO_ANALYTICS_HMAC_SECRET deve conter 32 bytes em hexadecimal" >&2
    exit 1
fi
export STUDIO_GATEWAY_HMAC_SECRET PROJECTS_API_HMAC_SECRET STUDIO_ANALYTICS_HMAC_SECRET

if [ "$STUDIO_GATEWAY_HMAC_SECRET" = "$PROJECTS_API_HMAC_SECRET" ]; then
    echo "[entrypoint] ERRO: STUDIO_GATEWAY_HMAC_SECRET e PROJECTS_API_HMAC_SECRET devem ser distintos" >&2
    exit 1
fi
if [ "$STUDIO_ANALYTICS_HMAC_SECRET" = "$STUDIO_GATEWAY_HMAC_SECRET" ] \
    || [ "$STUDIO_ANALYTICS_HMAC_SECRET" = "$PROJECTS_API_HMAC_SECRET" ]; then
    echo "[entrypoint] ERRO: STUDIO_ANALYTICS_HMAC_SECRET deve ser distinto dos segredos de outros servicos" >&2
    exit 1
fi

CA_BUNDLE="/var/run/studio-ca-bundle.pem"
validate_ca_file() {
    ca_file="$1"
    [ -s "$ca_file" ] || return 1
    grep -q "BEGIN CERTIFICATE" "$ca_file" || return 1
    openssl crl2pkcs7 -nocrl -certfile "$ca_file" 2>/dev/null | openssl pkcs7 -print_certs -noout >/dev/null 2>&1
}

rebuild_ca_bundle() {
    bundle_tmp="${CA_BUNDLE}.tmp.$$"
    cat /etc/ssl/certs/ca-certificates.crt "$EXTRA_CA_CERT_FILE" > "$bundle_tmp"
    chmod 644 "$bundle_tmp"
    mv -f "$bundle_tmp" "$CA_BUNDLE"
}

tls_fingerprint() {
    sha256sum /config/ssl/server.pem /config/ssl/server.key "$EXTRA_CA_CERT_FILE" /config/ssl/ca.pem 2>/dev/null | sha256sum | awk '{print $1}'
}

leaf_matches_key() {
    cert_pub=$(openssl x509 -in /config/ssl/server.pem -noout -pubkey 2>/dev/null || true)
    key_pub=$(openssl pkey -in /config/ssl/server.key -pubout 2>/dev/null || true)
    [ -n "$cert_pub" ] && [ "$cert_pub" = "$key_pub" ]
}

maybe_renew_studio_leaf() {
    renew_seconds="${TLS_LEAF_RENEW_SECONDS:-2592000}"
    ca_key_path="${STUDIO_CA_KEY_FILE:-/config/ssl/ca.key}"
    [ -s "$ca_key_path" ] || return 0
    [ -w /config/ssl ] || return 0
    if openssl x509 -in /config/ssl/server.pem -noout -checkend "$renew_seconds" >/dev/null 2>&1; then
        return 0
    fi
    tmp_dir=$(mktemp -d /config/ssl/.renew.XXXXXX) || return 1
    san_line=$(openssl x509 -in /config/ssl/server.pem -noout -ext subjectAltName 2>/dev/null | sed -n '2p' | sed 's/IP Address:/IP:/g; s/, */,/g; s/^ *//')
    if [ -z "$san_line" ]; then
        san_line="DNS:authelia,DNS:nginx,DNS:localhost,IP:127.0.0.1"
    fi
    subject_cn=$(openssl x509 -in /config/ssl/server.pem -noout -subject -nameopt RFC2253 2>/dev/null | sed -n 's/^subject=.*CN=\([^,]*\).*/\1/p')
    if [ -z "$subject_cn" ]; then
        subject_cn="nginx"
    fi
    printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' "$san_line" > "$tmp_dir/server.ext"
    if openssl req -nodes -new -newkey rsa:3072 -sha256 -subj "/CN=$subject_cn" -keyout "$tmp_dir/server.key" -out "$tmp_dir/server.csr" >/dev/null 2>&1 \
        && openssl x509 -req -in "$tmp_dir/server.csr" -CA /config/ssl/ca.pem -CAkey "$ca_key_path" -CAcreateserial -CAserial "$tmp_dir/ca.srl" -days 825 -sha256 -extfile "$tmp_dir/server.ext" -out "$tmp_dir/server.pem" >/dev/null 2>&1 \
        && openssl x509 -in "$tmp_dir/server.pem" -noout -checkhost nginx >/dev/null 2>&1; then
        chmod 600 "$tmp_dir/server.key"
        chmod 644 "$tmp_dir/server.pem"
        mv -f "$tmp_dir/server.key" /config/ssl/server.key
        mv -f "$tmp_dir/server.pem" /config/ssl/server.pem
    fi
    rm -rf "$tmp_dir"
}

rebuild_ca_bundle

PROFILE_PICTURES_DIR="/config/profile-pictures"
mkdir -p "$PROFILE_PICTURES_DIR"
chown -R 65534:65534 "$PROFILE_PICTURES_DIR" 2>/dev/null || true
find "$PROFILE_PICTURES_DIR" -type d -exec chmod 700 {} +
find "$PROFILE_PICTURES_DIR" -type f -exec chmod 600 {} +

TLS_WATCH_INTERVAL="${TLS_WATCH_INTERVAL_SECONDS:-60}"
INITIAL_TLS_FP=$(tls_fingerprint)

watch_tls() {
    last_fp="$1"
    SLEEP_PID=""
    trap 'if [ -n "$SLEEP_PID" ]; then kill "$SLEEP_PID" 2>/dev/null || true; fi; exit 0' TERM INT
    while :; do
        sleep "$TLS_WATCH_INTERVAL" &
        SLEEP_PID=$!
        wait "$SLEEP_PID" || exit 0
        SLEEP_PID=""
        maybe_renew_studio_leaf || true
        current_fp=$(tls_fingerprint)
        if [ "$current_fp" != "$last_fp" ]; then
            if leaf_matches_key && validate_ca_file "$EXTRA_CA_CERT_FILE"; then
                bundle_backup="${CA_BUNDLE}.bak.$$"
                cp -p "$CA_BUNDLE" "$bundle_backup" 2>/dev/null || true
                if rebuild_ca_bundle && openresty -t >/dev/null 2>&1; then
                    rm -f "$bundle_backup"
                    if openresty -s reload >/dev/null 2>&1; then
                        last_fp="$current_fp"
                        echo "[entrypoint] TLS reloaded" >&2
                    else
                        echo "[entrypoint] WARN: openresty reload failed after TLS change" >&2
                    fi
                else
                    if [ -f "$bundle_backup" ]; then
                        mv -f "$bundle_backup" "$CA_BUNDLE"
                    fi
                    echo "[entrypoint] WARN: TLS validation failed; keeping previous CA bundle" >&2
                fi
            fi
        fi
    done
}

openresty -g "env STUDIO_GATEWAY_HMAC_SECRET; env PROJECTS_API_HMAC_SECRET; env STUDIO_ANALYTICS_HMAC_SECRET; env PROJECTS_API_HMAC_SECRET_PREVIOUS; env STUDIO_ANALYTICS_HMAC_SECRET_PREVIOUS; env INTERNAL_HMAC_SECRET_PREVIOUS; daemon off;" &
OPENRESTY_PID=$!
WATCHER_PID=""

cleanup() {
    if [ -n "$WATCHER_PID" ]; then
        kill "$WATCHER_PID" 2>/dev/null || true
        wait "$WATCHER_PID" 2>/dev/null || true
    fi
    if [ -n "$OPENRESTY_PID" ]; then
        kill -TERM "$OPENRESTY_PID" 2>/dev/null || true
        wait "$OPENRESTY_PID" 2>/dev/null || true
    fi
}

trap 'trap - EXIT TERM INT; cleanup; exit 143' TERM
trap 'trap - EXIT TERM INT; cleanup; exit 130' INT
trap 'trap - EXIT; cleanup' EXIT

case "$TLS_WATCH_INTERVAL" in
    ''|0|*[!0-9]*)
        ;;
    *)
        watch_tls "$INITIAL_TLS_FP" &
        WATCHER_PID=$!
        ;;
esac

wait "$OPENRESTY_PID"
STATUS=$?
trap - EXIT
cleanup
exit "$STATUS"
