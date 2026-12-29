"""Renderizacao dos arquivos gerados por template de um projeto.

Portado da Projects API (antiga ``_sync_project_nginx_generated_files``)
para o host-agent, que agora e o unico componente que materializa nginx,
Dockerfile e docker-compose do projeto durante o recreate.
"""

from __future__ import annotations

import importlib.util
import os
import re
import tempfile
from pathlib import Path

from .envfile import read_canonical_env_value
from .security import ensure_inside
from .mailer_runtime import prepare_mailer_files


def _ensure_project_internal_subnet(
    root: Path, scripts_dir: Path, project_dir: Path, project: str
) -> str:
    env_path = ensure_inside(project_dir, project_dir / ".env")
    existing = read_canonical_env_value(env_path, "PROJECT_INTERNAL_SUBNET")
    if existing:
        return existing
    allocator_path = scripts_dir / "allocate_project_subnet.py"
    spec = importlib.util.spec_from_file_location("allocate_project_subnet", allocator_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("allocate_project_subnet.py ausente")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    subnet = str(module.allocate_project_internal_subnet(project, root / "projects"))
    current_text = env_path.read_text(encoding="utf-8")
    separator = "" if not current_text or current_text.endswith("\n") else "\n"
    updated = f"{current_text}{separator}PROJECT_INTERNAL_SUBNET={subnet}\n"
    existing_mode = env_path.stat().st_mode & 0o777
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".env.", suffix=".tmp", dir=env_path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, existing_mode)
        os.replace(temporary_name, env_path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return subnet


def _escape_nginx_regex(value: str) -> str:
    return re.sub(r'([.\\^$*+?()\[\]{}|"])', r"\\\1", value)


def _normalize_public_base_url(url: str, proto: str | None = None) -> str:
    normalized = url.rstrip("/")
    if not re.match(r"^https?://", normalized):
        normalized_proto = (proto or "").strip().lower()
        if normalized_proto not in {"http", "https"}:
            raise RuntimeError(
                "SERVER_PROTO deve ser http ou https quando SERVER_URL nao inclui esquema"
            )
        normalized = f"{normalized_proto}://{normalized}"
    return normalized


def _render_template(template_path: Path, output_path: Path, replacements: dict[str, str]) -> None:
    content = template_path.read_text(encoding="utf-8")
    content = content.replace("        # HOST_AGENT_PUBLIC_ASSETS", replacements.get("host_agent_public_assets", ""))
    for key, value in replacements.items():
        content = content.replace(f"{{{{{key}}}}}", value)
    unresolved = sorted(set(re.findall(r"\{\{[a-z0-9_]+\}\}", content)))
    if unresolved:
        raise RuntimeError(
            f"Template {template_path.name} possui placeholders sem valor: "
            + ", ".join(unresolved)
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = output_path.stat().st_mode & 0o777 if output_path.exists() else 0o600
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, existing_mode)
        os.replace(temporary_name, output_path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def _build_replacements(root: Path, project_dir: Path, project: str) -> dict[str, str]:
    root_env_path = root / ".env"
    server_url = read_canonical_env_value(root_env_path, "SERVER_URL")
    server_proto = read_canonical_env_value(root_env_path, "SERVER_PROTO")
    host_project_root = read_canonical_env_value(
        root_env_path, "HOST_PROJECT_ROOT"
    )
    if not server_url:
        raise RuntimeError("SERVER_URL ausente no .env raiz")
    if not host_project_root:
        raise RuntimeError("HOST_PROJECT_ROOT ausente no .env raiz")

    required_project_keys = (
        "ANON_KEY_PROJETO",
        "SERVICE_ROLE_KEY_PROJETO",
        "JWT_SECRET_PROJETO",
        "API_GATEWAY_TOKEN_PROJETO",
        "PROJECT_UUID",
        "PROJECT_PUBLIC_REF",
    )
    project_env_path = project_dir / ".env"
    raw_project_env = {
        key: read_canonical_env_value(project_env_path, key)
        for key in required_project_keys
    }
    missing = [key for key, value in raw_project_env.items() if not value]
    if missing:
        raise RuntimeError(
            f".env do projeto '{project}' sem chaves obrigatorias: {', '.join(missing)}"
        )
    project_env = {
        key: value
        for key, value in raw_project_env.items()
        if value is not None
    }
    if not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        project_env["PROJECT_UUID"],
    ):
        raise RuntimeError("PROJECT_UUID invalido no .env do projeto")
    if not re.fullmatch(
        r"[a-f0-9]{64}", project_env["API_GATEWAY_TOKEN_PROJETO"]
    ):
        raise RuntimeError("API_GATEWAY_TOKEN_PROJETO invalido no .env do projeto")
    if not re.fullmatch(
        r"[A-Za-z0-9_-]{43}=?", project_env["JWT_SECRET_PROJETO"]
    ):
        raise RuntimeError("JWT_SECRET_PROJETO invalido no .env do projeto")
    jwt_re = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
    if not jwt_re.fullmatch(project_env["ANON_KEY_PROJETO"]):
        raise RuntimeError("ANON_KEY_PROJETO invalida no .env do projeto")
    if not jwt_re.fullmatch(project_env["SERVICE_ROLE_KEY_PROJETO"]):
        raise RuntimeError("SERVICE_ROLE_KEY_PROJETO invalida no .env do projeto")

    public_base_url = _normalize_public_base_url(server_url, server_proto)
    public_ref = project_env["PROJECT_PUBLIC_REF"]
    if not re.fullmatch(r"[a-z]{20}", public_ref):
        raise RuntimeError("PROJECT_PUBLIC_REF invalido no .env do projeto")
    project_public_url = f"{public_base_url}/{public_ref}"

    return {
        "anon_key": project_env["ANON_KEY_PROJETO"],
        "service_role_key": project_env["SERVICE_ROLE_KEY_PROJETO"],
        "project_id": project,
        "project_uuid": project_env["PROJECT_UUID"],
        "project_public_ref": public_ref,
        "jwt_secret": project_env["JWT_SECRET_PROJETO"],
        "api_gateway_token": project_env["API_GATEWAY_TOKEN_PROJETO"],
        "server_url": server_url,
        "server_url_regex": _escape_nginx_regex(server_url),
        "public_base_url": public_base_url,
        "project_public_url": project_public_url,
        "project_auth_external_url": f"{project_public_url}/auth/v1",
        "project_root": host_project_root,
    }


def sync_project_generated_files(
    *,
    root: Path,
    scripts_dir: Path,
    project_dir: Path,
    project: str,
) -> None:
    """Regenera nginx.conf, Dockerfile e docker-compose.yml do projeto."""
    replacements = _build_replacements(root, project_dir, project)
    replacements["host_agent_public_assets"] = prepare_mailer_files(root, scripts_dir, project_dir)
    _ensure_project_internal_subnet(root, scripts_dir, project_dir, project)

    nginx_config_path = ensure_inside(
        project_dir, project_dir / "nginx" / f"nginx_{project}.conf"
    )
    _render_template(scripts_dir / "nginxtemplate", nginx_config_path, replacements)
    nginx_config_path.chmod(0o600)

    _render_template(
        scripts_dir / "Dockerfile",
        ensure_inside(project_dir, project_dir / "Dockerfile"),
        replacements,
    )
    _render_template(
        scripts_dir / "dockercomposetemplate",
        ensure_inside(project_dir, project_dir / "docker-compose.yml"),
        replacements,
    )
