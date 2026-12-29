"""Acesso do host-agent ao Postgres do control plane.

O agent nao cria schema: as tabelas ``host_agent_commands``,
``host_agent_workers`` e ``project_container_state`` sao criadas pelas
migrations do control plane, aplicadas por
``python -m app.schema_migrations apply`` antes de a Projects API subir.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import asyncpg


DEFAULT_COMMAND_TIMEOUT = 30.0
INACTIVE_CONNECTION_LIFETIME = 60.0
COMMAND_EVENTS_CHANNEL = "host_agent_command_events"


class HostAgentSchemaTimeout(RuntimeError):
    """O control plane ainda nao publicou o schema exigido pelo agent."""


async def host_agent_schema_ready(dsn: str) -> bool:
    """Confere as tabelas minimas sem tentar cria-las no host-agent."""
    connection = await asyncpg.connect(dsn, timeout=5)
    try:
        return bool(
            await connection.fetchval(
                """
                SELECT
                    to_regclass('host_agent_workers') IS NOT NULL
                    AND to_regclass('host_agent_commands') IS NOT NULL
                    AND to_regclass('project_container_state') IS NOT NULL
                    AND EXISTS (
                        SELECT 1
                        FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND table_name = 'projects'
                          AND column_name = 'tenant_uuid'
                    )
                    AND EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND table_name = 'projects' AND column_name = 'public_ref'
                    )
                """
            )
        )
    finally:
        await connection.close()


async def wait_for_host_agent_schema(
    dsn: str,
    *,
    timeout: float,
    poll_interval: float = 2.0,
) -> None:
    """Aguarda as migrations do control plane antes de iniciar o worker."""
    timeout = max(0.0, timeout)
    poll_interval = max(0.1, poll_interval)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last_error: Exception | None = None

    while True:
        try:
            if await host_agent_schema_ready(dsn):
                return
            last_error = None
        except (
            OSError,
            ValueError,
            asyncpg.PostgresError,
            asyncio.TimeoutError,
        ) as exc:
            last_error = exc

        remaining = deadline - loop.time()
        if remaining <= 0:
            detail = (
                f" Ultimo erro de conexao: {type(last_error).__name__}."
                if last_error is not None
                else " As tabelas do host-agent ainda nao existem."
            )
            raise HostAgentSchemaTimeout(
                f"Schema do host-agent indisponivel apos {timeout:g}s.{detail}"
            )
        await asyncio.sleep(min(poll_interval, remaining))


async def create_pool(
    dsn: str,
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
) -> asyncpg.Pool:
    """Pool com prazo em toda query e reciclagem agressiva de conexao ociosa.

    Sem ``command_timeout`` uma query fica pendurada indefinidamente num
    socket TCP morto (pooler reiniciado sob o agent) e os loops do agent
    param de progredir em silencio. ``max_inactive_connection_lifetime``
    fecha (via ``terminate()``, sem I/O) conexoes ociosas, de modo que o
    pool nao carrega sockets obsoletos apos o pooler voltar.
    """
    return await asyncpg.create_pool(
        dsn,
        min_size=1,
        max_size=5,
        command_timeout=command_timeout,
        max_inactive_connection_lifetime=INACTIVE_CONNECTION_LIFETIME,
    )


async def register_worker(pool: asyncpg.Pool, worker_id: str, hostname: str, pid: int, version: str) -> None:
    await pool.execute(
        """
        INSERT INTO host_agent_workers(worker_id, hostname, pid, version)
        VALUES($1, $2, $3, $4)
        ON CONFLICT (worker_id) DO UPDATE
        SET last_heartbeat_at = now(), stopped_at = NULL
        """,
        worker_id,
        hostname,
        pid,
        version,
    )


async def heartbeat_worker(pool: asyncpg.Pool, worker_id: str) -> None:
    await pool.execute(
        "UPDATE host_agent_workers SET last_heartbeat_at = now() WHERE worker_id = $1",
        worker_id,
    )


async def mark_worker_stopped(pool: asyncpg.Pool, worker_id: str) -> None:
    await pool.execute(
        "UPDATE host_agent_workers SET stopped_at = now() WHERE worker_id = $1",
        worker_id,
    )


async def lease_next_command(
    pool: asyncpg.Pool,
    worker_id: str,
    lease_seconds: int,
    busy_projects: set[str],
) -> asyncpg.Record | None:
    """Faz o lease atomico do proximo comando elegivel.

    ``FOR UPDATE SKIP LOCKED`` serializa multiplos agents; a subquery
    tambem pula projetos com comando em execucao (local ou remoto) para
    manter a serializacao por projeto.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT id, project, args
                FROM host_agent_commands c
                WHERE c.status = 'queued'
                  AND NOT (ARRAY[c.project, c.args->>'original_name'] && $1::text[])
                  AND NOT EXISTS (
                      SELECT 1 FROM host_agent_commands r
                      WHERE ARRAY[r.project, r.args->>'original_name'] && ARRAY[c.project, c.args->>'original_name']
                        AND r.status = 'running'
                  )
                ORDER BY c.created_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                sorted(busy_projects),
            )
            if row is None:
                return None
            args = row["args"]
            if isinstance(args, str):
                args = json.loads(args)
            resources = sorted({row["project"], *[args[name] for name in ("original_name",) if isinstance(args.get(name), str)]})
            for resource in resources:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    f"host-agent-project:{resource}",
                )
            still_running = await conn.fetchval(
                """
                SELECT 1 FROM host_agent_commands
                WHERE ARRAY[project, args->>'original_name'] && $1::text[] AND status = 'running'
                LIMIT 1
                """,
                resources,
            )
            if still_running is not None:
                return None
            return await conn.fetchrow(
                """
                UPDATE host_agent_commands
                SET status = 'running',
                    worker_id = $2,
                    lease_seconds = $3::integer,
                    lease_expires_at = now() + make_interval(secs => $3::integer),
                    heartbeat_at = now(),
                    started_at = COALESCE(started_at, now()),
                    updated_at = now()
                WHERE id = $1 AND status = 'queued'
                RETURNING *
                """,
                row["id"],
                worker_id,
                lease_seconds,
            )


async def heartbeat_command(
    pool: asyncpg.Pool,
    command_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int,
    *,
    stdout_tail: str | None = None,
    stderr_tail: str | None = None,
    progress: int | None = None,
    current_step: str | None = None,
    message: str | None = None,
) -> bool:
    notify = progress is not None or current_step is not None or message is not None
    updated = await pool.fetchval(
        """
        WITH updated AS (
            UPDATE host_agent_commands
            SET lease_expires_at = now() + make_interval(secs => $3::integer),
                heartbeat_at = now(),
                stdout_tail = COALESCE($4, stdout_tail),
                stderr_tail = COALESCE($5, stderr_tail),
                progress = COALESCE($6, progress),
                current_step = COALESCE($7, current_step),
                message = COALESCE($8, message),
                updated_at = now()
            WHERE id = $1 AND worker_id = $2 AND status = 'running'
            RETURNING id
        )
        SELECT CASE
            WHEN $9::boolean THEN pg_notify($10, id::text) IS NOT NULL
            ELSE true
        END
        FROM updated
        """,
        command_id,
        worker_id,
        lease_seconds,
        stdout_tail,
        stderr_tail,
        progress,
        current_step,
        message,
        notify,
        COMMAND_EVENTS_CHANNEL,
    )
    return updated is not None


async def finish_command(
    pool: asyncpg.Pool,
    command_id: uuid.UUID,
    worker_id: str,
    *,
    status: str,
    exit_code: int | None = None,
    error_code: str | None = None,
    stdout_tail: str | None = None,
    stderr_tail: str | None = None,
    result: dict[str, Any] | None = None,
    message: str | None = None,
    progress: int | None = None,
    current_step: str | None = None,
) -> bool:
    """Finaliza o comando; no-op se a API ja o marcou como expirado."""
    notified = await pool.fetchval(
        """
        WITH updated AS (
            UPDATE host_agent_commands
            SET status = $3,
                exit_code = $4,
                error_code = $5,
                stdout_tail = COALESCE($6, stdout_tail),
                stderr_tail = COALESCE($7, stderr_tail),
                result = COALESCE($8::jsonb, result),
                message = COALESCE($9, message),
                progress = CASE WHEN $3 = 'done' THEN 100 ELSE COALESCE($10, progress) END,
                current_step = CASE WHEN $3 = 'done' THEN 'completed' ELSE COALESCE($11, current_step) END,
                finished_at = now(),
                updated_at = now()
            WHERE id = $1 AND worker_id = $2 AND status = 'running'
            RETURNING id
        )
        SELECT pg_notify($12, id::text) IS NOT NULL FROM updated
        """,
        command_id,
        worker_id,
        status,
        exit_code,
        error_code,
        stdout_tail,
        stderr_tail,
        json.dumps(result) if result is not None else None,
        message,
        progress,
        current_step,
        COMMAND_EVENTS_CHANNEL,
    )
    return notified is not None


async def reject_command(
    pool: asyncpg.Pool,
    command_id: uuid.UUID,
    worker_id: str,
    error_code: str,
    message: str,
) -> None:
    await pool.fetchval(
        """
        WITH updated AS (
            UPDATE host_agent_commands
            SET status = 'failed',
                error_code = $3,
                message = $4,
                finished_at = now(),
                updated_at = now()
            WHERE id = $1 AND worker_id = $2 AND status = 'running'
            RETURNING id
        )
        SELECT pg_notify($5, id::text) FROM updated
        """,
        command_id,
        worker_id,
        error_code,
        message,
        COMMAND_EVENTS_CHANNEL,
    )


async def requeue_command(
    pool: asyncpg.Pool,
    command_id: uuid.UUID,
    worker_id: str,
    *,
    message: str,
) -> bool:
    """Devolve o comando a fila para nova tentativa apos falha transitoria."""
    updated = await pool.fetchval(
        """
        WITH updated AS (
            UPDATE host_agent_commands
            SET status = 'queued',
                worker_id = NULL,
                lease_expires_at = NULL,
                heartbeat_at = NULL,
                error_code = NULL,
                message = $3,
                updated_at = now()
            WHERE id = $1 AND worker_id = $2 AND status = 'running'
            RETURNING id
        )
        SELECT pg_notify($4, id::text) IS NOT NULL FROM updated
        """,
        command_id,
        worker_id,
        message,
        COMMAND_EVENTS_CHANNEL,
    )
    return updated is not None


async def load_authorization_context(
    pool: asyncpg.Pool,
    *,
    project: str,
    requested_by: uuid.UUID | None,
    canonical_user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Carrega do banco os fatos usados pela matriz de autorizacao."""
    context: dict[str, Any] = {
        "user_exists": False,
        "user_active": False,
        "is_global_admin": False,
        "is_owner": False,
        "member_role": None,
        "project_row_exists": False,
        "project_id": None,
        "tenant_uuid": None,
        "public_ref": None,
        "automatic_key_rotation_enabled": False,
    }
    async with pool.acquire() as conn:
        if requested_by is not None:
            user_row = await conn.fetchrow(
                """
                SELECT
                    u.is_active,
                    EXISTS (
                        SELECT 1 FROM user_groups g
                        WHERE g.user_id = u.id AND g.group_name = 'admin'
                    ) AS is_global_admin
                FROM users u
                WHERE u.id = $1
                """,
                requested_by,
            )
            if user_row and canonical_user and canonical_user.get("id") == str(requested_by):
                context["user_exists"] = True
                context["user_active"] = user_row["is_active"] and canonical_user.get("is_active") is True
                context["is_global_admin"] = "admin" in canonical_user.get("groups", [])

        project_row = await conn.fetchrow(
            """
            SELECT id, owner_id, tenant_uuid, public_ref,
                   automatic_key_rotation_enabled
            FROM projects WHERE name = $1
            """,
            project,
        )
        if project_row:
            context["project_row_exists"] = True
            context["project_id"] = project_row["id"]
            context["tenant_uuid"] = project_row["tenant_uuid"]
            context["public_ref"] = project_row["public_ref"]
            context["automatic_key_rotation_enabled"] = bool(
                project_row["automatic_key_rotation_enabled"]
            )
            if requested_by is not None:
                context["is_owner"] = project_row["owner_id"] == requested_by
                context["member_role"] = await conn.fetchval(
                    """
                    SELECT role FROM project_members
                    WHERE project_id = $1 AND user_id = $2
                    """,
                    project_row["id"],
                    requested_by,
                )
    return context


async def fetch_project_names(pool: asyncpg.Pool) -> list[str]:
    rows = await pool.fetch("SELECT name FROM projects")
    return [row["name"] for row in rows]


async def replace_container_state(
    pool: asyncpg.Pool,
    entries: list[dict[str, str]],
) -> None:
    """Atualiza somente as diferencas do snapshot de containers de forma atomica."""
    desired: dict[str, tuple[str, str | None, str | None, str | None, str | None, str | None]] = {
        entry["container_name"]: (
            entry["project"],
            entry.get("state"),
            entry.get("status"),
            entry.get("image"),
            entry.get("ports"),
            entry.get("created_at_text"),
        )
        for entry in entries
    }
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(7243118905412667003)")
            rows = await conn.fetch(
                """
                SELECT container_name, project, state, status, image, ports, created_at_text
                FROM project_container_state
                """
            )
            existing = {
                row["container_name"]: (
                    row["project"],
                    row["state"],
                    row["status"],
                    row["image"],
                    row["ports"],
                    row["created_at_text"],
                )
                for row in rows
            }
            to_delete = [name for name in existing if name not in desired]
            to_upsert = [
                (name, *values)
                for name, values in desired.items()
                if existing.get(name) != values
            ]
            if not to_delete and not to_upsert:
                return
            if to_delete:
                await conn.execute(
                    "DELETE FROM project_container_state WHERE container_name = ANY($1::text[])",
                    to_delete,
                )
            if to_upsert:
                await conn.executemany(
                    """
                    INSERT INTO project_container_state(
                        container_name, project, state, status, image,
                        ports, created_at_text, refreshed_at
                    )
                    VALUES($1, $2, $3, $4, $5, $6, $7, now())
                    ON CONFLICT (container_name) DO UPDATE SET
                        project = EXCLUDED.project,
                        state = EXCLUDED.state,
                        status = EXCLUDED.status,
                        image = EXCLUDED.image,
                        ports = EXCLUDED.ports,
                        created_at_text = EXCLUDED.created_at_text,
                        refreshed_at = now()
                    """,
                    to_upsert,
                )
