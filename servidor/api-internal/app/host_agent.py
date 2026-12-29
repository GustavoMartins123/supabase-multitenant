"""Cliente da Projects API para o host-agent.

A API nao executa mais Docker nem shell: ela grava a intencao assinada em
``host_agent_commands`` e aguarda o agent
executar. Este modulo tambem expoe o snapshot de containers mantido por ele.

As tabelas ``host_agent_workers``, ``host_agent_commands`` e
``project_container_state`` sao criadas pelas migrations do control plane
(``app/migrations``).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Awaitable, Callable

import asyncpg

from app.host_agent_protocol import (
    COMMAND_TIMEOUTS,
    NOTIFY_CHANNEL,
    command_signature,
    validate_command_args,
)

WORKER_ALIVE_WINDOW_SECONDS = 45
OFFLINE_QUEUE_GRACE_SECONDS = 60
WAIT_EXTRA_MARGIN_SECONDS = 120
LEASE_EXPIRED_GRACE_SECONDS = 60
STATE_FRESHNESS_LIMIT_SECONDS = 60
COMMAND_EVENTS_CHANNEL = "host_agent_command_events"

ProgressCallback = Callable[[asyncpg.Record], Awaitable[None]]


class _CommandWaitHub:
    """Single dedicated LISTEN connection waking pending wait_command callers."""

    def __init__(self) -> None:
        self._connection: asyncpg.Connection | None = None
        self._waiters: dict[str, set[asyncio.Event]] = {}
        self._ready = False
        self._closed = False
        self._dsn: str | None = None
        self._reconnect_task: asyncio.Task[None] | None = None

    async def _connect(self, dsn: str) -> None:
        conn = await asyncpg.connect(dsn, timeout=5.0)
        try:
            conn.add_termination_listener(self._terminated)
            await conn.add_listener(COMMAND_EVENTS_CHANNEL, self._notification)
        except BaseException:
            await conn.close()
            raise
        if self._closed:
            await conn.close()
            return
        self._connection = conn
        self._ready = True
        self._wake_all()

    async def start(self, dsn: str) -> None:
        self._dsn = dsn
        self._closed = False
        if self._connection is not None and not self._connection.is_closed():
            return
        await self._connect(dsn)

    def is_ready(self) -> bool:
        return self._ready and self._connection is not None and not self._connection.is_closed()

    def register(self, command_id: uuid.UUID) -> asyncio.Event:
        event = asyncio.Event()
        self._waiters.setdefault(str(command_id), set()).add(event)
        return event

    def unregister(self, command_id: uuid.UUID, event: asyncio.Event) -> None:
        key = str(command_id)
        events = self._waiters.get(key)
        if not events:
            return
        events.discard(event)
        if not events:
            self._waiters.pop(key, None)

    def _wake_all(self) -> None:
        for group in tuple(self._waiters.values()):
            for event in tuple(group):
                event.set()

    def _notification(self, _connection, _pid, _channel, payload: str) -> None:
        if not payload:
            self._wake_all()
            return
        events = self._waiters.get(payload)
        if events:
            for event in tuple(events):
                event.set()

    async def _reconnect_loop(self) -> None:
        max_delay = max(0.5, min(OFFLINE_QUEUE_GRACE_SECONDS, LEASE_EXPIRED_GRACE_SECONDS) / 6)
        delay = 0.5
        while not self._closed and self._dsn is not None:
            try:
                await asyncio.sleep(delay)
                if self._closed or self._dsn is None or self.is_ready():
                    return
                await self._connect(self._dsn)
                return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                delay = min(delay * 2, max_delay)

    def _terminated(self, connection) -> None:
        if connection is not None and self._connection is not None and connection is not self._connection:
            return
        self._ready = False
        if connection is not None:
            self._connection = None
        self._wake_all()
        if not self._closed and self._dsn is not None:
            if self._reconnect_task is None or self._reconnect_task.done():
                try:
                    self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_loop())
                except RuntimeError:
                    pass

    async def close(self) -> None:
        self._closed = True
        self._ready = False
        reconnect_task = self._reconnect_task
        self._reconnect_task = None
        if reconnect_task is not None and not reconnect_task.done():
            reconnect_task.cancel()
            try:
                await reconnect_task
            except asyncio.CancelledError:
                pass
        self._wake_all()
        conn = self._connection
        self._connection = None
        if conn is not None and not conn.is_closed():
            await conn.close()


command_wait_hub = _CommandWaitHub()


class HostAgentError(RuntimeError):
    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class HostAgentOffline(HostAgentError):
    def __init__(self) -> None:
        super().__init__(
            "host_agent_offline",
            "O host-agent esta offline. Instale/inicie o servico "
            "supabase-host-agent no servidor principal.",
        )


async def worker_alive(pool: asyncpg.Pool) -> bool:
    return bool(
        await pool.fetchval(
            """
            SELECT 1 FROM host_agent_workers
            WHERE stopped_at IS NULL
              AND last_heartbeat_at > now() - make_interval(secs => $1)
            LIMIT 1
            """,
            WORKER_ALIVE_WINDOW_SECONDS,
        )
    )


def _hmac_secret() -> str:
    from app.runtime_config import HOST_AGENT_HMAC_SECRET

    return HOST_AGENT_HMAC_SECRET


async def submit_command(
    pool: asyncpg.Pool,
    *,
    command: str,
    project: str,
    project_uuid: uuid.UUID | None,
    requested_by: uuid.UUID | None,
    args: dict[str, Any] | None = None,
    job_id: uuid.UUID | str | None = None,
    timeout_seconds: int | None = None,
) -> uuid.UUID:
    """Grava a intencao assinada e acorda o agent via NOTIFY."""
    if requested_by is not None:
        from app.directory_service import confirm_directory
        snapshot = await confirm_directory(pool)
        actor = next((u for u in snapshot.users if u.id == requested_by), None)
        if actor is None or not actor.is_active:
            raise HostAgentError("authorization_denied", "Actor revoked in canonical directory")
    args = args or {}
    errors = validate_command_args(command, project, args)
    if errors:
        raise HostAgentError("invalid_args", "; ".join(errors))

    command_id = uuid.uuid4()
    issued_at = int(time.time())
    timeout = timeout_seconds or COMMAND_TIMEOUTS[command]
    signature = command_signature(
        _hmac_secret(),
        command_id=str(command_id),
        command=command,
        project=project,
        project_uuid=str(project_uuid) if project_uuid else None,
        requested_by=str(requested_by) if requested_by else None,
        args=args,
        issued_at=issued_at,
        timeout_seconds=timeout,
    )
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO host_agent_commands(
                id, job_id, project, project_uuid, command, args,
                requested_by, issued_at, signature, timeout_seconds
            )
            VALUES($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10)
            """,
            command_id,
            uuid.UUID(str(job_id)) if job_id else None,
            project,
            project_uuid,
            command,
            json.dumps(args),
            requested_by,
            issued_at,
            signature,
            timeout,
        )
        await conn.execute("SELECT pg_notify($1, $2)", NOTIFY_CHANNEL, str(command_id))
    return command_id


async def find_command_for_job(
    pool: asyncpg.Pool,
    job_id: uuid.UUID | str,
    command: str,
) -> asyncpg.Record | None:
    """Localiza a intencao mais recente de um job para religar apos restart."""
    return await pool.fetchrow(
        """
        SELECT * FROM host_agent_commands
        WHERE job_id = $1 AND command = $2
        ORDER BY created_at DESC
        LIMIT 1
        """,
        uuid.UUID(str(job_id)),
        command,
    )


async def wait_command(
    pool: asyncpg.Pool,
    command_id: uuid.UUID,
    *,
    on_progress: ProgressCallback | None = None,
    poll_interval: float = 1.0,
) -> asyncpg.Record:
    """Espera o comando terminar, espelhando progresso e vigiando o lease.

    Falha fail-closed quando o agent fica offline com o comando ainda na
    fila ou quando o lease expira sem heartbeat (agent morto no meio da
    execucao).
    """
    queued_offline_since: float | None = None
    deadline: float | None = None
    last_status: str | None = None
    last_progress_key: tuple[Any, ...] | None = None

    while True:
        wait_hub = globals().get("command_wait_hub")
        event: asyncio.Event | None = None
        if wait_hub is not None and poll_interval > 0 and wait_hub.is_ready():
            event = wait_hub.register(command_id)
        try:
            row = await pool.fetchrow(
                "SELECT * FROM host_agent_commands WHERE id = $1", command_id
            )
            if row is None:
                raise HostAgentError("command_missing", "Intencao sumiu do banco.")

            if row["status"] in {"done", "failed", "cancelled"}:
                if row["status"] != "done" and on_progress is not None:
                    await on_progress(row)
                return row

            if on_progress is not None:
                progress_key = (row["status"], row["progress"], row["current_step"], row["message"])
                if progress_key != last_progress_key:
                    last_progress_key = progress_key
                    await on_progress(row)

            now = time.monotonic()
            if deadline is None or row["status"] != last_status:
                # Cobre tambem o tempo em fila (ex.: outro comando do mesmo
                # projeto em execucao) para a espera nunca ficar sem teto. O
                # deadline reinicia na transicao queued -> running porque o
                # timeout real e contado pelo agent a partir do inicio.
                deadline = now + row["timeout_seconds"] + WAIT_EXTRA_MARGIN_SECONDS
            last_status = row["status"]
            if row["status"] == "queued":
                if deadline is not None and now > deadline:
                    await pool.execute(
                        """
                        UPDATE host_agent_commands
                        SET status = 'cancelled',
                            error_code = 'queue_wait_timeout',
                            message = 'Comando expirou aguardando o host-agent.',
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = $1 AND status = 'queued'
                        """,
                        command_id,
                    )
                    continue
                if await worker_alive(pool):
                    queued_offline_since = None
                elif queued_offline_since is None:
                    queued_offline_since = now
                elif now - queued_offline_since > OFFLINE_QUEUE_GRACE_SECONDS:
                    cancelled = await pool.execute(
                        """
                        UPDATE host_agent_commands
                        SET status = 'cancelled',
                            error_code = 'host_agent_offline',
                            message = 'Nenhum host-agent ativo para executar o comando.',
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = $1 AND status = 'queued'
                        """,
                        command_id,
                    )
                    if cancelled.endswith("1"):
                        raise HostAgentOffline()
            elif row["status"] == "running":
                expired = await pool.fetchval(
                    """
                    SELECT 1 FROM host_agent_commands
                    WHERE id = $1
                      AND status = 'running'
                      AND lease_expires_at < now() - make_interval(secs => $2)
                    """,
                    command_id,
                    LEASE_EXPIRED_GRACE_SECONDS,
                )
                if expired:
                    await pool.execute(
                        """
                        UPDATE host_agent_commands
                        SET status = 'failed',
                            error_code = 'lease_expired',
                            message = 'Lease expirado sem heartbeat do worker.',
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = $1 AND status = 'running'
                        """,
                        command_id,
                    )
                    continue
                if deadline is not None and now > deadline:
                    await pool.execute(
                        """
                        UPDATE host_agent_commands
                        SET status = 'failed',
                            error_code = 'api_wait_timeout',
                            message = 'Comando ultrapassou o timeout e a margem de espera.',
                            finished_at = now(),
                            updated_at = now()
                        WHERE id = $1 AND status = 'running'
                        """,
                        command_id,
                    )
                    continue

            if event is not None and wait_hub is not None and wait_hub.is_ready():
                try:
                    fallback = min(OFFLINE_QUEUE_GRACE_SECONDS, LEASE_EXPIRED_GRACE_SECONDS) / 6
                    await asyncio.wait_for(event.wait(), timeout=max(poll_interval, fallback))
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(poll_interval)
        finally:
            if event is not None and wait_hub is not None:
                wait_hub.unregister(command_id, event)


async def run_command(
    pool: asyncpg.Pool,
    *,
    command: str,
    project: str,
    project_uuid: uuid.UUID | None,
    requested_by: uuid.UUID | None,
    args: dict[str, Any] | None = None,
    job_id: uuid.UUID | str | None = None,
    timeout_seconds: int | None = None,
    on_progress: ProgressCallback | None = None,
    poll_interval: float = 1.0,
) -> asyncpg.Record:
    """Atalho sincrono: grava a intencao e espera o resultado."""
    command_id = await submit_command(
        pool,
        command=command,
        project=project,
        project_uuid=project_uuid,
        requested_by=requested_by,
        args=args,
        job_id=job_id,
        timeout_seconds=timeout_seconds,
    )
    return await wait_command(
        pool, command_id, on_progress=on_progress, poll_interval=poll_interval
    )


async def run_command_for_job(
    pool: asyncpg.Pool,
    *,
    job_id: uuid.UUID | str,
    command: str,
    project: str,
    project_uuid: uuid.UUID | None,
    requested_by: uuid.UUID | None,
    args: dict[str, Any] | None = None,
    reuse_terminal: bool = False,
    on_progress: ProgressCallback | None = None,
) -> asyncpg.Record:
    """Como ``run_command``, mas religavel apos restart da API.

    Se ja existir uma intencao para (job, comando): em andamento -> apenas
    espera; terminal -> reusa o resultado quando ``reuse_terminal`` (acoes
    nao idempotentes) ou reexecuta (acoes idempotentes).
    """
    existing = await find_command_for_job(pool, job_id, command)
    if existing is not None:
        if existing["status"] in {"queued", "running"}:
            return await wait_command(pool, existing["id"], on_progress=on_progress)
        if reuse_terminal:
            return await wait_command(pool, existing["id"], on_progress=on_progress)
    return await run_command(
        pool,
        command=command,
        project=project,
        project_uuid=project_uuid,
        requested_by=requested_by,
        args=args,
        job_id=job_id,
        on_progress=on_progress,
    )


def command_result(row: asyncpg.Record) -> dict[str, Any]:
    raw = row["result"]
    if raw is None:
        return {}
    if isinstance(raw, str):
        return json.loads(raw)
    return dict(raw)


async def fetch_project_containers(
    pool: asyncpg.Pool,
    project: str,
) -> list[dict[str, Any]]:
    """Snapshot dos containers do projeto no formato legado do docker ps."""
    rows = await pool.fetch(
        """
        SELECT container_name, state, status, image, ports, created_at_text
        FROM project_container_state
        WHERE project = $1
        ORDER BY container_name
        """,
        project,
    )
    return [
        {
            "Names": row["container_name"],
            "State": row["state"] or "",
            "Status": row["status"] or "",
            "Image": row["image"] or "",
            "Ports": row["ports"] or "",
            "CreatedAt": row["created_at_text"] or "",
        }
        for row in rows
    ]


async def fetch_projects_containers(
    conn_or_pool: Any,
    projects: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Snapshot em lote dos containers de multiplos projetos em uma unica consulta."""
    if not projects:
        return {}
    rows = await conn_or_pool.fetch(
        """
        SELECT project, container_name, state, status, image, ports, created_at_text
        FROM project_container_state
        WHERE project = ANY($1::text[])
        ORDER BY project, container_name
        """,
        projects,
    )
    grouped: dict[str, list[dict[str, Any]]] = {project: [] for project in projects}
    for row in rows:
        grouped.setdefault(row["project"], []).append(
            {
                "Names": row["container_name"],
                "State": row["state"] or "",
                "Status": row["status"] or "",
                "Image": row["image"] or "",
                "Ports": row["ports"] or "",
                "CreatedAt": row["created_at_text"] or "",
            }
        )
    return grouped


async def container_state_is_fresh(pool: asyncpg.Pool) -> bool:
    """Estado utilizavel: worker vivo (o snapshot pode estar vazio)."""
    return await worker_alive(pool)
