from __future__ import annotations

import asyncio
import json
import os
import urllib.parse
import weakref

import asyncpg
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from typing import Any
from pydantic import BaseModel, ConfigDict

from app.database import get_pool
from app.dependencies import (
    ensure_project_member_access,
    get_public_project_row,
    resolve_authenticated_user,
)
from app.project_deletion import load_project_environment
from app.project_env_secrets import PROJECTS_ROOT
from app.validation import validate_project_ref

router = APIRouter(tags=["platform-auth"])
_DEFAULT_ASYNC_CLIENT = httpx.AsyncClient
_gotrue_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()
_HOP_BY_HOP_RESPONSE_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)


def _get_gotrue_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _gotrue_clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
        )
        _gotrue_clients[loop] = client
    return client


async def close_platform_auth_http_clients() -> None:
    loop = asyncio.get_running_loop()
    client = _gotrue_clients.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


async def _stream_upstream_body(upstream: httpx.Response):
    try:
        async for chunk in upstream.aiter_raw():
            if chunk:
                yield chunk
    finally:
        await upstream.aclose()


class AuthUserItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    email: str | None = None
    phone: str | None = None
    email_confirmed_at: str | None = None
    created_at: str | None = None
    last_sign_in_at: str | None = None
    raw_user_meta_data: dict[str, Any] | None = None
    is_sso_user: bool | None = None


class AuthUsersResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    users: list[AuthUserItem] = []
    total: int = 0


GOTRUE_INTERNAL_PORT = 9999
# O Nginx do projeto remove este prefixo antes do GoTrue; aqui a chamada e direta.
GOTRUE_PUBLIC_PREFIX = "auth/v1/"
ALLOWED_GOTRUE_ROOTS = (
    "auth/v1/admin/",
    "auth/v1/invite",
    "auth/v1/recover",
    "auth/v1/magiclink",
    "auth/v1/otp",
)
STRIPPED_REQUEST_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "connection",
        "cookie",
        "proxy-authorization",
        "x-internal-version",
        "x-internal-service",
        "x-internal-timestamp",
        "x-internal-nonce",
        "x-internal-signature",
        "x-user-token",
        "x-user-id",
        "x-user-groups",
        "x-user-username",
        "x-user-display-name",
        "x-step-up-token",
        "x-project-ref",
        "remote-groups",
        "remote-email",
        "remote-user",
        "remote-name",
    }
)
STRIPPED_REQUEST_HEADER_PREFIXES = (
    "x-internal-",
    "x-user-",
    "x-studio-",
    "x-assistant-",
    "x-identity-",
    "remote-",
)


def _is_stripped_request_header(name: str) -> bool:
    lowered = name.lower()
    return lowered in STRIPPED_REQUEST_HEADERS or lowered.startswith(
        STRIPPED_REQUEST_HEADER_PREFIXES
    )


def _reader_connection_params(
    project_ref: str,
) -> tuple[str, int, str, str, str]:
    meta_dsn = (os.getenv("META_ADMIN_DSN") or "").strip()
    reader_password = (os.getenv("PLATFORM_READER_DB_PASSWORD") or "").strip()
    if not meta_dsn or not reader_password or reader_password == "pass":
        raise HTTPException(
            503, "platform_reader indisponivel para leitura de usuarios"
        )
    parsed = urllib.parse.urlparse(meta_dsn)
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname:
        raise HTTPException(503, "META_ADMIN_DSN invalido")
    return (
        parsed.hostname,
        parsed.port or 5432,
        f"_supabase_{project_ref}",
        "platform_reader",
        reader_password,
    )


def _require_studio_nginx(request: Request) -> None:
    """Exige a identidade verificada pelo middleware HMAC, nunca o header cru."""
    if getattr(request.state, "internal_service", None) != "studio-nginx":
        raise HTTPException(403, "Internal service access required")


@router.get(
    "/api/projects/internal/auth-users/{project_ref}",
    response_model=AuthUsersResponse,
)
async def list_project_auth_users(
    project_ref: str,
    request: Request,
    page: int = 1,
    per_page: int = 50,
    pool=Depends(get_pool),
) -> Response:
    project_ref = validate_project_ref(project_ref)
    _require_studio_nginx(request)
    auth_user = await resolve_authenticated_user(request, pool)
    async with pool.acquire() as conn:
        project_row = await get_public_project_row(conn, project_ref)
        project_name = project_row["name"]
        await ensure_project_member_access(
            conn,
            project_id=project_row["id"],
            auth_user=auth_user,
        )

    page = max(1, page)
    per_page = min(max(1, per_page), 200)
    host, port, database, user, password = _reader_connection_params(project_name)
    from app.main import _reader_pools

    try:
        async with _reader_pools.connection_for_params(
            database=database,
            host=host,
            port=port,
            user=user,
            password=password,
            timeout=10,
        ) as reader_conn:
            total = await reader_conn.fetchval("SELECT count(*) FROM auth.users")
            rows = await reader_conn.fetch(
                """
                SELECT id, email, phone, email_confirmed_at, created_at,
                       last_sign_in_at, raw_user_meta_data, is_sso_user
                FROM auth.users
                ORDER BY created_at DESC
                LIMIT $1 OFFSET $2
                """,
                per_page,
                (page - 1) * per_page,
            )
    except (OSError, asyncpg.PostgresError) as exc:
        print(f"[auth_users_list] {project_ref}: {exc}")
        raise HTTPException(502, "Falha ao ler usuarios do projeto.") from exc

    users = [
        {
            "id": str(row["id"]),
            "email": row["email"],
            "phone": row["phone"],
            "email_confirmed_at": row["email_confirmed_at"].isoformat()
            if row["email_confirmed_at"]
            else None,
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "last_sign_in_at": row["last_sign_in_at"].isoformat()
            if row["last_sign_in_at"]
            else None,
            "raw_user_meta_data": row["raw_user_meta_data"],
            "is_sso_user": row["is_sso_user"],
        }
        for row in rows
    ]
    return Response(
        content=json.dumps({"users": users, "total": total or 0}),
        media_type="application/json",
    )


def _normalized_gotrue_path(gotrue_path: str) -> str:
    """Rejeita travessia antes da whitelist; httpx resolve ../ e sairia dela."""
    candidate = gotrue_path.lstrip("/")
    if "\\" in candidate:
        raise HTTPException(400, "operacao auth-admin nao suportada")
    for segment in candidate.split("/"):
        if segment in {".", ".."}:
            raise HTTPException(400, "operacao auth-admin nao suportada")
    if not candidate.startswith(ALLOWED_GOTRUE_ROOTS):
        raise HTTPException(400, "operacao auth-admin nao suportada")
    return candidate


def _gotrue_internal_url(project_name: str, gotrue_path: str) -> str:
    internal_path = gotrue_path.lstrip("/")
    if internal_path.startswith(GOTRUE_PUBLIC_PREFIX):
        internal_path = internal_path[len(GOTRUE_PUBLIC_PREFIX):]
    # quote() impede que "?" ou "#" vindos de %3F/%23 no path virem query/fragment.
    return (
        f"http://supabase-auth-{project_name}:"
        f"{GOTRUE_INTERNAL_PORT}/{urllib.parse.quote(internal_path, safe='/')}"
    )


def _project_service_key(project_name: str) -> str:
    project_env = load_project_environment(PROJECTS_ROOT, project_name)
    return (project_env.get("SERVICE_ROLE_KEY_PROJETO") or "").strip()


@router.api_route(
    "/api/projects/internal/auth-admin/{project_ref}/{gotrue_path:path}",
    methods=["GET"],
    operation_id="proxy_project_auth_admin_get",
)
@router.api_route(
    "/api/projects/internal/auth-admin/{project_ref}/{gotrue_path:path}",
    methods=["POST"],
    operation_id="proxy_project_auth_admin_post",
)
@router.api_route(
    "/api/projects/internal/auth-admin/{project_ref}/{gotrue_path:path}",
    methods=["PUT"],
    operation_id="proxy_project_auth_admin_put",
)
@router.api_route(
    "/api/projects/internal/auth-admin/{project_ref}/{gotrue_path:path}",
    methods=["PATCH"],
    operation_id="proxy_project_auth_admin_patch",
)
@router.api_route(
    "/api/projects/internal/auth-admin/{project_ref}/{gotrue_path:path}",
    methods=["DELETE"],
    operation_id="proxy_project_auth_admin_delete",
)
async def proxy_project_auth_admin(
    project_ref: str,
    gotrue_path: str,
    request: Request,
    pool=Depends(get_pool),
) -> Response:
    project_ref = validate_project_ref(project_ref)
    _require_studio_nginx(request)
    gotrue_path = _normalized_gotrue_path(gotrue_path)

    auth_user = await resolve_authenticated_user(request, pool)
    async with pool.acquire() as conn:
        project_row = await get_public_project_row(conn, project_ref)
        project_name = project_row["name"]
        await ensure_project_member_access(
            conn,
            project_id=project_row["id"],
            auth_user=auth_user,
        )

    service_key = _project_service_key(project_name)
    if not service_key:
        raise HTTPException(409, "service key do projeto indisponivel")

    headers = {
        name: value
        for name, value in request.headers.items()
        if not _is_stripped_request_header(name)
    }
    headers["Authorization"] = f"Bearer {service_key}"
    headers["apikey"] = service_key

    target_url = _gotrue_internal_url(project_name, gotrue_path)
    query_items: list[tuple[str, str | int | float | bool | None]] = [
        (key, value) for key, value in request.query_params.multi_items()
    ]
    if httpx.AsyncClient is not _DEFAULT_ASYNC_CLIENT:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=5.0)
            ) as client:
                upstream = await client.request(
                    request.method,
                    target_url,
                    params=query_items,
                    headers=headers,
                    content=await request.body(),
                )
        except httpx.HTTPError as exc:
            print(f"[auth_admin_proxy] {project_ref}: {exc}")
            raise HTTPException(
                502, "Falha ao acessar o GoTrue do projeto."
            ) from exc
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type"),
        )

    client = _get_gotrue_client()
    has_body = request.method not in {"GET", "HEAD"} and request.headers.get("content-length") != "0"
    upstream_req = client.build_request(
        request.method,
        target_url,
        params=query_items,
        headers=headers,
        content=request.stream() if has_body else None,
    )
    try:
        upstream = await client.send(upstream_req, stream=True)
    except httpx.HTTPError as exc:
        print(f"[auth_admin_proxy] {project_ref}: {exc}")
        raise HTTPException(
            502, "Falha ao acessar o GoTrue do projeto."
        ) from exc

    try:
        response_headers = {
            name: value
            for name, value in upstream.headers.items()
            if name.lower() not in _HOP_BY_HOP_RESPONSE_HEADERS
        }
        return StreamingResponse(
            _stream_upstream_body(upstream),
            status_code=upstream.status_code,
            headers=response_headers,
            media_type=upstream.headers.get("content-type"),
            background=BackgroundTask(upstream.aclose),
        )
    except BaseException:
        await upstream.aclose()
        raise
