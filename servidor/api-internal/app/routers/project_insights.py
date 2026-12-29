import asyncio
import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import time
import weakref
import asyncpg
import httpx
from app import storage_policies
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from app.control_plane_service import audit_studio_action
from app.tenant_pools import tenant_connection
from app.database import get_pool
from app.host_agent import fetch_projects_containers, worker_alive as host_agent_alive
from app.identity_schemas import ProjectIdentity, JobIdentity
from app.dependencies import audit_project_member_change, ensure_project_admin_access, ensure_project_member_access, get_project_role, get_public_project_row, require_synced_user_record, resolve_authenticated_user, upsert_project_member
from app.main import AI_TOOL_MAX_ROWS, AI_TOOL_TIMEOUT_MS, _extract_project_admin_apikey, project_telemetry_connection
from app.project_backgrounds import _get_project_file_size_limit, _get_project_storage_limit_token
from app.meta_connections import get_project_meta_connection_string, get_project_reader_connection_string
from app.pg_meta_crypto import encrypt_postgres_meta_uri, postgres_meta_authorization
from app.project_secret_service import decrypt_project_secret
from app.project_telemetry import TelemetryValidationError, fetch_project_user_telemetry, resolve_telemetry_period
from app.routers.internal import get_cached_project_file_size_limit
from app.routers.lifecycle import get_project_status
from app.runtime_config import NGINX_HMAC_SECRET, PG_META_CRYPTO_KEY, PG_META_INTERNAL_URL
from app.schemas import TransferBody
from app.service_key_cache import invalidate_studio_context_cache
from app.validation import parse_uuid_value, validate_project_ref

router = APIRouter(tags=["project-insights"])
logger = logging.getLogger(__name__)
_DEFAULT_ASYNC_CLIENT = httpx.AsyncClient
_DEFAULT_GET_FILE_SIZE_LIMIT = _get_project_file_size_limit
_DEFAULT_GET_STORAGE_LIMIT_TOKEN = _get_project_storage_limit_token
_meta_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def _get_meta_http_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _meta_clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0))
        _meta_clients[loop] = client
    return client


async def close_project_insights_http_clients() -> None:
    loop = asyncio.get_running_loop()
    client = _meta_clients.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


def _sign_storage_limit_token(project_name: str, limit: str) -> str:
    ts = str(int(time.time()))
    payload = f"{project_name}.{limit}.{ts}"
    sig = hmac.new(
        NGINX_HMAC_SECRET.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{sig}"


def _summarize_project_containers(containers: list[dict[str, Any]], *, agent_online: bool) -> dict[str, Any]:
    if not containers:
        if not agent_online:
            return {"status": "unknown", "running": 0, "total": 0}
        return {"status": "not_found", "running": 0, "total": 0}
    running_count = sum(1 for container in containers if container.get("State", "unknown") == "running")
    total_containers = len(containers)
    if running_count == 0:
        overall_status = "stopped"
    elif running_count == total_containers:
        overall_status = "running"
    else:
        overall_status = "partial"
    return {"status": overall_status, "running": running_count, "total": total_containers}


class ProjectInfoItem(ProjectIdentity):
    model_config = ConfigDict(extra="allow")
    is_caller_project_admin: bool
    status: str
    running_containers: int
    total_containers: int
    file_size_limit: str
    storage_limit_token: str


class ProjectsInfoResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    projects: list[ProjectInfoItem]


class AllUsersMemberItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    role: str
    status: str


class AllUsersResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    project_name: str
    project_id: str
    current_members: list[AllUsersMemberItem]
    cache_users_needed: bool
    nginx_route: str


class TransferResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: str
    detail: str | None = None
    project: str | None = None
    new_owner_id: str | None = None


class TelemetryUserItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    user_id: str
    email: str | None
    phone: str | None
    last_login_at: dt.datetime | None
    session_count: int


class ProjectUserTelemetryResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    project: str
    period: str
    start: dt.datetime
    end: dt.datetime
    active_users: int
    total_sessions: int
    users: list[TelemetryUserItem]
    source: str
    sessions_are_current_records: bool


class ProjectAIFunctionItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    argument_types: str
    return_type: str
    comment: str
    schema_: str = Field(alias="schema")


@router.post("/api/admin/projects-info", response_model=ProjectsInfoResponse)
async def get_projects_for_user(
    body: Dict[str, str],
    request: Request,
    pool=Depends(get_pool)
):
    auth_user = await resolve_authenticated_user(request, pool)
    if not auth_user["is_global_admin"]:
        raise HTTPException(403, "Acesso negado – apenas administradores do sistema")

    uid = body.get("user_id")
    if not uid:
        raise HTTPException(400, "user_id é obrigatório")
    target_uuid = parse_uuid_value(uid)
    if target_uuid is None:
        raise HTTPException(400, "user_id inválido")

    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT DISTINCT p.id, p.tenant_uuid, p.name, p.display_name, p.public_ref
            FROM projects p
            JOIN project_members m ON p.id = m.project_id
            WHERE m.user_id = $1
              AND m.role = 'admin'
        """, target_uuid)

        project_names = [r["name"] for r in rows]
        grouped_containers = await fetch_projects_containers(conn, project_names) if project_names else {}
        agent_online = True
        if project_names and any(not grouped_containers.get(name) for name in project_names):
            agent_online = await host_agent_alive(pool)

        projects = []
        for r in rows:
            name = r["name"]
            project_status = _summarize_project_containers(
                grouped_containers.get(name, []),
                agent_online=agent_online,
            )
            if _get_project_file_size_limit is _DEFAULT_GET_FILE_SIZE_LIMIT:
                file_size_limit = get_cached_project_file_size_limit(name)
            else:
                file_size_limit = _get_project_file_size_limit(name)
            if _get_project_storage_limit_token is _DEFAULT_GET_STORAGE_LIMIT_TOKEN:
                storage_limit_token = _sign_storage_limit_token(name, file_size_limit)
            else:
                storage_limit_token = _get_project_storage_limit_token(name)
            projects.append({
                "project_uuid": str(r["id"]),
                "tenant_uuid": str(r["tenant_uuid"]) if r["tenant_uuid"] else None,
                "is_caller_project_admin": True,
                "name": name,
                "public_ref": r["public_ref"],
                "display_name": r["display_name"],
                "status": project_status["status"],
                "running_containers": project_status["running"],
                "total_containers": project_status["total"],
                "file_size_limit": file_size_limit,
                "storage_limit_token": storage_limit_token,
            })

    return {"projects": projects}


@router.get("/api/admin/projects/{project_ref}/all-users", response_model=AllUsersResponse)
async def list_all_users_for_admin(
    project_ref: str,
    request: Request,
    pool=Depends(get_pool),
):
    """
    Lista todos os usuários disponíveis para admins.
    Como a API não tem acesso ao cache, retorna uma estrutura
    que o Nginx pode completar ou usa proxy para Nginx.
    """
    project_ref = validate_project_ref(project_ref)
    auth_user = await resolve_authenticated_user(request, pool)
    if not auth_user["is_global_admin"]:
        raise HTTPException(403, "admin access required")

    async with pool.acquire() as conn:
        project = await get_public_project_row(conn, project_ref)

        current_members = await conn.fetch(
            "SELECT user_id, role FROM project_members WHERE project_id=$1",
            project["id"],
        )

    return {
        "project_name": project["name"],
        "public_ref": project_ref,
        "project_id": project["id"],
        "current_members": [
            {
                "user_id": str(m["user_id"]),
                "role": m["role"],
                "status": "member"
            } for m in current_members
        ],
        "cache_users_needed": True,
        "nginx_route": f"/api/projects/{project_ref}/all-users"
    }


@router.post("/api/projects/{project_ref}/transfer", status_code=200, response_model=TransferResponse)
async def transfer_project(
    project_ref: str,
    body: TransferBody,
    request: Request,
    pool                   = Depends(get_pool),
):
    project_ref = validate_project_ref(project_ref)

    new_owner = body.new_owner_id.strip()
    if not new_owner:
        raise HTTPException(400, "new_owner_id é obrigatório")

    async with pool.acquire() as conn:
        auth_user = await resolve_authenticated_user(request, pool)
        if not auth_user["is_global_admin"]:
            raise HTTPException(403, "Acesso negado – apenas administradores do sistema")

        async with conn.transaction():
            proj_row = await get_public_project_row(conn, project_ref, for_update=True)
            new_owner_user = await require_synced_user_record(
                conn,
                identifier=new_owner,
                field_name="new_owner_id",
                missing_message="Novo proprietário ainda não foi sincronizado com o banco",
            )

            project_id = proj_row["id"]
            current_owner = proj_row["owner_id"]

            if current_owner == new_owner_user["id"]:
                return {"status": "noop", "detail": "Já é o proprietário"}

            await conn.execute(
                "UPDATE projects SET owner_id = $1 WHERE id = $2",
                new_owner_user["id"], project_id,
            )

            previous_target_role = await upsert_project_member(
                conn,
                project_id=project_id,
                user_id=new_owner_user["id"],
                role="admin",
            )
            await audit_project_member_change(
                conn,
                project_id=project_id,
                target_user_id=new_owner_user["id"],
                old_role=previous_target_role,
                new_role="admin",
                action="owner_transfer",
                actor_user_id=auth_user["db_user_id"],
            )

            await conn.execute(
                """
                UPDATE project_members
                SET role = 'member'
                WHERE project_id = $1
                  AND user_id = $2
                  AND role       = 'admin'
                """,
                project_id, current_owner,
            )
            if current_owner:
                await audit_project_member_change(
                    conn,
                    project_id=project_id,
                    target_user_id=current_owner,
                    old_role="admin",
                    new_role="member",
                    action="owner_transfer",
                    actor_user_id=auth_user["db_user_id"],
                )

    try:
        await invalidate_studio_context_cache(project_ref)
    except Exception as exc:
        logger.warning(
            "Failed to invalidate Studio context cache for %s: %s",
            project_ref,
            exc,
        )

    return {
        "project": project_ref,
        "new_owner_id": str(new_owner_user["id"]),
        "status": "transferred"
    }


@router.get("/api/projects/{project_ref}/telemetry/users", response_model=ProjectUserTelemetryResponse)
async def get_project_user_telemetry(
    project_ref: str,
    request: Request,
    response: Response,
    period: str = Query("24h"),
    start: dt.datetime | None = Query(None),
    end: dt.datetime | None = Query(None),
    pool=Depends(get_pool),
):
    project_ref = validate_project_ref(project_ref)
    auth_user = await resolve_authenticated_user(request, pool)

    try:
        telemetry_period = resolve_telemetry_period(
            period,
            start=start,
            end=end,
        )
    except TelemetryValidationError as exc:
        raise HTTPException(422, str(exc)) from exc

    async with pool.acquire() as conn:
        project_row = await get_public_project_row(conn, project_ref)
        project_role = await get_project_role(
            conn,
            project_id=project_row["id"],
            auth_user=auth_user,
        )
        is_owner = project_row["owner_id"] == auth_user["db_user_id"]
        if (
            project_role != "admin"
            and not is_owner
            and not auth_user["is_global_admin"]
        ):
            raise HTTPException(
                403,
                "Acesso negado: telemetria exige owner ou admin do projeto",
            )
        await audit_studio_action(
            conn,
            project_id=project_row["id"],
            actor_user_id=auth_user["db_user_id"],
            action="project_auth_telemetry_read",
            target_type="project_auth_telemetry",
            target_id=project_ref,
            new_value={
                "period": telemetry_period.key,
                "start": telemetry_period.start.isoformat(),
                "end": telemetry_period.end.isoformat(),
            },
        )

    try:
        async with project_telemetry_connection(project_row["name"]) as project_conn:
            result = await fetch_project_user_telemetry(
                project_conn,
                telemetry_period,
            )
    except asyncpg.InvalidCatalogNameError as exc:
        raise HTTPException(409, "Database do projeto nao esta disponivel") from exc
    except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError) as exc:
        raise HTTPException(
            409,
            "Schema Auth/GoTrue do projeto nao suporta esta telemetria",
        ) from exc
    except asyncpg.PostgresError as exc:
        raise HTTPException(
            502,
            "Falha ao consultar a telemetria Auth/GoTrue do projeto",
        ) from exc

    response.headers["Cache-Control"] = "no-store"
    return {"project": project_ref, **result}


@router.api_route(
    "/api/projects/{ref}/meta",
    methods=["GET"],
    operation_id="proxy_project_meta_get",
)
@router.api_route(
    "/api/projects/{ref}/meta",
    methods=["POST"],
    operation_id="proxy_project_meta_post",
)
@router.api_route(
    "/api/projects/{ref}/meta",
    methods=["PATCH"],
    operation_id="proxy_project_meta_patch",
)
@router.api_route(
    "/api/projects/{ref}/meta",
    methods=["DELETE"],
    operation_id="proxy_project_meta_delete",
)
@router.api_route(
    "/api/projects/{ref}/meta/{meta_path:path}",
    methods=["GET"],
    operation_id="proxy_project_meta_path_get",
)
@router.api_route(
    "/api/projects/{ref}/meta/{meta_path:path}",
    methods=["POST"],
    operation_id="proxy_project_meta_path_post",
)
@router.api_route(
    "/api/projects/{ref}/meta/{meta_path:path}",
    methods=["PATCH"],
    operation_id="proxy_project_meta_path_patch",
)
@router.api_route(
    "/api/projects/{ref}/meta/{meta_path:path}",
    methods=["DELETE"],
    operation_id="proxy_project_meta_path_delete",
)
async def proxy_project_meta(
    ref: str,
    request: Request,
    meta_path: str = "",
    pool=Depends(get_pool)
):
    ref = validate_project_ref(ref)
    auth_user = await resolve_authenticated_user(request, pool)

    async with pool.acquire() as conn:
        async with conn.transaction():
            project_row = await get_public_project_row(conn, ref)
            await ensure_project_member_access(
                conn,
                project_id=project_row["id"],
                auth_user=auth_user,
                message="Acesso negado: você não é membro deste projeto",
            )
            encrypted_service_role = await conn.fetchval(
                "SELECT service_role FROM projects WHERE id = $1",
                project_row["id"],
            )
            if not encrypted_service_role:
                raise HTTPException(409, "service_role administrativa não disponível")
            expected_apikey = await decrypt_project_secret(
                conn,
                project_id=project_row["id"],
                column="service_role",
                ciphertext=encrypted_service_role,
            )

    try:
        project_connection_string = get_project_meta_connection_string(project_row["name"], project_row["tenant_uuid"])
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    provided_apikey = _extract_project_admin_apikey(request)
    if not provided_apikey:
        raise HTTPException(status_code=401, detail="apikey administrativa ausente")
    if not hmac.compare_digest(provided_apikey, expected_apikey):
        raise HTTPException(status_code=403, detail="apikey administrativa inválida para o projeto")

    target_path = meta_path.lstrip("/")
    first_segment = target_path.split("/", 1)[0].lower() if target_path else ""
    if first_segment == "roles" and request.method.upper() != "GET":
        raise HTTPException(
            403,
            "Alteração de roles e senhas do PostgreSQL pela interface não é permitida",
        )
    target_url = f"{PG_META_INTERNAL_URL}/{target_path}" if target_path else PG_META_INTERNAL_URL
    upstream_headers = {
        "Authorization": postgres_meta_authorization(PG_META_CRYPTO_KEY),
        "x-connection-encrypted": encrypt_postgres_meta_uri(
            project_connection_string,
            PG_META_CRYPTO_KEY,
        )
    }

    content_type = request.headers.get("content-type")
    if content_type:
        upstream_headers["content-type"] = content_type

    x_pg_application_name = request.headers.get("x-pg-application-name")
    if x_pg_application_name:
        upstream_headers["x-pg-application-name"] = x_pg_application_name

    upstream_body = await request.body()
    if target_path == "query" and request.method == "POST":
        try:
            query_body = json.loads(upstream_body)
        except (ValueError, UnicodeError):
            query_body = None
        if isinstance(query_body, dict) and isinstance(query_body.get("query"), str):
            try:
                storage_s3_region = storage_policies.resolve_storage_s3_region()
                prepared = storage_policies.prepare_policy_statements(
                    query_body["query"],
                    tenant_uuid=project_row["tenant_uuid"],
                    storage_s3_region=storage_s3_region,
                )
                if prepared is not None:
                    query_body["query"] = storage_policies.rewrite_policy_statements(
                        prepared,
                        project_row["tenant_uuid"],
                        storage_s3_region=storage_s3_region,
                    )
                    upstream_body = json.dumps(query_body).encode()
            except storage_policies.StoragePolicyError as error:
                raise HTTPException(400, str(error)) from None
            except (RuntimeError, OSError):
                raise HTTPException(503, "Delegação de políticas do Storage indisponível") from None

    client_getter = globals().get("_get_meta_http_client")
    default_client_cls = globals().get("_DEFAULT_ASYNC_CLIENT")
    try:
        if client_getter is not None and httpx.AsyncClient is default_client_cls:
            client = client_getter()
            upstream_response = await client.request(
                request.method,
                target_url,
                params=list(request.query_params.multi_items()),
                headers=upstream_headers,
                content=upstream_body,
            )
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0)) as client:
                upstream_response = await client.request(
                    request.method,
                    target_url,
                    params=list(request.query_params.multi_items()),
                    headers=upstream_headers,
                    content=upstream_body,
                )
    except httpx.HTTPError as exc:
        print(f"[postgres_meta_proxy] {ref}: {exc}")
        raise HTTPException(
            status_code=502,
            detail="Falha ao acessar postgres-meta global.",
        ) from exc

    response_headers: dict[str, str] = {}
    response_content_type = upstream_response.headers.get("content-type")
    if response_content_type:
        response_headers["content-type"] = response_content_type

    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=response_headers,
    )


@router.get("/api/projects/{ref}/functions", response_model=list[ProjectAIFunctionItem])
async def get_project_ai_functions(
    ref: str,
    request: Request,
    pool=Depends(get_pool)
):
    ref = validate_project_ref(ref)
    async with pool.acquire() as conn:
        auth_user = await resolve_authenticated_user(request, pool)
        project_row = await get_public_project_row(conn, ref)
        await ensure_project_member_access(conn, project_id=project_row["id"], auth_user=auth_user)

    try:
        async with tenant_connection(project_row, "reader") as proj_conn:
            rows = await proj_conn.fetch("""
                SELECT
                    p.proname AS name,
                    pg_get_function_identity_arguments(p.oid) AS argument_types,
                    pg_get_function_result(p.oid) AS return_type,
                    obj_description(p.oid, 'pg_proc') AS comment
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND p.prokind = 'f'
                  AND p.proargmodes IS NULL
                  AND obj_description(p.oid, 'pg_proc') ILIKE '%[AI]%'
                ORDER BY p.proname, p.oid
            """)

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Cannot connect to project database") from exc

    functions = []
    for r in rows:
        comment = r["comment"] or ""
        clean_desc = re.sub(r"\[AI\]", "", comment, flags=re.IGNORECASE).strip()
        functions.append({
            "name": r["name"],
            "argument_types": r["argument_types"] or "",
            "return_type": r["return_type"] or "void",
            "comment": clean_desc,
            "schema": "public",
        })
    return functions


@router.post("/api/projects/{ref}/execute-function", response_model=list[dict[str, Any]])
async def execute_project_function(
    ref: str,
    body: Dict[str, Any],
    request: Request,
    pool=Depends(get_pool)
):
    ref = validate_project_ref(ref)
    
    function_name = body.get("function_name")
    arguments = body.get("arguments", {})
    
    if not function_name:
        raise HTTPException(400, "function_name is required")
    
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', function_name):
        raise HTTPException(400, "Invalid function name")
    
    if not isinstance(arguments, dict):
        raise HTTPException(400, "arguments must be an object with named parameters")

    async with pool.acquire() as conn:
        auth_user = await resolve_authenticated_user(request, pool)
        project_row = await get_public_project_row(conn, ref)
        await ensure_project_member_access(
            conn,
            project_id=project_row["id"],
            auth_user=auth_user,
            message="Acesso negado: você não é membro deste projeto",
        )
        project_id = project_row["id"]

    try:
        async with tenant_connection(project_row, "reader") as meta_conn:
            candidates = await meta_conn.fetch("""
                SELECT
                    p.oid,
                    p.proname AS name,
                    p.proargnames AS argument_names,
                    p.pronargs AS argument_count,
                    p.pronargdefaults AS default_count,
                    p.provolatile AS volatility
                FROM pg_proc p
                JOIN pg_namespace n ON p.pronamespace = n.oid
                WHERE n.nspname = 'public'
                  AND p.prokind = 'f'
                  AND p.proargmodes IS NULL
                  AND p.proname = $1
                  AND obj_description(p.oid, 'pg_proc') ILIKE '%[AI]%'
                ORDER BY p.oid
            """, function_name)

            if not candidates:
                raise HTTPException(404, f"Function '{function_name}' not found in public schema")
            if len(candidates) > 1:
                raise HTTPException(
                    409,
                    "AI tool com overload ambíguo; mantenha uma única assinatura por nome",
                )

            function = candidates[0]
            volatility = str(function["volatility"] or "v").lower()
            is_read_only = volatility in {"i", "s"}
            execution_role = "reader" if is_read_only else "admin"
            argument_count = int(function["argument_count"] or 0)
            default_count = int(function["default_count"] or 0)
            argument_names = list(function["argument_names"] or [])[:argument_count]
            if len(argument_names) != argument_count or any(
                not name or not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name)
                for name in argument_names
            ):
                raise HTTPException(409, "AI tools exigem nomes em todos os argumentos")

            unknown_arguments = set(arguments) - set(argument_names)
            if unknown_arguments:
                raise HTTPException(
                    400,
                    f"Unexpected parameters: {', '.join(sorted(unknown_arguments))}",
                )
            required_count = argument_count - default_count
            missing = [name for name in argument_names[:required_count] if name not in arguments]
            if missing:
                raise HTTPException(400, f"Missing required parameter: {missing[0]}")

            values: list[Any] = []
            named_placeholders: list[str] = []
            for name in argument_names:
                if name not in arguments:
                    continue
                values.append(arguments[name])
                named_placeholders.append(f'"{name}" => ${len(values)}')

            query = (
                f'SELECT public."{function_name}"('
                + ", ".join(named_placeholders)
                + f") AS result LIMIT {AI_TOOL_MAX_ROWS}"
            )
            rows: list[Any] | None = None
            if is_read_only:
                async with meta_conn.transaction(readonly=True):
                    await meta_conn.fetchval(
                        "SELECT set_config('statement_timeout', $1, true)",
                        str(AI_TOOL_TIMEOUT_MS),
                    )
                    rows = await meta_conn.fetch(query, *values)

        if rows is None:
            async with tenant_connection(project_row, execution_role) as proj_conn:
                async with proj_conn.transaction():
                    await proj_conn.fetchval(
                        "SELECT set_config('statement_timeout', $1, true)",
                        str(AI_TOOL_TIMEOUT_MS),
                    )
                    rows = await proj_conn.fetch(query, *values)

        async with pool.acquire() as conn:
            await audit_studio_action(
                conn,
                project_id=project_id,
                actor_user_id=auth_user["db_user_id"],
                action="project_ai_tool_executed",
                target_type="database_function",
                target_id=f"public.{function_name}",
                new_value={
                    "argument_names": sorted(arguments.keys()),
                    "returned_rows": len(rows),
                    "row_limit": AI_TOOL_MAX_ROWS,
                    "execution_role": execution_role,
                    "read_only": is_read_only,
                },
            )

        return [dict(row) for row in rows]

    except HTTPException:
        raise
    except asyncpg.QueryCanceledError as exc:
        raise HTTPException(504, "AI tool execution timed out") from exc
    except Exception as exc:
        raise HTTPException(400, "Function execution failed") from exc
