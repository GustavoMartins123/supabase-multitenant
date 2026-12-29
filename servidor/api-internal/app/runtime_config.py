"""Configuracao validada da API interna.

Falhas de configuracao sao detectadas na importacao, antes de a aplicacao
aceitar trafego.
"""

import hmac
import os
import pathlib
import re
import ssl
import urllib.parse

from cryptography.fernet import Fernet, MultiFernet

from app.project_secrets import ProjectSecretError, ProjectSecretManager


BASE_DIR = pathlib.Path(__file__).resolve().parent.parent


def _read_bounded_integer(name: str, *, default: int, minimum: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be at least {minimum}")
    return value


def _parse_csv_secrets(name: str) -> tuple[str, ...]:
    seen: set[str] = set()
    values: list[str] = []
    for item in os.getenv(name, "").split(","):
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            values.append(cleaned)
    return tuple(values)


DB_DSN = os.getenv("DB_DSN")
HOST_AGENT_HMAC_SECRET = os.getenv("HOST_AGENT_HMAC_SECRET")
PROJECT_SECRETS_MASTER_KEY = os.getenv("PROJECT_SECRETS_MASTER_KEY")
PROJECT_SECRETS_MASTER_KEY_ID = os.getenv(
    "PROJECT_SECRETS_MASTER_KEY_ID", "project-secrets-master-v1"
)
PROJECT_SECRETS_PREVIOUS_MASTER_KEYS = _parse_csv_secrets(
    "PROJECT_SECRETS_PREVIOUS_MASTER_KEYS"
)
PG_META_CRYPTO_KEY = os.getenv("PG_META_CRYPTO_KEY")
PG_META_PREVIOUS_CRYPTO_KEYS = _parse_csv_secrets("PG_META_PREVIOUS_CRYPTO_KEYS")
STUDIO_SERVICE_KEY_ENCRYPTION_KEY = os.getenv("STUDIO_SERVICE_KEY_ENCRYPTION_KEY")
STUDIO_SERVICE_KEY_PREVIOUS_ENCRYPTION_KEYS = _parse_csv_secrets(
    "STUDIO_SERVICE_KEY_PREVIOUS_ENCRYPTION_KEYS"
)
NGINX_HMAC_SECRET = os.getenv("NGINX_HMAC_SECRET")
NGINX_HMAC_SECRET_PREVIOUS = _parse_csv_secrets("NGINX_HMAC_SECRET_PREVIOUS")
STUDIO_GATEWAY_HMAC_SECRET = os.getenv("STUDIO_GATEWAY_HMAC_SECRET")
STUDIO_GATEWAY_HMAC_SECRET_PREVIOUS = _parse_csv_secrets(
    "STUDIO_GATEWAY_HMAC_SECRET_PREVIOUS"
)
PROJECTS_API_HMAC_SECRET = os.getenv("PROJECTS_API_HMAC_SECRET")
PROJECTS_API_HMAC_SECRET_PREVIOUS = _parse_csv_secrets(
    "PROJECTS_API_HMAC_SECRET_PREVIOUS"
)
ASSISTANT_EXECUTION_HMAC_SECRET = os.getenv("ASSISTANT_EXECUTION_HMAC_SECRET")
ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS = _parse_csv_secrets(
    "ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS"
)
EDGE_BUNDLER_HMAC_SECRET = os.getenv("EDGE_BUNDLER_HMAC_SECRET")
EDGE_BUNDLER_HMAC_SECRET_PREVIOUS = _parse_csv_secrets(
    "EDGE_BUNDLER_HMAC_SECRET_PREVIOUS"
)
INTERNAL_HMAC_NONCE_STORE_PATH = (
    os.getenv(
        "INTERNAL_HMAC_NONCE_STORE_PATH",
        "/var/lib/projects-api/hmac-nonces.zst",
    ).strip()
    or "/var/lib/projects-api/hmac-nonces.zst"
)
if INTERNAL_HMAC_NONCE_STORE_PATH.endswith(("/", "\\")):
    raise RuntimeError("INTERNAL_HMAC_NONCE_STORE_PATH must point to a file")
INTERNAL_HMAC_MAX_SKEW_SECONDS = _read_bounded_integer(
    "INTERNAL_HMAC_MAX_SKEW_SECONDS", default=60, minimum=5
)
LOGFLARE_PRIVATE_ACCESS_TOKEN = os.getenv("LOGFLARE_PRIVATE_ACCESS_TOKEN")
ANALYTICS_INTERNAL_URL = os.getenv(
    "ANALYTICS_INTERNAL_URL", "http://analytics:4000"
).rstrip("/")
USER_TOKEN_MAX_CLOCK_SKEW_SECONDS = int(
    os.getenv("USER_TOKEN_MAX_CLOCK_SKEW_SECONDS", "30")
)
KEY_EXPIRY_WARNING_DAYS = max(1, int(os.getenv("KEY_EXPIRY_WARNING_DAYS", "14")))
AUTOMATIC_KEY_ROTATION_LEAD_DAYS = _read_bounded_integer(
    "AUTOMATIC_KEY_ROTATION_LEAD_DAYS", default=7, minimum=1
)
AUTOMATIC_KEY_ROTATION_CHECK_INTERVAL_SECONDS = _read_bounded_integer(
    "AUTOMATIC_KEY_ROTATION_CHECK_INTERVAL_SECONDS", default=300, minimum=60
)
AUTOMATIC_KEY_ROTATION_MAX_CONCURRENT = _read_bounded_integer(
    "AUTOMATIC_KEY_ROTATION_MAX_CONCURRENT", default=3, minimum=1
)
SUPAVISOR_INTERNAL_URL = os.getenv(
    "SUPAVISOR_INTERNAL_URL", "http://supabase-pooler:4000"
).rstrip("/")
REALTIME_INTERNAL_URL = os.getenv(
    "REALTIME_INTERNAL_URL", "http://realtime-dev.supabase-realtime:4000"
).rstrip("/")
STUDIO_CACHE_INVALIDATION_URL = os.getenv(
    "STUDIO_CACHE_INVALIDATION_URL", "https://nginx:443"
).rstrip("/")
STUDIO_CACHE_INVALIDATION_VERIFY_TLS = os.getenv(
    "STUDIO_CACHE_INVALIDATION_VERIFY_TLS", "true"
).strip().lower() in {"1", "true", "yes", "on"}
STUDIO_CACHE_INVALIDATION_CA_FILE = os.getenv(
    "STUDIO_CACHE_INVALIDATION_CA_FILE", "/docker/push-certs/ca.pem"
).strip()
STUDIO_CACHE_INVALIDATION_SCHEME = urllib.parse.urlparse(
    STUDIO_CACHE_INVALIDATION_URL
).scheme.lower()
if STUDIO_CACHE_INVALIDATION_SCHEME not in {"http", "https"}:
    raise RuntimeError("STUDIO_CACHE_INVALIDATION_URL must use http or https")
if (
    STUDIO_CACHE_INVALIDATION_SCHEME == "https"
    and not STUDIO_CACHE_INVALIDATION_VERIFY_TLS
):
    raise RuntimeError(
        "STUDIO_CACHE_INVALIDATION_VERIFY_TLS must remain enabled for HTTPS"
    )
PG_META_ALLOWED_HOSTS = {
    host.strip().lower()
    for host in os.getenv("PG_META_ALLOWED_HOSTS", "postgres-meta-global").split(",")
    if host.strip()
}


def build_studio_cache_ssl_context() -> bool | ssl.SSLContext:
    """Valida CA e hostname quando a invalidação usa HTTPS."""
    if STUDIO_CACHE_INVALIDATION_SCHEME != "https":
        return True
    context = ssl.create_default_context(
        cafile=STUDIO_CACHE_INVALIDATION_CA_FILE or None
    )
    context.check_hostname = True
    return context


def _validate_pg_meta_internal_url(raw_url: str) -> str:
    parsed = urllib.parse.urlparse(raw_url.strip().rstrip("/"))
    if parsed.scheme not in {"http", "https"}:
        raise RuntimeError("Invalid PG_META_INTERNAL_URL: scheme must use http or https")
    if not parsed.hostname:
        raise RuntimeError("Invalid PG_META_INTERNAL_URL: missing hostname")
    if parsed.username or parsed.password:
        raise RuntimeError("Invalid PG_META_INTERNAL_URL: userinfo is not allowed")
    if parsed.path not in {"", "/"}:
        raise RuntimeError("Invalid PG_META_INTERNAL_URL: path is not allowed")
    if parsed.query or parsed.fragment or parsed.params:
        raise RuntimeError(
            "Invalid PG_META_INTERNAL_URL: query, params and fragment are not allowed"
        )
    if parsed.hostname.lower() not in PG_META_ALLOWED_HOSTS:
        raise RuntimeError(
            "Invalid PG_META_INTERNAL_URL: hostname is not in PG_META_ALLOWED_HOSTS"
        )
    return urllib.parse.urlunparse(parsed)


PG_META_INTERNAL_URL = _validate_pg_meta_internal_url(
    os.getenv("PG_META_INTERNAL_URL", "http://postgres-meta-global:8080")
)

for key_name, key_value in {
    "DB_DSN": DB_DSN,
    "PROJECT_SECRETS_MASTER_KEY": PROJECT_SECRETS_MASTER_KEY,
    "PG_META_CRYPTO_KEY": PG_META_CRYPTO_KEY,
    "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": STUDIO_SERVICE_KEY_ENCRYPTION_KEY,
    "NGINX_HMAC_SECRET": NGINX_HMAC_SECRET,
    "STUDIO_GATEWAY_HMAC_SECRET": STUDIO_GATEWAY_HMAC_SECRET,
    "PROJECTS_API_HMAC_SECRET": PROJECTS_API_HMAC_SECRET,
    "ASSISTANT_EXECUTION_HMAC_SECRET": ASSISTANT_EXECUTION_HMAC_SECRET,
    "EDGE_BUNDLER_HMAC_SECRET": EDGE_BUNDLER_HMAC_SECRET,
    "LOGFLARE_PRIVATE_ACCESS_TOKEN": LOGFLARE_PRIVATE_ACCESS_TOKEN,
    "HOST_AGENT_HMAC_SECRET": HOST_AGENT_HMAC_SECRET,
}.items():
    if not key_value:
        raise RuntimeError(f"Missing {key_name} environment variable")

assert STUDIO_GATEWAY_HMAC_SECRET
assert PROJECTS_API_HMAC_SECRET
assert ASSISTANT_EXECUTION_HMAC_SECRET
assert EDGE_BUNDLER_HMAC_SECRET
assert PROJECT_SECRETS_MASTER_KEY
assert PG_META_CRYPTO_KEY
assert STUDIO_SERVICE_KEY_ENCRYPTION_KEY

if not re.fullmatch(r"[0-9a-f]{64}", ASSISTANT_EXECUTION_HMAC_SECRET):
    raise RuntimeError(
        "ASSISTANT_EXECUTION_HMAC_SECRET must be 64 lowercase hexadecimal characters"
    )
for previous_exec in ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS:
    if not re.fullmatch(r"[0-9a-f]{64}", previous_exec):
        raise RuntimeError(
            "ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS entries must be 64 lowercase hexadecimal characters"
        )
if not re.fullmatch(r"[0-9a-f]{64}", EDGE_BUNDLER_HMAC_SECRET):
    raise RuntimeError(
        "EDGE_BUNDLER_HMAC_SECRET must be 64 lowercase hexadecimal characters"
    )
for previous_bundler in EDGE_BUNDLER_HMAC_SECRET_PREVIOUS:
    if not re.fullmatch(r"[0-9a-f]{64}", previous_bundler):
        raise RuntimeError(
            "EDGE_BUNDLER_HMAC_SECRET_PREVIOUS entries must be 64 lowercase hexadecimal characters"
        )
if hmac.compare_digest(STUDIO_GATEWAY_HMAC_SECRET, PROJECTS_API_HMAC_SECRET):
    raise RuntimeError(
        "STUDIO_GATEWAY_HMAC_SECRET and PROJECTS_API_HMAC_SECRET must be distinct"
    )
for secret_name, secret_value in {
    "NGINX_HMAC_SECRET": NGINX_HMAC_SECRET,
    "HOST_AGENT_HMAC_SECRET": HOST_AGENT_HMAC_SECRET,
    "STUDIO_GATEWAY_HMAC_SECRET": STUDIO_GATEWAY_HMAC_SECRET,
    "PROJECTS_API_HMAC_SECRET": PROJECTS_API_HMAC_SECRET,
}.items():
    assert secret_value
    if hmac.compare_digest(ASSISTANT_EXECUTION_HMAC_SECRET, secret_value):
        raise RuntimeError(
            f"ASSISTANT_EXECUTION_HMAC_SECRET must be distinct from {secret_name}"
        )
for secret_name, secret_value in {
    "NGINX_HMAC_SECRET": NGINX_HMAC_SECRET,
    "HOST_AGENT_HMAC_SECRET": HOST_AGENT_HMAC_SECRET,
    "STUDIO_GATEWAY_HMAC_SECRET": STUDIO_GATEWAY_HMAC_SECRET,
    "PROJECTS_API_HMAC_SECRET": PROJECTS_API_HMAC_SECRET,
    "ASSISTANT_EXECUTION_HMAC_SECRET": ASSISTANT_EXECUTION_HMAC_SECRET,
}.items():
    assert secret_value
    if hmac.compare_digest(EDGE_BUNDLER_HMAC_SECRET, secret_value):
        raise RuntimeError(
            f"EDGE_BUNDLER_HMAC_SECRET must be distinct from {secret_name}"
        )

try:
    project_secret_manager = ProjectSecretManager(
        PROJECT_SECRETS_MASTER_KEY,
        wrapping_key_id=PROJECT_SECRETS_MASTER_KEY_ID,
        previous_master_keys=PROJECT_SECRETS_PREVIOUS_MASTER_KEYS,
    )
    _service_key_fernets = [
        Fernet(STUDIO_SERVICE_KEY_ENCRYPTION_KEY.encode()),
        *(
            Fernet(key.encode())
            for key in STUDIO_SERVICE_KEY_PREVIOUS_ENCRYPTION_KEYS
            if key != STUDIO_SERVICE_KEY_ENCRYPTION_KEY
        ),
    ]
    service_key_transport_fernet = MultiFernet(_service_key_fernets)
except (ProjectSecretError, ValueError) as exc:
    raise RuntimeError(
        "Invalid project-secret or Studio service-key encryption key. "
        "Use Fernet.generate_key()."
    ) from exc

for key_name, key_value in {
    "PG_META_CRYPTO_KEY": PG_META_CRYPTO_KEY,
    "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": STUDIO_SERVICE_KEY_ENCRYPTION_KEY,
}.items():
    if hmac.compare_digest(key_value, PROJECT_SECRETS_MASTER_KEY):
        raise RuntimeError(f"{key_name} must be distinct from PROJECT_SECRETS_MASTER_KEY")
