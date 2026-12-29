from __future__ import annotations

import asyncio
import json
import secrets
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import asyncpg

from app.database import get_pool
from app.host_agent import (
    fetch_projects_containers,
    worker_alive as host_agent_alive,
)
from app.mailer_templates import copy_project as copy_mailer_templates
from app.access_policy import copy_project_access_policy
from app.identity_schemas import ProjectIdentity, JobIdentity
from app.dependencies import (
    ensure_project_member_access,
    get_public_project_row,
    resolve_authenticated_user,
)
from app.jobs import (
    create_project_job as _create_project_job,
    enqueue_project_action as _enqueue_project_action,
    set_job_status as _set_job_status,
)
from app.key_rotation import project_key_schedule
from app.project_backgrounds import (
    _delete_project_background,
    _duplicate_and_store_keys,
    _fail_job_from_command,
    _get_job_project_uuid,
    _get_project_file_size_limit,
    _get_project_storage_limit_token,
    _job_progress_mirror,
    _provision_and_store_keys,
    _serialize_queued_job,
    rollback_project_from_db,
)
from app.opaque_key_service import bootstrap_project_opaque_keys
from app.project_deletion import (
    ProjectDeletionError,
    build_global_delete_token,
    build_realtime_delete_token,
    delete_realtime_tenant,
    delete_supavisor_tenant,
    drain_database_connections,
    drop_database_force,
    drop_supabase_replication_slots,
    global_admin_connection,
    load_project_environment,
    terminate_supavisor_pools,
)
from app.project_env_secrets import (
    PROJECTS_ROOT,
    read_project_secret_keys as _read_project_secret_keys,
)
from app.project_identity import (
    ProjectIdentityError,
    get_job_project_identity as _get_job_project_identity,
    parse_tenant_uuid,
)
from app.project_secret_service import store_project_secrets
from app.project_public_ref import generate_public_ref
from app.runtime_config import (
    AUTOMATIC_KEY_ROTATION_LEAD_DAYS,
    KEY_EXPIRY_WARNING_DAYS,
    NGINX_HMAC_SECRET,
    NGINX_HMAC_SECRET_PREVIOUS,
    USER_TOKEN_MAX_CLOCK_SKEW_SECONDS,
)
from app.schemas import DuplicateProject, NewProject
from app.step_up_auth import consume_step_up_grant
from app.validation import validate_new_project_name, validate_project_ref

router = APIRouter(tags=["projects"])


class ProjectListItem(ProjectIdentity):
    model_config = ConfigDict(extra="allow")

    file_size_limit: str
    storage_limit_token: str
    internal_token_expires_at: int | None
    internal_token_expired: bool
    internal_token_expiring_soon: bool
    internal_token_expiry_warning_days: int
    automatic_key_rotation_enabled: bool
    automatic_key_rotation_lead_days: int
    automatic_key_rotation_due_at: int | None
    automatic_key_rotation_blocked: bool
    automatic_key_rotation_last_error: str | None
    last_key_rotation_at: str | None
    opaque_api_keys_status: str
    opaque_api_key_slot_count: int
    status: str | None = None


class QueuedJobResponse(JobIdentity):
    model_config = ConfigDict(extra="allow")

    action: str
    status: str
    message: str | None
    progress: int | None
    current_step: str | None
    total_steps: int | None
    started_at: str | None
    finished_at: str | None
    error_code: str | None
    is_idempotent: bool
    retryable: bool
    retry_of: str | None
    attempt: int
    created_at: str | None
    updated_at: str | None
    queue_position: int


def _summarize_container_status(
    containers: list[dict[str, Any]],
    *,
    agent_online: bool,
) -> str:
    if not containers:
        return "not_found" if agent_online else "unknown"
    running_count = sum(1 for c in containers if c.get("State") == "running")
    if running_count == 0:
        return "stopped"
    if running_count == len(containers):
        return "running"
    return "partial"


@router.get("/api/projects", response_model=list[ProjectListItem])
async def list_projects(
    request: Request,
    include_status: bool = False,
    pool=Depends(get_pool)
):
    auth_user = await resolve_authenticated_user(request, pool)

    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch("""
                SELECT p.id, p.tenant_uuid, p.name, p.public_ref, p.display_name,
                       p.automatic_key_rotation_enabled,
                       p.automatic_key_rotation_blocked_at,
                       p.automatic_key_rotation_last_error,
                       p.last_key_rotation_at, p.key_expires_at,
                       p.opaque_keys_prepared_at,
                       p.opaque_keys_activated_at,
                       p.opaque_gateway_cutover_started_at,
                       p.opaque_gateway_ready_at,
                       (
                           SELECT count(*)
                           FROM project_api_key_slots s
                           WHERE s.project_id = p.id AND s.status = 'active'
                       ) AS opaque_key_slot_count
                FROM projects p
                WHERE p.anon_key IS NOT NULL
                  AND EXISTS (
                      SELECT 1
                      FROM project_members m
                      WHERE m.project_id = p.id
                        AND m.user_id = $1
                  )
                ORDER BY p.name
            """, auth_user["db_user_id"])
            grouped_containers: dict[str, list[dict[str, Any]]] = {}
            agent_online = True
            if include_status and rows:
                project_names = [r["name"] for r in rows]
                grouped_containers = await fetch_projects_containers(conn, project_names)
                if any(not grouped_containers.get(name) for name in project_names):
                    agent_online = await host_agent_alive(pool)
            result = []
            for r in rows:
                key_expires_at = (
                    int(r["key_expires_at"].timestamp())
                    if r["key_expires_at"] is not None
                    else None
                )
                seconds_remaining = (
                    key_expires_at - int(time.time())
                    if key_expires_at is not None
                    else None
                )
                item = {
                    "project_uuid": str(r["id"]),
                    "tenant_uuid": (
                        str(r["tenant_uuid"]) if r["tenant_uuid"] else None
                    ),
                    "name": r["name"],
                    "public_ref": r["public_ref"],
                    "display_name": r["display_name"],
                    "file_size_limit": _get_project_file_size_limit(r["name"]),
                    "storage_limit_token": _get_project_storage_limit_token(r["name"]),
                    "internal_token_expires_at": key_expires_at,
                    "internal_token_expired": (
                        seconds_remaining is not None and seconds_remaining <= 0
                    ),
                    "internal_token_expiring_soon": (
                        seconds_remaining is not None
                        and seconds_remaining <= KEY_EXPIRY_WARNING_DAYS * 86400
                    ),
                    "internal_token_expiry_warning_days": KEY_EXPIRY_WARNING_DAYS,
                    "automatic_key_rotation_enabled": r[
                        "automatic_key_rotation_enabled"
                    ],
                    "automatic_key_rotation_lead_days": (
                        AUTOMATIC_KEY_ROTATION_LEAD_DAYS
                    ),
                    "automatic_key_rotation_due_at": (
                        key_expires_at - AUTOMATIC_KEY_ROTATION_LEAD_DAYS * 86400
                        if key_expires_at is not None
                        else None
                    ),
                    "automatic_key_rotation_blocked": (
                        r["automatic_key_rotation_blocked_at"] is not None
                    ),
                    "automatic_key_rotation_last_error": r[
                        "automatic_key_rotation_last_error"
                    ],
                    "last_key_rotation_at": (
                        r["last_key_rotation_at"].isoformat()
                        if r["last_key_rotation_at"]
                        else None
                    ),
                    "opaque_api_keys_status": (
                        "active"
                        if r["opaque_gateway_ready_at"] is not None
                        else "gateway_recovery_required"
                        if (
                            r["opaque_gateway_cutover_started_at"] is not None
                            or r["opaque_keys_activated_at"] is not None
                        )
                        else "prepared"
                        if r["opaque_keys_prepared_at"] is not None
                        else "legacy"
                    ),
                    "opaque_api_key_slot_count": int(
                        r["opaque_key_slot_count"]
                    ),
                }
                if include_status:
                    item["status"] = _summarize_container_status(
                        grouped_containers.get(r["name"], []),
                        agent_online=agent_online,
                    )
                result.append(item)
    return result


@router.post("/api/projects", status_code=202, response_model=QueuedJobResponse)
async def create_project(
    body: NewProject,
    request: Request,
    pool=Depends(get_pool),
):
    name = validate_new_project_name(body.name)

    if not name:
        raise HTTPException(400, "name required")

    auth_user = await resolve_authenticated_user(request, pool)
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"project-name:{name}",
            )
            existing = await conn.fetchval(
                "SELECT id FROM projects WHERE name = $1",
                name
            )
            if existing:
                raise HTTPException(status_code=409, detail="Project already exists")
            project_id = uuid.uuid4()
            public_ref = generate_public_ref()
            try:
                await conn.execute(
                    """
                    INSERT INTO projects(id, tenant_uuid, name, display_name, owner_id, public_ref)
                    VALUES($1, $1, $2, $2, $3, $4)
                    """,
                    project_id,
                    name,
                    auth_user["db_user_id"],
                    public_ref,
                )
                await conn.execute(
                        """
                        INSERT INTO project_members(project_id, user_id, role)
                        VALUES($1, $2, 'admin')
                        """,
                        project_id, auth_user["db_user_id"]
                    )
            except asyncpg.UniqueViolationError as exc:
                detail = (
                    "Public project reference already allocated"
                    if exc.constraint_name == "projects_public_ref_key"
                    else "Project already exists"
                )
                raise HTTPException(status_code=409, detail=detail) from exc
            job_id = await _create_project_job(
                pool,
                name,
                auth_user["db_user_id"],
                action="create",
                payload={
                    "project_name": name,
                    "public_ref": public_ref,
                    "actor_user_id": str(auth_user["db_user_id"]),
                    "tenant_uuid": str(project_id),
                },
                total_steps=3,
                project_uuid=project_id,
                connection=conn,
            )

    try:
        position = await _enqueue_project_action(
            name,
            job_id,
            lambda: _provision_and_store_keys(
                job_id, name, auth_user["db_user_id"]
            ),
        )
    except Exception as exc:
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'failed',
                        error_code = 'queue_submit_failed',
                        message = $2,
                        finished_at = now(),
                        updated_at = now()
                    WHERE job_id = $1 AND status = 'queued'
                    """,
                    uuid.UUID(str(job_id)),
                    "Nao foi possivel enfileirar a criacao do projeto.",
                )
        finally:
            await rollback_project_from_db(pool, name, project_id)
        raise HTTPException(
            503, "Nao foi possivel enfileirar a criacao do projeto"
        ) from exc
    message = (
        "Criação enfileirada."
        if position == 0
        else f"Criação enfileirada. Existem {position} ações antes desta na fila para {name}."
    )
    return await _serialize_queued_job(
        pool, job_id, position, message, extra={"public_ref": public_ref}
    )


@router.post("/api/projects/duplicate", status_code=202, response_model=QueuedJobResponse)
async def duplicate_project(
    body: DuplicateProject,
    request: Request,
    pool=Depends(get_pool),
):
    """
    Duplica um projeto existente.
    - Valida acesso do usuário ao projeto original
    - Cria registro no banco
    - Dispara job em background para executar script de duplicação
    """
    original_ref = validate_project_ref(body.original_public_ref)
    new_name = validate_new_project_name(body.new_name)
    auth_user = await resolve_authenticated_user(request, pool)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"project-name:{new_name}",
            )
            project_row = await get_public_project_row(conn, original_ref)
            await ensure_project_member_access(
                conn,
                project_id=project_row["id"],
                auth_user=auth_user,
            )
            original = project_row["name"]

            exists = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM projects WHERE name = $1)",
                new_name
            )
            if exists:
                raise HTTPException(409, "Nome de projeto já existe")

            project_id = uuid.uuid4()
            public_ref = generate_public_ref()
            try:
                await conn.execute(
                    """
                    INSERT INTO projects(id, tenant_uuid, name, display_name, owner_id, public_ref)
                    SELECT $1, $1, $2, $2, $3, $4
                    FROM projects WHERE id = $5
                    """,
                    project_id,
                    new_name,
                    auth_user["db_user_id"],
                    public_ref,
                    project_row["id"],
                )

                await copy_project_access_policy(conn, project_row["id"], project_id, auth_user["db_user_id"])
                await copy_mailer_templates(conn, project_row["id"], project_id, auth_user["db_user_id"])

                await conn.execute("""
                    INSERT INTO project_members(project_id, user_id, role)
                    VALUES($1, $2, 'admin')
                """, project_id, auth_user["db_user_id"])
            except asyncpg.UniqueViolationError as exc:
                detail = (
                    "Public project reference already allocated"
                    if exc.constraint_name == "projects_public_ref_key"
                    else "Nome de projeto já existe"
                )
                raise HTTPException(409, detail) from exc

            job_id = await _create_project_job(
                pool,
                new_name,
                auth_user["db_user_id"],
                action="duplicate",
                payload={
                    "original_name": original,
                    "original_uuid": str(project_row["id"]),
                    "original_tenant_uuid": str(project_row["tenant_uuid"]),
                    "new_name": new_name,
                    "public_ref": public_ref,
                    "actor_user_id": str(auth_user["db_user_id"]),
                    "copy_data": body.copy_data,
                    "tenant_uuid": str(project_id),
                },
                total_steps=3,
                project_uuid=project_id,
                connection=conn,
            )

    try:
        position = await _enqueue_project_action(
            new_name,
            job_id,
            lambda: _duplicate_and_store_keys(
                job_id,
                original,
                new_name,
                auth_user["db_user_id"],
                body.copy_data,
            ),
        )
    except Exception as exc:
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'failed',
                        error_code = 'queue_submit_failed',
                        message = $2,
                        finished_at = now(),
                        updated_at = now()
                    WHERE job_id = $1 AND status = 'queued'
                    """,
                    uuid.UUID(str(job_id)),
                    "Nao foi possivel enfileirar a duplicacao do projeto.",
                )
        finally:
            await rollback_project_from_db(pool, new_name, project_id)
        raise HTTPException(
            503, "Nao foi possivel enfileirar a duplicacao do projeto"
        ) from exc

    message = (
        "Duplicação enfileirada."
        if position == 0
        else f"Duplicação enfileirada. Existem {position} ações antes desta na fila para {new_name}."
    )
    return await _serialize_queued_job(
        pool, job_id, position, message, extra={"public_ref": public_ref}
    )

@router.delete("/api/projects/{project_ref}", response_model=QueuedJobResponse)
async def delete_project(
    project_ref: str,
    request: Request,
    x_step_up_token: str | None = Header(None, alias="X-Step-Up-Token"),
    pool=Depends(get_pool)
):
    project_ref = validate_project_ref(project_ref)

    auth_user = await resolve_authenticated_user(request, pool)
    if not auth_user["is_global_admin"]:
        raise HTTPException(403, "Admin required")

    async with pool.acquire() as conn:
        async with conn.transaction():
            project_row = await get_public_project_row(conn, project_ref, for_update=True)
            project_name = project_row["name"]
            tenant_uuid = parse_tenant_uuid(project_row["tenant_uuid"])
            if tenant_uuid is None:
                raise HTTPException(
                    409,
                    "Project tenant UUID is missing; run the canonical migration first",
                )
            await consume_step_up_grant(
                conn,
                token=x_step_up_token,
                secret=NGINX_HMAC_SECRET,
                previous_secrets=NGINX_HMAC_SECRET_PREVIOUS,
                max_clock_skew_seconds=USER_TOKEN_MAX_CLOCK_SKEW_SECONDS,
                auth_user=auth_user,
                action="delete_project",
                project_id=project_row["id"],
                project_ref=project_ref,
                resource_id=project_ref,
            )
            project_id = project_row["id"]
            job_id = await _create_project_job(
                pool,
                project_name,
                auth_user["db_user_id"],
                message="Exclusão enfileirada.",
                action="delete",
                payload={
                    "project_name": project_name,
                    "tenant_uuid": str(tenant_uuid),
                },
                total_steps=8,
                project_uuid=project_id,
                connection=conn,
            )
    try:
        position = await _enqueue_project_action(
            project_name,
            job_id,
            lambda: _delete_project_background(job_id, project_name),
        )
    except Exception as exc:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE jobs
                SET status = 'failed',
                    error_code = 'queue_submit_failed',
                    message = $2,
                    finished_at = now(),
                    updated_at = now()
                WHERE job_id = $1 AND status = 'queued'
                """,
                uuid.UUID(str(job_id)),
                "Nao foi possivel enfileirar a exclusao do projeto.",
            )
        raise HTTPException(
            503, "Nao foi possivel enfileirar a exclusao do projeto"
        ) from exc
    message = (
        "Exclusão enfileirada. Será executada quando não houver outras ações "
        "em andamento para este projeto."
        if position == 0
        else f"Exclusão enfileirada. Existem {position} ações antes desta na "
        f"fila para {project_name}."
    )
    return JSONResponse(
        status_code=202,
        content=await _serialize_queued_job(pool, job_id, position, message, extra={"public_ref": project_ref}),
    )
