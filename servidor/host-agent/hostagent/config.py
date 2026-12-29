"""Configuracao do host-agent, derivada do .env canonico do servidor."""

from __future__ import annotations

import math
import os
import socket
import urllib.parse
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import db
from .envfile import read_env_file
from .host_agent_protocol import COMMAND_TERM_GRACE, COMMAND_TIMEOUTS

DEFAULT_SHUTDOWN_GRACE = max(COMMAND_TIMEOUTS.values()) + max(COMMAND_TERM_GRACE.values())


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AgentConfig:
    root: Path
    projects_root: Path
    scripts_dir: Path
    backups_root: Path
    dsn: str
    hmac_secret: str
    worker_id: str
    poll_interval: float
    heartbeat_interval: float
    lease_seconds: int
    state_refresh_interval: float
    max_parallel_commands: int
    shutdown_grace: int
    schema_wait_timeout: float
    db_command_timeout: float
    studio_directory_url: str = ""
    studio_directory_secret: str = ""
    studio_directory_ca_file: str | None = None
    hmac_previous_secrets: tuple[str, ...] = ()
    tls_auto_renewal_interval: float = 21600.0


def _float_env(env: dict[str, str], key: str, default: float) -> float:
    raw = (os.environ.get(key) or env.get(key) or "").strip()
    return float(raw) if raw else default


def _int_env(env: dict[str, str], key: str, default: int) -> int:
    raw = (os.environ.get(key) or env.get(key) or "").strip()
    return int(raw) if raw else default


def _env_lookup(env: dict[str, str], key: str) -> str:
    return (os.environ.get(key) or env.get(key) or "").strip()


def _parse_csv_secrets(raw: str) -> tuple[str, ...]:
    seen: set[str] = set()
    values: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned and cleaned != "pass" and cleaned not in seen:
            seen.add(cleaned)
            values.append(cleaned)
    return tuple(values)


def build_db_dsn_from_env(env: dict[str, str]) -> str:
    """Resolve o DSN do agent: HOST_AGENT_DB_DSN explicito > host_agent_rw.

    Fail-closed: sem DSN explicito e sem HOST_AGENT_DB_PASSWORD util, o agent
    recusa iniciar — nao existe mais derivacao por POSTGRES_USER.
    """

    dsn = _env_lookup(env, "HOST_AGENT_DB_DSN")
    if dsn:
        return dsn

    agent_user = _env_lookup(env, "HOST_AGENT_DB_USER") or "host_agent_rw"
    agent_password = _env_lookup(env, "HOST_AGENT_DB_PASSWORD")
    if not agent_password or agent_password == "pass":
        raise ConfigError(
            "HOST_AGENT_DB_PASSWORD ausente ou placeholder; o fallback pelo "
            "POSTGRES_USER foi removido. Gere a senha e aplique as migrations "
            "(role host_agent_rw) antes de iniciar o agent."
        )
    db_name = (
        _env_lookup(env, "HOST_AGENT_DB_NAME")
        or env.get("POSTGRES_DB")
        or "postgres"
    )
    if not env.get("POSTGRES_HOST") or not env.get("POSTGRES_PORT"):
        raise ConfigError("POSTGRES_HOST/POSTGRES_PORT ausentes no .env")
    return (
        "postgresql://"
        f"{urllib.parse.quote(agent_user, safe='')}"
        f":{urllib.parse.quote(agent_password, safe='')}"
        f"@{env['POSTGRES_HOST']}:{env['POSTGRES_PORT']}/{db_name}"
    )

def load_config(root: str | Path) -> AgentConfig:
    root_path = Path(root).resolve()
    env_path = root_path / ".env"
    if not env_path.is_file():
        raise ConfigError(f".env do servidor nao encontrado em {env_path}")
    env = read_env_file(env_path)

    projects_root = (root_path / "projects").resolve()
    scripts_dir = (root_path / "generateProject").resolve()
    backups_root = (root_path / "backups").resolve()
    if not projects_root.is_dir():
        raise ConfigError(f"diretorio de projetos ausente: {projects_root}")
    if not scripts_dir.is_dir():
        raise ConfigError(f"diretorio de scripts ausente: {scripts_dir}")
    backups_root.mkdir(exist_ok=True)

    hmac_secret = (
        os.environ.get("HOST_AGENT_HMAC_SECRET")
        or env.get("HOST_AGENT_HMAC_SECRET")
        or ""
    ).strip()
    if not hmac_secret or hmac_secret == "pass":
        raise ConfigError("HOST_AGENT_HMAC_SECRET ausente ou placeholder")
    hmac_previous_secrets = tuple(
        item
        for item in _parse_csv_secrets(_env_lookup(env, "HOST_AGENT_HMAC_SECRET_PREVIOUS"))
        if item != hmac_secret
    )
    tls_auto_renewal_interval = _float_env(env, "TLS_AUTO_RENEWAL_INTERVAL_SECONDS", 21600.0)
    if not math.isfinite(tls_auto_renewal_interval) or tls_auto_renewal_interval < 0:
        raise ConfigError("TLS_AUTO_RENEWAL_INTERVAL_SECONDS deve ser finito e nao negativo")

    dsn = build_db_dsn_from_env(env)
    directory_url = _env_lookup(env, "STUDIO_CACHE_INVALIDATION_URL")
    directory_secret = _env_lookup(env, "PROJECTS_API_HMAC_SECRET")
    if not directory_url or not directory_secret:
        raise ConfigError("STUDIO_CACHE_INVALIDATION_URL/PROJECTS_API_HMAC_SECRET required for canonical user authorization")

    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    if "STUDIO_CACHE_INVALIDATION_CA_FILE" in os.environ:
        studio_directory_ca_file = os.environ["STUDIO_CACHE_INVALIDATION_CA_FILE"].strip() or None
    elif "STUDIO_CACHE_INVALIDATION_CA_FILE" in env:
        studio_directory_ca_file = env["STUDIO_CACHE_INVALIDATION_CA_FILE"].strip() or None
    else:
        studio_directory_ca_file = str(root_path / "certs" / "ca.pem")

    return AgentConfig(
        root=root_path,
        projects_root=projects_root,
        scripts_dir=scripts_dir,
        backups_root=backups_root,
        dsn=dsn,
        studio_directory_url=directory_url,
        studio_directory_secret=directory_secret,
        studio_directory_ca_file=studio_directory_ca_file,
        hmac_secret=hmac_secret,
        hmac_previous_secrets=hmac_previous_secrets,
        tls_auto_renewal_interval=tls_auto_renewal_interval,
        worker_id=worker_id,
        poll_interval=_float_env(env, "HOST_AGENT_POLL_INTERVAL", 2.0),
        heartbeat_interval=_float_env(env, "HOST_AGENT_HEARTBEAT_INTERVAL", 15.0),
        lease_seconds=_int_env(env, "HOST_AGENT_LEASE_SECONDS", 60),
        state_refresh_interval=_float_env(env, "HOST_AGENT_STATE_REFRESH_INTERVAL", 10.0),
        max_parallel_commands=_int_env(env, "HOST_AGENT_MAX_PARALLEL_COMMANDS", 3),
        shutdown_grace=_int_env(env, "HOST_AGENT_SHUTDOWN_GRACE", DEFAULT_SHUTDOWN_GRACE),
        schema_wait_timeout=_float_env(env, "HOST_AGENT_SCHEMA_WAIT_TIMEOUT", 180.0),
        db_command_timeout=_float_env(
            env, "HOST_AGENT_DB_COMMAND_TIMEOUT", db.DEFAULT_COMMAND_TIMEOUT
        ),
    )
