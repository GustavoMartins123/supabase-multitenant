"""Leitura, validacao e escrita atomica das configuracoes de projeto."""

from contextlib import contextmanager
import fcntl
import os
import pathlib
import re
import tempfile
from typing import Iterator

from dotenv import dotenv_values
from fastapi import HTTPException


DEFAULT_PROJECTS_ROOT = pathlib.Path("/docker/projects")

SETTINGS_WHITELIST = {
    "DISABLE_SIGNUP",
    "ENABLE_EMAIL_SIGNUP",
    "ENABLE_EMAIL_AUTOCONFIRM",
    "ENABLE_ANONYMOUS_USERS",
    "ENABLE_PHONE_SIGNUP",
    "ENABLE_PHONE_AUTOCONFIRM",
    "JWT_EXPIRY",
    "GOTRUE_MAILER_OTP_EXP",
    "GOTRUE_PASSWORD_MIN_LENGTH",
    "PGRST_DB_SCHEMAS",
    "PGRST_DB_MAX_ROWS",
    "PGRST_DB_POOL",
    "PGRST_DB_POOL_TIMEOUT",
    "PGRST_DB_POOL_ACQUISITION_TIMEOUT",
    "FILE_SIZE_LIMIT",
    "ENABLE_IMAGE_TRANSFORMATION",
    "S3_PROTOCOL_ENABLED",
    "VECTOR_BUCKETS_ENABLED",
    "VECTOR_MAX_BUCKETS",
    "VECTOR_MAX_INDEXES",
    "EDGE_FUNCTIONS_ENABLED",
    "FUNCTIONS_ALLOWED_NETWORK_HOSTS",
}

BOOLEAN_SETTINGS = {
    "EDGE_FUNCTIONS_ENABLED",
    "DISABLE_SIGNUP",
    "ENABLE_EMAIL_SIGNUP",
    "ENABLE_EMAIL_AUTOCONFIRM",
    "ENABLE_ANONYMOUS_USERS",
    "ENABLE_PHONE_SIGNUP",
    "ENABLE_PHONE_AUTOCONFIRM",
    "GOTRUE_EXTERNAL_IMPLICIT_FLOW_ENABLED",
    "ENABLE_IMAGE_TRANSFORMATION",
    "S3_PROTOCOL_ENABLED",
    "VECTOR_BUCKETS_ENABLED",
}

INTEGER_SETTING_RANGES = {
    "JWT_EXPIRY": (60, 3153600000),
    "GOTRUE_MAILER_OTP_EXP": (60, 3153600000),
    "GOTRUE_PASSWORD_MIN_LENGTH": (6, 128),
    "PGRST_DB_MAX_ROWS": (1, 1000000000),
    "PGRST_DB_POOL": (1, 10000),
    "PGRST_DB_POOL_TIMEOUT": (1, 3153600000),
    "PGRST_DB_POOL_ACQUISITION_TIMEOUT": (1, 3153600000),
    "FILE_SIZE_LIMIT": (1, 9007199254740991),
    "VECTOR_MAX_BUCKETS": (1, 1000000),
    "VECTOR_MAX_INDEXES": (1, 1000000),
}

SCHEMA_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
FORBIDDEN_PGRST_SCHEMAS = frozenset(
    {
        "pg_catalog",
        "information_schema",
        "pg_toast",
        "_supavisor",
        "_analytics",
        "_realtime",
        "pgbouncer",
    }
)

SETTING_TO_SERVICES: dict[str, list[str]] = {
    "DISABLE_SIGNUP": ["auth"],
    "ENABLE_EMAIL_SIGNUP": ["auth"],
    "ENABLE_EMAIL_AUTOCONFIRM": ["auth"],
    "ENABLE_ANONYMOUS_USERS": ["auth"],
    "ENABLE_PHONE_SIGNUP": ["auth"],
    "ENABLE_PHONE_AUTOCONFIRM": ["auth"],
    "JWT_EXPIRY": ["auth", "rest"],
    "GOTRUE_MAILER_OTP_EXP": ["auth"],
    "GOTRUE_PASSWORD_MIN_LENGTH": ["auth"],
    "GOTRUE_EXTERNAL_IMPLICIT_FLOW_ENABLED": ["auth"],
    "PGRST_DB_SCHEMAS": ["rest"],
    "PGRST_DB_MAX_ROWS": ["rest"],
    "PGRST_DB_POOL": ["rest"],
    "PGRST_DB_POOL_TIMEOUT": ["rest"],
    "PGRST_DB_POOL_ACQUISITION_TIMEOUT": ["rest"],
    "FILE_SIZE_LIMIT": ["storage", "nginx"],
    "ENABLE_IMAGE_TRANSFORMATION": ["storage"],
    "S3_PROTOCOL_ENABLED": ["storage"],
    "VECTOR_BUCKETS_ENABLED": ["storage"],
    "VECTOR_MAX_BUCKETS": ["storage"],
    "VECTOR_MAX_INDEXES": ["storage"],
}


def _read_env_whitelisted(env_path: pathlib.Path) -> dict[str, str]:
    if env_path.is_symlink() or env_path.parent.is_symlink():
        raise ValueError("Caminho .env não pode usar symlink")
    all_values = {
        key: str(value)
        for key, value in dotenv_values(env_path).items()
        if value is not None
    }
    return {k: value for k, value in all_values.items() if k in SETTINGS_WHITELIST}


def get_project_file_size_limit(
    project_name: str,
    *,
    projects_root: pathlib.Path = DEFAULT_PROJECTS_ROOT,
) -> str:
    """Return the tenant upload limit without exposing the tenant env file."""
    try:
        values = dotenv_values(projects_root / project_name / ".env")
    except (OSError, ValueError) as exc:
        raise HTTPException(
            409, "Configuração de Storage do projeto indisponível"
        ) from exc

    value = str(values.get("FILE_SIZE_LIMIT") or "").strip()
    if re.fullmatch(r"[0-9]+", value) and int(value) > 0:
        return value
    raise HTTPException(409, "FILE_SIZE_LIMIT ausente ou inválido no projeto")


def _normalize_setting_value(key: str, raw_value: str) -> str:
    raw_str = str(raw_value)
    if "\n" in raw_str or "\r" in raw_str or "\x00" in raw_str:
        raise HTTPException(
            400, f"{key}: valor não pode conter quebra de linha ou byte nulo"
        )
    value = raw_str.strip()
    if not value and key != "FUNCTIONS_ALLOWED_NETWORK_HOSTS":
        raise HTTPException(400, f"{key}: valor obrigatório")

    if key in BOOLEAN_SETTINGS:
        normalized = value.lower()
        if normalized not in {"true", "false"}:
            raise HTTPException(400, f"{key}: use true ou false")
        return normalized

    int_range = INTEGER_SETTING_RANGES.get(key)
    if int_range:
        if not re.fullmatch(r"[0-9]+", value):
            raise HTTPException(400, f"{key}: use apenas números inteiros")
        parsed = int(value)
        min_value, max_value = int_range
        if parsed < min_value or parsed > max_value:
            raise HTTPException(
                400,
                f"{key}: use um valor entre {min_value} e {max_value}",
            )
        return str(parsed)

    if key == "FUNCTIONS_ALLOWED_NETWORK_HOSTS":
        from app.functions_network import network_hosts
        try:
            return ",".join(network_hosts(value))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    if key == "PGRST_DB_SCHEMAS":
        schemas = [part.strip() for part in value.split(",")]
        if not schemas or any(not part for part in schemas):
            raise HTTPException(400, f"{key}: informe schemas separados por vírgula")
        for schema in schemas:
            lowered = schema.lower()
            if (
                not SCHEMA_NAME_RE.fullmatch(schema)
                or lowered in FORBIDDEN_PGRST_SCHEMAS
                or lowered.startswith(("pg_toast", "pg_temp"))
            ):
                raise HTTPException(400, f"{key}: schema inválido: {schema}")
        return ",".join(dict.fromkeys(schemas))

    raise HTTPException(400, f"{key}: configuração sem validador")


def _normalize_settings_updates(settings: dict[str, str]) -> dict[str, str]:
    invalid_keys = set(settings.keys()) - SETTINGS_WHITELIST
    if invalid_keys:
        raise HTTPException(
            400,
            f"Variáveis não permitidas: {', '.join(sorted(invalid_keys))}",
        )

    if not settings:
        raise HTTPException(400, "Nenhuma configuração enviada")

    return {
        key: _normalize_setting_value(key, value) for key, value in settings.items()
    }


@contextmanager
def project_env_lock(env_path: pathlib.Path) -> Iterator[None]:
    """Serialize read-modify-write operations on a project's .env file."""
    if env_path.is_symlink() or env_path.parent.is_symlink():
        raise ValueError("Caminho .env não pode usar symlink")
    lock_path = env_path.parent / f"{env_path.name}.lock"
    if lock_path.is_symlink():
        raise ValueError("Caminho de lock do .env não pode usar symlink")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _write_env_whitelisted(
    env_path: pathlib.Path,
    updates: dict[str, str],
    *,
    _locked: bool = False,
) -> None:
    if env_path.is_symlink() or env_path.parent.is_symlink():
        raise ValueError("Caminho .env não pode usar symlink")

    for key, value in updates.items():
        if not isinstance(key, str) or not ENV_KEY_RE.fullmatch(key):
            raise ValueError(f"Chave de ambiente inválida: {key!r}")
        if not isinstance(value, str) or "\n" in value or "\r" in value or "\x00" in value:
            raise ValueError(f"Valor inválido para {key}: contém quebra de linha ou byte nulo")

    def _apply_locked() -> None:
        if env_path.is_symlink() or env_path.parent.is_symlink():
            raise ValueError("Caminho .env não pode usar symlink")

        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        updated_keys: set[str] = set()
        new_lines: list[str] = []

        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                new_lines.append(line)
                continue
            if "=" in stripped:
                key = stripped.split("=", 1)[0].strip()
                if key in updates and key in SETTINGS_WHITELIST:
                    value = updates[key]
                    new_lines.append(f"{key}={value}\n")
                    updated_keys.add(key)
                    continue

            new_lines.append(line)

        for key, value in updates.items():
            if key not in updated_keys and key in SETTINGS_WHITELIST:
                new_lines.append(f"{key}={value}\n")

        original = os.stat(env_path)
        temp_path: pathlib.Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                newline="",
                dir=env_path.parent,
                prefix=f".{env_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temp_file:
                temp_path = pathlib.Path(temp_file.name)
                os.chmod(temp_file.fileno(), 0o600)
                temp_file.writelines(new_lines)
                temp_file.flush()
                os.fsync(temp_file.fileno())
            os.chmod(temp_path, 0o600)
            temp_stat = os.stat(temp_path)
            if (temp_stat.st_uid, temp_stat.st_gid) != (
                original.st_uid,
                original.st_gid,
            ):
                os.chown(temp_path, original.st_uid, original.st_gid)
            if env_path.is_symlink() or env_path.parent.is_symlink():
                raise ValueError("Caminho .env não pode usar symlink")
            os.replace(temp_path, env_path)
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    if _locked:
        _apply_locked()
    else:
        with project_env_lock(env_path):
            _apply_locked()


def _get_affected_services(changed_keys: list[str]) -> list[str]:
    services: set[str] = set()
    for key in changed_keys:
        for svc in SETTING_TO_SERVICES.get(key, []):
            services.add(svc)
    return sorted(services)
