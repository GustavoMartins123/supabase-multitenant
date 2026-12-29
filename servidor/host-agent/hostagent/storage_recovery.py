"""Automatic recovery for stale Storage tenant maintenance journals."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import socket
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import AgentConfig
from .envfile import read_canonical_env_value
from .host_agent_protocol import ProjectNameValidator, is_valid_uuid, sanitize_output
from .security import PathConfinementError, resolve_project_dir

logger = logging.getLogger("hostagent.storage_recovery")

JOURNAL_RELATIVE_DIR = Path(".host-agent-state") / "storage-maintenance"
LEASE_REAP_GRACE_SECONDS = 60

RestoreTenantFn = Callable[[AgentConfig, str, str], Awaitable[None]]


def maintenance_journal_dir(root: Path) -> Path:
    return root / JOURNAL_RELATIVE_DIR


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _fsync_dir(directory: Path) -> None:
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def remove_maintenance_journal(journal_path: Path) -> None:
    if (
        journal_path.is_symlink()
        or journal_path.parent.is_symlink()
        or journal_path.parent.parent.is_symlink()
    ):
        logger.warning("recusando remover journal symlink: %s", journal_path)
        return
    try:
        journal_path.unlink()
    except FileNotFoundError:
        return
    _fsync_dir(journal_path.parent)


def _read_journal(journal_path: Path) -> dict[str, Any] | None:
    if (
        journal_path.is_symlink()
        or journal_path.parent.is_symlink()
        or journal_path.parent.parent.is_symlink()
    ):
        logger.warning("ignorando journal de manutencao symlink: %s", journal_path)
        return None
    try:
        raw = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("journal de manutencao ilegivel (%s): %s", journal_path, exc)
        return None
    if not isinstance(raw, dict):
        logger.warning("journal de manutencao invalido (nao-objeto): %s", journal_path)
        return None
    return raw


def _parse_command_uuid(raw: Any) -> uuid.UUID | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


async def restore_tenant_connection_via_script(
    config: AgentConfig,
    tenant_uuid: str,
    project_name: str,
    *,
    journal_dir: Path | None = None,
) -> None:
    """Restore canonical databasePoolUrl using storage_multitenant.sh."""
    root = config.root
    storage_lib = config.scripts_dir / "lib" / "storage_multitenant.sh"
    if not storage_lib.is_file():
        raise RuntimeError(f"Biblioteca ausente: {storage_lib}")
    target_journal_dir = journal_dir or maintenance_journal_dir(root)
    script = (
        "set -euo pipefail; "
        f"set -a; source {shlex.quote(str(root / '.env'))}; set +a; "
        f"source {shlex.quote(str(storage_lib))}; "
        f"storage_patch_tenant_connection {shlex.quote(tenant_uuid)} {shlex.quote(project_name)}"
    )
    env = os.environ.copy()
    env["STORAGE_MAINTENANCE_JOURNAL_DIR"] = str(target_journal_dir)
    proc = await asyncio.create_subprocess_exec(
        "bash",
        "-c",
        script,
        cwd=str(root),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        detail = sanitize_output(stderr.decode(errors="replace").strip(), tail_limit=400)
        raise RuntimeError(
            f"storage_patch_tenant_connection falhou (exit={proc.returncode}): {detail or 'sem detalhe'}"
        )


async def _should_recover_journal(
    pool: Any,
    *,
    project_name: str,
    command_id: uuid.UUID | None,
    pid: int | None,
    journal_hostname: str | None,
    busy_projects: set[str],
) -> bool:
    if project_name in busy_projects:
        return False

    local_host = socket.gethostname()
    same_host = not journal_hostname or journal_hostname == local_host
    pid_dead = pid is not None and same_host and not is_pid_alive(pid)
    pid_live = pid is not None and same_host and is_pid_alive(pid)

    running_rows = await pool.fetch(
        """
        SELECT id,
               (lease_expires_at < now() - make_interval(secs => $2)) AS lease_expired
        FROM host_agent_commands
        WHERE status = 'running'
          AND (
              project = $1
              OR args->>'original_name' = $1
          )
        """,
        project_name,
        LEASE_REAP_GRACE_SECONDS,
    )
    if running_rows:
        for row in running_rows:
            if row["lease_expired"]:
                continue
            if command_id is not None and row["id"] == command_id and pid_dead:
                continue
            return False
        return True

    if command_id is not None:
        command_status = await pool.fetchval(
            "SELECT status FROM host_agent_commands WHERE id = $1",
            command_id,
        )
        if command_status in {"done", "failed", "cancelled"}:
            return True

    if pid_live:
        return False
    return True


async def recover_stale_storage_maintenance_journals(
    pool: Any,
    config: AgentConfig,
    *,
    busy_projects: set[str],
    journal_dir: Path | None = None,
    restore_fn: RestoreTenantFn | None = None,
) -> list[str]:
    """Scan stale maintenance journals and restore canonical tenant DB URLs."""
    target_dir = journal_dir or maintenance_journal_dir(config.root)
    if target_dir.parent.is_symlink() or target_dir.is_symlink() or not target_dir.is_dir():
        if target_dir.parent.is_symlink() or target_dir.is_symlink():
            logger.warning("diretorio de journals de manutencao e symlink: %s", target_dir)
        return []

    recovered: list[str] = []
    entries = sorted(target_dir.glob("*.json"))
    for journal_path in entries:
        data = _read_journal(journal_path)
        if data is None:
            continue

        tenant_uuid_raw = data.get("tenant_uuid")
        project_name_raw = data.get("project_name")
        if not is_valid_uuid(tenant_uuid_raw):
            logger.warning("journal com tenant_uuid invalido: %s", journal_path)
            continue
        tenant_uuid = str(tenant_uuid_raw).lower()
        if journal_path.stem.lower() != tenant_uuid:
            logger.warning(
                "journal %s diverge do tenant_uuid interno %s",
                journal_path.name,
                tenant_uuid,
            )
            continue
        if not ProjectNameValidator.is_valid(project_name_raw):
            logger.warning("journal com project_name invalido: %s", journal_path)
            continue
        project_name = str(project_name_raw)

        raw_pid = data.get("pid")
        pid = raw_pid if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and raw_pid > 0 else None
        raw_hostname = data.get("hostname")
        journal_hostname = raw_hostname.strip() if isinstance(raw_hostname, str) and raw_hostname.strip() else None
        command_id = _parse_command_uuid(data.get("command_id"))

        try:
            current_project_name = await pool.fetchval(
                "SELECT name FROM projects WHERE tenant_uuid = $1::uuid",
                tenant_uuid,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "nao foi possivel consultar projeto para journal %s: %s",
                tenant_uuid,
                exc,
            )
            continue

        effective_project_name = (
            str(current_project_name)
            if isinstance(current_project_name, str) and ProjectNameValidator.is_valid(current_project_name)
            else project_name
        )

        try:
            should_recover = await _should_recover_journal(
                pool,
                project_name=effective_project_name,
                command_id=command_id,
                pid=pid,
                journal_hostname=journal_hostname,
                busy_projects=busy_projects,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "nao foi possivel validar ownership do journal %s: %s",
                tenant_uuid,
                exc,
            )
            continue
        if not should_recover:
            continue

        try:
            project_dir = resolve_project_dir(
                config.projects_root, effective_project_name, must_exist=True
            )
        except PathConfinementError as exc:
            if current_project_name is None and exc.code == "project_dir_missing":
                logger.warning(
                    "projeto %s (%s) nao existe mais no control plane nem em disco; removendo journal obsoleto",
                    effective_project_name,
                    tenant_uuid,
                )
                remove_maintenance_journal(journal_path)
                continue
            logger.warning(
                "diretorio invalido ao recuperar journal %s (%s): %s",
                effective_project_name,
                tenant_uuid,
                exc.code,
            )
            continue

        raw_journal_dir = data.get("project_dir")
        if isinstance(raw_journal_dir, str) and raw_journal_dir.strip() and effective_project_name == project_name:
            try:
                recorded_dir = Path(raw_journal_dir).resolve()
                if recorded_dir != project_dir:
                    logger.warning(
                        "project_dir do journal %s diverge do diretorio canonico %s",
                        tenant_uuid,
                        project_dir,
                    )
                    continue
            except OSError:
                continue

        env_path = project_dir / ".env"
        try:
            env_uuid = read_canonical_env_value(env_path, "PROJECT_UUID")
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "nao foi possivel ler PROJECT_UUID de %s durante recuperacao do journal %s: %s",
                env_path,
                tenant_uuid,
                exc,
            )
            continue
        if not isinstance(env_uuid, str) or env_uuid.strip().lower() != tenant_uuid:
            logger.warning(
                "PROJECT_UUID de %s diverge do journal %s; ignorando recuperacao automatica",
                env_path,
                tenant_uuid,
            )
            continue

        logger.warning(
            "recuperando tenant Storage quiescido apos interrupcao: project=%s tenant=%s command_id=%s",
            effective_project_name,
            tenant_uuid,
            command_id or "none",
        )
        try:
            if restore_fn is not None:
                await restore_fn(config, tenant_uuid, effective_project_name)
            else:
                await restore_tenant_connection_via_script(
                    config,
                    tenant_uuid,
                    effective_project_name,
                    journal_dir=target_dir,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "falha ao recuperar tenant Storage %s (%s); mantendo journal para nova tentativa: %s",
                effective_project_name,
                tenant_uuid,
                sanitize_output(str(exc), tail_limit=400),
            )
            continue

        remove_maintenance_journal(journal_path)
        logger.info(
            "tenant Storage restaurado automaticamente: project=%s tenant=%s",
            effective_project_name,
            tenant_uuid,
        )
        recovered.append(tenant_uuid)

    return recovered
