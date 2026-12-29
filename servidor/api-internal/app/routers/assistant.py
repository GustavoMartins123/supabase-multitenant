from __future__ import annotations

import hashlib
import hmac
import re
import time
import asyncpg

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app import internal_service_auth, runtime_config
from app.control_plane_service import audit_studio_action
from app.assistant_sql_execution import ExecuteSqlBody, execute_assistant_sql
from app.assistant_sql_errors import assistant_sql_failure
from app.assistant_privileges import PrivilegeChangeBody, execute_privilege_change
from app.assistant_security import SecurityBody, inspect_table_security
from app.database import get_pool
from app.dependencies import (
    ensure_project_member_access,
    get_project_role, get_public_project_row, resolve_authenticated_user,
)
from app.tenant_pools import tenant_connection
from app.routers.project_insights import execute_project_function, get_project_ai_functions
from app.validation import validate_project_ref

router = APIRouter(tags=["assistant"])


class ReadRowsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$", max_length=63)
    limit: int = Field(ge=1, le=50, strict=True)


async def _context(ref: str, request: Request, pool, *, database: bool = False):
    ref = validate_project_ref(ref)
    if getattr(request.state, "internal_service", None) != "studio-nginx":
        raise HTTPException(403, "Assistant tools require the Studio gateway")
    user = await resolve_authenticated_user(request, pool)
    async with pool.acquire() as conn:
        project = await get_public_project_row(conn, ref)
        await ensure_project_member_access(conn, project_id=project["id"], auth_user=user)
        role = await get_project_role(conn, project_id=project["id"], auth_user=user)
    if user["is_global_admin"] or project.get("owner_id") == user["db_user_id"]:
        role = "admin"
    return project, user, role or "member"


def _connect(project):
    return tenant_connection(project, "reader")


async def _audit(pool, project, user, action, target, count):
    async with pool.acquire() as conn:
        await audit_studio_action(
            conn, project_id=project["id"], actor_user_id=user["db_user_id"], action=action,
            target_type="database_table", target_id=target,
            new_value={"returned_rows": count},
        )


@router.get("/api/projects/{ref}/assistant/context")
async def assistant_context(ref: str, request: Request, pool=Depends(get_pool)):
    project, user, role = await _context(ref, request, pool)
    return {"project_id": str(project["id"]), "user_id": str(user["db_user_id"]), "role": role}


@router.get("/api/projects/{ref}/assistant/schema")
async def assistant_schema(ref: str, request: Request, pool=Depends(get_pool)):
    project, user, _ = await _context(ref, request, pool, database=True)
    try:
        async with _connect(project) as connection:
            async with connection.transaction(readonly=True):
                await connection.execute("SET LOCAL statement_timeout = '10s'")
                rows = await connection.fetch("""
                    SELECT c.relname AS table_name, a.attname AS column_name,
                           format_type(a.atttypid, a.atttypmod) AS data_type
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
                    WHERE n.nspname='public' AND c.relkind='r'
                      AND a.attnum > 0 AND NOT a.attisdropped
                    ORDER BY c.relname, a.attnum LIMIT 1000
                """)
        await _audit(pool, project, user, "assistant_schema_read", "public", len(rows))
        return [dict(row) for row in rows]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "Assistant schema query failed") from exc


@router.post("/api/projects/{ref}/assistant/rows")
async def assistant_rows(ref: str, body: ReadRowsBody, request: Request, pool=Depends(get_pool)):
    project, user, _ = await _context(ref, request, pool, database=True)
    try:
        async with _connect(project) as connection:
            async with connection.transaction(readonly=True):
                await connection.execute("SET LOCAL statement_timeout = '10s'")
                ordinary = await connection.fetchval("""
                    SELECT c.oid FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='public' AND c.relname=$1 AND c.relkind='r'
                """, body.table)
                if not ordinary:
                    raise HTTPException(404, "Assistant reads only ordinary public tables")
                rows = await connection.fetch(f'SELECT * FROM public."{body.table}" LIMIT $1', body.limit)
        await _audit(pool, project, user, "assistant_rows_read", f"public.{body.table}", len(rows))
        return [dict(row) for row in rows]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "Assistant row query failed") from exc


@router.post("/api/projects/{ref}/assistant/security")
async def assistant_security(ref: str, body: SecurityBody, request: Request, pool=Depends(get_pool)):
    project, user, _ = await _context(ref, request, pool, database=True)
    try:
        async with _connect(project) as connection:
            result = await inspect_table_security(connection, list(dict.fromkeys(body.tables)))
        await _audit(pool, project, user, "assistant_security_read", "public", len(result))
        return result
    except HTTPException:
        raise
    except TimeoutError as exc:
        raise HTTPException(504, "Assistant security inspection timed out") from exc
    except Exception as exc:
        raise HTTPException(502, "Assistant security inspection failed") from exc


@router.get("/api/projects/{ref}/assistant/functions")
async def assistant_functions(ref: str, request: Request, pool=Depends(get_pool)):
    await _context(ref, request, pool, database=True)
    return await get_project_ai_functions(ref, request, pool)


@router.post("/api/projects/{ref}/assistant/execute")
async def assistant_execute(ref: str, body: dict, request: Request, pool=Depends(get_pool)):
    await _context(ref, request, pool, database=True)
    return await execute_project_function(ref, body, request, pool)


_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_EXECUTION_TIMESTAMP_RE = re.compile(r"^[1-9][0-9]*$")
_EXECUTION_NONCE_RE = re.compile(r"^[0-9a-f]{32,128}$")


def _single_header(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


async def _require_execution_proof(request: Request, action: str, ref: str) -> None:
    if getattr(request.state, "internal_service", None) != "studio-nginx":
        raise HTTPException(403, "Assistant tools require the Studio gateway")
    if action not in {"sql", "privileges"}:
        raise HTTPException(403, "Operation requires a verified assistant execution gateway")
    secret = runtime_config.ASSISTANT_EXECUTION_HMAC_SECRET or ""
    gateway_secret = runtime_config.STUDIO_GATEWAY_HMAC_SECRET or ""
    if not _HEX_64_RE.fullmatch(secret) or (
        gateway_secret and hmac.compare_digest(secret, gateway_secret)
    ):
        raise HTTPException(503, "Assistant execution proof secret is unavailable")
    candidate_secrets: list[str] = [secret]
    for previous_secret in getattr(runtime_config, "ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS", ()):
        if (
            previous_secret
            and previous_secret not in candidate_secrets
            and _HEX_64_RE.fullmatch(previous_secret)
            and not (gateway_secret and hmac.compare_digest(previous_secret, gateway_secret))
        ):
            candidate_secrets.append(previous_secret)

    user_token = _single_header(request, "X-User-Token")
    raw_timestamp = _single_header(request, "X-Assistant-Execution-Timestamp")
    nonce = _single_header(request, "X-Assistant-Execution-Nonce")
    proof = _single_header(request, "X-Assistant-Execution-Proof")
    if (
        not user_token
        or not _EXECUTION_TIMESTAMP_RE.fullmatch(raw_timestamp)
        or not _EXECUTION_NONCE_RE.fullmatch(nonce)
        or not _HEX_64_RE.fullmatch(proof)
    ):
        raise HTTPException(403, "Operation requires a verified assistant execution gateway")

    timestamp = int(raw_timestamp)
    now = int(time.time())
    if abs(now - timestamp) > runtime_config.INTERNAL_HMAC_MAX_SKEW_SECONDS:
        raise HTTPException(401, "Expired assistant execution proof")

    body = await request.body()
    body_sha256 = hashlib.sha256(body).hexdigest()
    canonical = (
        f"assistant-{action}-execution-v1\n"
        f"{ref}\n"
        f"{user_token}\n"
        f"{timestamp}\n"
        f"{nonce}\n"
        f"{body_sha256}"
    )
    canonical_bytes = canonical.encode()
    proof_valid = False
    for candidate_secret in candidate_secrets:
        expected = hmac.new(candidate_secret.encode(), canonical_bytes, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, proof):
            proof_valid = True
    if not proof_valid:
        raise HTTPException(403, "Operation requires a verified assistant execution gateway")

    try:
        claimed = await internal_service_auth._claim_nonce(
            "assistant-execution",
            nonce,
            now=float(now),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, "Assistant execution replay protection is unavailable") from exc
    if not claimed:
        raise HTTPException(401, "Replayed assistant execution proof")


@router.post("/api/projects/{ref}/assistant/privileges")
async def assistant_privileges(ref: str, body: PrivilegeChangeBody, request: Request, pool=Depends(get_pool)):
    await _require_execution_proof(request, "privileges", ref)
    project, user, _ = await _context(ref, request, pool, database=True)
    try:
        async with pool.acquire() as audit_connection:
            await audit_studio_action(
                audit_connection, project_id=project["id"], actor_user_id=user["db_user_id"],
                action="assistant_privileges_authorized", target_type="database_privileges", target_id=body.execution.sql_hash,
                new_value={"operation": body.operation, "tables": body.tables, "role": body.role, "privileges": body.privileges,
                           "chat_id": str(body.execution.chat_id), "call_id": body.execution.call_id, "approval_id": body.execution.approval_id},
            )
        async with tenant_connection(project, "admin") as connection:
            return await execute_privilege_change(connection, body)
    except HTTPException:
        raise
    except TimeoutError as exc:
        raise HTTPException(504, "Privilege change timed out; the transaction was rolled back. No retry was attempted.") from exc
    except asyncpg.PostgresError as exc:
        raise assistant_sql_failure(exc) from exc
    except Exception as exc:
        raise HTTPException(502, "Privilege-change outcome could not be confirmed. Inspect security before continuing. No retry was attempted.") from exc


@router.post("/api/projects/{ref}/assistant/sql")
async def assistant_sql(ref: str, body: ExecuteSqlBody, request: Request, pool=Depends(get_pool)):
    await _require_execution_proof(request, "sql", ref)
    project, user, _ = await _context(ref, request, pool, database=True)
    try:
        async with pool.acquire() as audit_connection:
            await audit_studio_action(
                audit_connection, project_id=project["id"], actor_user_id=user["db_user_id"],
                action="assistant_sql_authorized", target_type="database_query", target_id=body.execution.sql_hash,
                new_value={"tool": body.execution.tool, "chat_id": str(body.execution.chat_id),
                           "call_id": body.execution.call_id, "approval_id": body.execution.approval_id},
            )
        async with tenant_connection(project, "admin") as connection:
            _, result = await execute_assistant_sql(connection, body)
        return result
    except HTTPException:
        raise
    except asyncpg.PostgresError as exc:
        raise assistant_sql_failure(exc) from exc
    except Exception as exc:
        raise HTTPException(502, "Assistant SQL outcome could not be confirmed. Inspect database state before continuing. No retry was attempted.") from exc
