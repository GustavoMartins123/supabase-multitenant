"""Fail-closed data-plane opaque identity and project/slot admission."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import socket
import time
from typing import Any
import urllib.parse

import asyncpg
import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from opaque_keys import OpaqueKeyError, parse_opaque_key, should_preserve_authorization
from admission import AdmissionEngine, AdmissionRequest, query_key, route
from access_policy import AccessPolicy

PROJECT_RE = re.compile(r'^[a-z_][a-z0-9_]{2,39}$')
GATEWAY_TOKEN_RE = re.compile(r'^[a-f0-9]{64}$')
FUNCTION_SLUG_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
RESERVED_FUNCTION_SLUGS = frozenset({'main', 'secrets', 'logs', 'gc', 'config', 'health', 'versions'})
LAST_USED_REFRESH_SECONDS = 300.0
DB_DSN = os.environ['DB_DSN']
ADMISSION_SECRET = os.environ['ACCESS_ADMISSION_SECRET']
if not GATEWAY_TOKEN_RE.fullmatch(ADMISSION_SECRET):
    raise RuntimeError('Invalid ACCESS_ADMISSION_SECRET')


def _parse_previous_admission_secrets(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    seen: set[str] = set()
    values: list[str] = []
    for item in raw.split(','):
        candidate = item.strip()
        if not candidate:
            continue
        if not GATEWAY_TOKEN_RE.fullmatch(candidate):
            raise RuntimeError('Invalid ACCESS_ADMISSION_SECRET_PREVIOUS')
        if candidate not in seen:
            seen.add(candidate)
            values.append(candidate)
    return tuple(values)


ADMISSION_SECRET_PREVIOUS = _parse_previous_admission_secrets(
    os.environ.get('ACCESS_ADMISSION_SECRET_PREVIOUS')
)


def _verify_admission_secret(provided: str) -> bool:
    candidates: list[str] = [ADMISSION_SECRET]
    for candidate in ADMISSION_SECRET_PREVIOUS:
        if candidate not in candidates:
            candidates.append(candidate)
    matched = False
    for candidate in candidates:
        if hmac.compare_digest(provided, candidate):
            matched = True
    return matched
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_pool: Any = None
_engine: AdmissionEngine | None = None


def _require_runtime() -> tuple[Any, AdmissionEngine]:
    if _pool is None or _engine is None:
        raise HTTPException(503, 'Admission evaluator not ready')
    return _pool, _engine
_last_used_recorded: dict[object, float] = {}
_INTERNAL_FUNCTIONS_POLICY = AccessPolicy(
    geo_mode='unrestricted',
    allowed_countries=None,
    allowed_networks=[],
    rate_limit={'requests_per_second': 20, 'burst': 40},
    request_quota=None,
)

def _forbidden() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail="Invalid API key",
        headers={"Cache-Control": "no-store"},
    )


def _canonical_query_key(
    query_key: str | None, original_args: str | None
) -> str:
    forwarded = query_key or ""
    if forwarded != forwarded.strip():
        raise OpaqueKeyError("API key query value has non-canonical whitespace")
    raw_values: list[str] = []
    for part in (original_args or "").split("&"):
        if not part:
            continue
        raw_name, separator, raw_value = part.partition("=")
        name = urllib.parse.unquote_plus(raw_name)
        if name.lower() != "apikey":
            continue
        if raw_name != "apikey" or name != "apikey" or not separator:
            raise OpaqueKeyError("API key query parameter is not canonical")
        decoded_value = urllib.parse.unquote_plus(raw_value)
        if raw_value != decoded_value:
            raise OpaqueKeyError("API key query value is not canonical")
        raw_values.append(decoded_value)
    if len(raw_values) > 1:
        raise OpaqueKeyError("duplicate API key query parameters")
    raw_value = raw_values[0] if raw_values else ""
    if not hmac.compare_digest(forwarded, raw_value):
        raise OpaqueKeyError("API key query parsing mismatch")
    return forwarded


def _candidate_key(
    header_key: str | None,
    query_key: str | None,
    original_args: str | None,
    *,
    allow_missing: bool,
) -> str | None:
    header_value = header_key or ""
    if header_value != header_value.strip():
        raise OpaqueKeyError("API key header has non-canonical whitespace")
    query_value = _canonical_query_key(query_key, original_args)
    if header_value and query_value and not hmac.compare_digest(
        header_value, query_value
    ):
        raise OpaqueKeyError("ambiguous API key sources")
    candidate = header_value or query_value
    if not candidate:
        if allow_missing:
            return None
        raise HTTPException(
            status_code=401,
            detail="API key required",
            headers={
                "WWW-Authenticate": "ApiKey",
                "Cache-Control": "no-store",
            },
        )
    return candidate




def _create_redis_client(host: str, port: int, password: str, *, username: str = 'key_authorizer') -> Redis:
    from redis.asyncio import ConnectionPool
    from redis.asyncio.connection import Connection as RedisConnection

    class _PreResolvedRedisConnection(RedisConnection):
        """Resolve DNS via loop.getaddrinfo to prevent uvloop create_connection gaierror leaks on cancellation."""

        async def _connect(self):
            loop = asyncio.get_running_loop()
            async with asyncio.timeout(self.socket_connect_timeout):
                infos = await loop.getaddrinfo(
                    self.host,
                    self.port,
                    type=socket.SOCK_STREAM,
                    proto=socket.IPPROTO_TCP,
                )
                if not infos:
                    raise OSError(f'Unable to resolve {self.host}:{self.port}')
                last_error: OSError | None = None
                for family, socktype, proto, _, sockaddr in infos:
                    sock = None
                    try:
                        sock = socket.socket(family, socktype, proto)
                        sock.setblocking(False)
                        await loop.sock_connect(sock, sockaddr)
                    except OSError as exc:
                        if sock is not None:
                            sock.close()
                        last_error = exc
                        continue
                    except BaseException:
                        if sock is not None:
                            sock.close()
                        raise
                    try:
                        reader, writer = await asyncio.open_connection(sock=sock)
                    except BaseException:
                        sock.close()
                        raise
                    break
                else:
                    raise last_error or OSError(f'Unable to connect to {self.host}:{self.port}')
            self._reader = reader
            self._writer = writer
            sock = writer.transport.get_extra_info('socket')
            if sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                try:
                    if self.socket_keepalive:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                        for opt, val in self.socket_keepalive_options.items():
                            sock.setsockopt(socket.SOL_TCP, opt, val)
                except (OSError, TypeError):
                    writer.close()
                    raise

    pool = ConnectionPool(
        connection_class=_PreResolvedRedisConnection,
        host=host,
        port=port,
        username=username,
        password=password,
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
        retry_on_timeout=False,
        lib_name=None,
        lib_version=None,
    )
    return Redis.from_pool(pool)


@app.on_event('startup')
async def startup():
    global _pool, _engine
    total_pool_max = int(os.environ.get('DB_POOL_TOTAL_MAX', '32'))
    workers = int(os.environ.get('UVICORN_WORKERS', '1'))
    if total_pool_max < 1 or workers < 1:
        raise RuntimeError('Invalid pool or worker configuration')
    pool_max = max(1, total_pool_max // workers)
    pool_min = min(2, pool_max)
    _pool = await asyncpg.create_pool(DB_DSN, min_size=pool_min, max_size=pool_max, command_timeout=3)
    redis_username = os.environ.get('ACCESS_RATE_REDIS_USERNAME', 'key_authorizer').strip() or 'key_authorizer'
    redis = _create_redis_client('traffic-redis', 6379, os.environ['ACCESS_RATE_REDIS_PASSWORD'], username=redis_username)
    _engine = AdmissionEngine(_pool, redis, os.environ['ACCESS_ADMIN_CIDRS'])
    await _engine.startup()


@app.on_event('shutdown')
async def shutdown():
    if _engine:
        await _engine.redis.aclose()
        await _engine.http.aclose()
    if _pool:
        await _pool.close()


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    headers = dict(exc.headers or {})
    headers['Cache-Control'] = 'no-store'
    return JSONResponse({'error': 'admission_denied' if exc.status_code < 500 else 'admission_unavailable',
        'message': str(exc.detail)}, status_code=exc.status_code, headers=headers)


@app.middleware('http')
async def dependency_boundary(request, call_next):
    try:
        return await call_next(request)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError, RedisError,
        httpx.HTTPError, ValidationError, ValueError, KeyError, TypeError):
        return JSONResponse({'error':'admission_unavailable','message':'Admission could not be verified'},
            status_code=503, headers={'Cache-Control':'no-store'})


@app.get('/healthz')
async def healthz():
    if not _pool or not _engine:
        raise HTTPException(503, 'Admission evaluator not ready')
    await _pool.fetchval('SELECT 1')
    if await _engine.redis.get('access:epoch') != _engine.epoch:
        raise HTTPException(503, 'Traffic counter epoch unavailable')
    return {'status':'ok'}


async def project_identity(conn, name, token):
    if not PROJECT_RE.fullmatch(name) or not GATEWAY_TOKEN_RE.fullmatch(token):
        raise _forbidden()
    project = await conn.fetchrow('SELECT id,public_ref,api_gateway_token_hash,api_keyset_version,opaque_keys_activated_at FROM projects WHERE name=$1', name)
    if project is None or project['api_gateway_token_hash'] is None or project['opaque_keys_activated_at'] is None:
        raise _forbidden()
    if not hmac.compare_digest(hashlib.sha256(token.encode()).digest(), bytes(project['api_gateway_token_hash'])):
        raise _forbidden()
    return project


async def ensure_functions_enabled(conn, project, service):
    if service == 'functions' and not await conn.fetchval(
        'SELECT enabled FROM project_edge_functions WHERE project_id=$1', project['id']
    ):
        raise HTTPException(404, 'Edge Functions are disabled')


def extract_function_slug(uri_path: str, public_ref: str | None) -> str | None:
    if not public_ref:
        return None
    prefix = f'/{public_ref}/functions/v1/'
    if not uri_path.startswith(prefix):
        return None
    slug = uri_path[len(prefix):].split('/', 1)[0]
    if not FUNCTION_SLUG_RE.fullmatch(slug) or slug in RESERVED_FUNCTION_SLUGS:
        return None
    return slug


async def key_identity(conn, project, body, service, missing, required, *, internal_only: bool = False):
    _, _, _, parts = route(body.uri, project['public_ref'])
    allow_missing = missing
    if service == 'functions':
        slug = extract_function_slug(parts.path, project['public_ref']) if (not allow_missing and not internal_only) else None
        if slug:
            fn_row = await conn.fetchrow(
                '''SELECT ef.enabled,
                          EXISTS (
                              SELECT 1 FROM project_edge_function_configs cfg
                              WHERE cfg.project_id = ef.project_id
                                AND cfg.function_name = $2
                                AND cfg.published = true
                                AND cfg.verify_jwt = false
                          ) AS allow_missing
                   FROM project_edge_functions ef
                   WHERE ef.project_id = $1''',
                project['id'], slug,
            )
            if fn_row is None or not fn_row['enabled']:
                raise HTTPException(404, 'Edge Functions are disabled')
            allow_missing = bool(fn_row['allow_missing'])
        else:
            await ensure_functions_enabled(conn, project, service)
    try:
        api_key = _candidate_key(body.api_key, query_key(parts.query), parts.query, allow_missing=allow_missing)
    except OpaqueKeyError:
        raise _forbidden() from None
    authorization = body.authorization
    if authorization != authorization.strip():
        raise _forbidden()
    if api_key is None:
        if re.match(r'^Bearer\s+sb_(?:publishable|secret)_', authorization, flags=re.IGNORECASE):
            raise _forbidden()
        return None, None, True
    try:
        parsed = parse_opaque_key(project['id'], api_key)
        preserve = bool(service in {'storage','functions'} and authorization and not re.match(r'^Bearer\s+', authorization, re.IGNORECASE))
        if not preserve:
            preserve = should_preserve_authorization(api_key, authorization)
    except OpaqueKeyError:
        raise _forbidden() from None
    key = await conn.fetchrow('''                SELECT k.id, s.id AS slot_id, false AS administrative, false AS functions_internal, s.kind, s.allowed_services
                FROM project_api_keys k
                JOIN project_api_key_slots s ON s.id = k.slot_id
                WHERE s.project_id = $1
                  AND s.status = 'active'
                  AND k.secret_hash = $2
                  AND (k.expires_at IS NULL OR k.expires_at > now())
                  AND (
                      (
                          k.status = 'active'
                          AND k.activated_at IS NOT NULL
                          AND NOT EXISTS (
                              SELECT 1
                              FROM project_api_keys due
                              WHERE due.slot_id = k.slot_id
                                AND due.status = 'pending'
                                AND due.activate_at <= now()
                                AND due.confirmed_at IS NOT NULL
                          )
                      )
                      OR (
                          k.status = 'pending'
                          AND k.activate_at <= now()
                          AND k.confirmed_at IS NOT NULL
                      )
                  )
                UNION ALL
                SELECT sk.project_id AS id, NULL::uuid AS slot_id, true AS administrative, false AS functions_internal, 'secret' AS kind,
                       ARRAY['rest','graphql','storage']::text[] AS allowed_services
                FROM project_studio_keys sk
                WHERE sk.project_id = $1 AND sk.secret_hash = $2 AND sk.is_active
                UNION ALL
                SELECT fk.id, NULL::uuid AS slot_id, true AS administrative, true AS functions_internal, fk.kind,
                       ARRAY['auth','rest','graphql','storage','realtime','functions']::text[] AS allowed_services
                FROM project_function_keys fk JOIN project_edge_functions ef ON ef.project_id=fk.project_id
                WHERE fk.project_id=$1 AND fk.secret_hash=$2 AND fk.is_active AND ef.enabled
''', project['id'], parsed.digest)
    if key is None or key['kind'] != parsed.kind or service not in key['allowed_services'] or (required and parsed.role != required):
        raise _forbidden()
    return key, parsed, preserve


async def discovery_identity(conn, body):
    service, _, _, parts = route(body.uri, None)
    ref = parts.path.removeprefix('/config/')
    row = await conn.fetchrow(
        '''SELECT s.id AS slot_id, s.project_id, c.available, c.key_id
           FROM project_api_key_slots s
           LEFT JOIN public_client_configurations c ON c.application_ref = s.application_ref
           WHERE s.application_ref = $1 AND s.kind = 'publishable' ''',
        ref,
    )
    if row is None:
        raise HTTPException(404, 'Application configuration not found')
    if not row['available'] or row['key_id'] is None:
        raise HTTPException(410, 'Application configuration unavailable')
    return {'id': row['project_id']}, {'id': row['key_id'], 'slot_id': row['slot_id'], 'administrative': False}, service


async def _record_last_used(key_id) -> None:
    now_mono = time.monotonic()
    while _last_used_recorded:
        oldest_key, oldest_ts = next(iter(_last_used_recorded.items()))
        if now_mono - oldest_ts >= LAST_USED_REFRESH_SECONDS:
            del _last_used_recorded[oldest_key]
        else:
            break
    if key_id in _last_used_recorded:
        return
    _last_used_recorded[key_id] = now_mono
    try:
        async with _pool.acquire() as conn:
            await conn.execute(
                "UPDATE project_api_keys SET last_used_at=now() WHERE id=$1 AND (last_used_at IS NULL OR last_used_at < now()-interval '5 minutes')",
                key_id,
            )
    except BaseException:
        _last_used_recorded.pop(key_id, None)
        raise


@app.post('/v1/admit', status_code=204)
async def admit(body: AdmissionRequest, x_admission_secret: str = Header()):
    if not _verify_admission_secret(x_admission_secret):
        raise _forbidden()
    if body.method not in {'GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS'}:
        raise HTTPException(405, 'Method not permitted')
    if body.method == 'OPTIONS':
        return Response(status_code=204)
    pool, engine = _require_runtime()
    async with pool.acquire() as conn:
        if body.project_ref == '' and body.gateway_token == '':
            if body.method != 'GET':
                raise HTTPException(405, 'Only GET and OPTIONS are supported')
            project, identity, service = await discovery_identity(conn, body)
            discovery = True
        else:
            project = await project_identity(conn, body.project_ref, body.gateway_token)
            service, missing, required, _ = route(body.uri, project['public_ref'])
            identity, _, _ = await key_identity(conn, project, body, service, missing, required)
            if identity and identity['functions_internal']:
                raise _forbidden()
            discovery = False
        slot_id = identity['slot_id'] if identity else None
        prefetched_policies = await engine.policies(conn, project['id'], slot_id)
    ticket = await engine.issue(
        body, identity, project, service, discovery, prefetched_policies=prefetched_policies
    )
    return Response(status_code=204, headers={'X-Gateway-Admission':ticket} if ticket else {})


@app.get('/v1/authorize', status_code=204)
async def authorize(request: Request):
    h = request.headers
    if not h.get('x-gateway-admission'):
        raise _forbidden()
    pool, engine = _require_runtime()
    body = AdmissionRequest(project_ref=h.get('x-project-ref',''), gateway_token=h.get('x-project-gateway-token',''),
        uri=h.get('x-admission-uri',''), method=h.get('x-admission-method',''), client_ip='127.0.0.1',
        api_key=h.get('x-api-key-header',''), authorization=h.get('x-original-authorization',''))
    async with pool.acquire() as conn:
        project = await project_identity(conn, body.project_ref, body.gateway_token)
        service, missing, required, parts = route(body.uri, project['public_ref'])
        if body.uri != '/' + project['public_ref'] + h.get('x-gateway-request-uri',''):
            raise _forbidden()
        if h.get('x-target-service') not in {service, 'callback'} or body.method != h.get('x-gateway-request-method'):
            raise _forbidden()
        if h.get('x-target-service') == 'callback' and not missing:
            raise _forbidden()
        key, parsed, preserve = await key_identity(conn, project, body, service, missing, required)
        if key and key['functions_internal']:
            raise _forbidden()
        _, revisions = await engine.policies(conn, project['id'], key['slot_id'] if key else None)
    await engine.redeem(h.get('x-gateway-admission',''), body, project, key, revisions)
    if key and not key['administrative']:
        await _record_last_used(key['id'])
    headers = {'Cache-Control':'no-store','X-Opaque-Key-Present':'1' if key else '0',
        'X-Opaque-Preserve-Authorization':'1' if preserve else '0','X-Opaque-Keyset-Version':str(project['api_keyset_version'])}
    if parsed:
        headers.update({'X-Opaque-Key-Role':parsed.role,'X-Opaque-Key-Id':str(key['id'])})
    return Response(status_code=204, headers=headers)


@app.post('/v1/check-discovery', status_code=204)
async def check_discovery(body: AdmissionRequest, x_admission_secret: str = Header(), x_gateway_admission: str = Header()):
    if not _verify_admission_secret(x_admission_secret) or body.project_ref or body.gateway_token:
        raise _forbidden()
    pool, engine = _require_runtime()
    async with pool.acquire() as conn:
        project, key, _ = await discovery_identity(conn, body)
        _, revisions = await engine.policies(conn, project['id'], key['slot_id'])
    await engine.redeem(x_gateway_admission, body, project, key, revisions)
    return Response(status_code=204)


@app.get('/v1/functions-authorize', status_code=204)
async def functions_authorize(request: Request):
    # This transport accepts only the private runtime key namespace. Ordinary
    # keys still require the single-use public admission ticket.
    h = request.headers
    if h.get('x-gateway-admission'):
        raise _forbidden()
    method, uri = h.get('x-gateway-request-method', ''), h.get('x-gateway-request-uri', '')
    if method not in {'GET','HEAD','POST','PUT','PATCH','DELETE'} or not uri.startswith('/'):
        raise _forbidden()
    pool, engine = _require_runtime()
    async with pool.acquire() as conn:
        project = await project_identity(conn, h.get('x-project-ref', ''), h.get('x-project-gateway-token', ''))
        body = AdmissionRequest(project_ref=h['x-project-ref'], gateway_token=h['x-project-gateway-token'],
            uri='/' + project['public_ref'] + uri, method=method, client_ip='127.0.0.1',
            api_key=h.get('x-api-key-header', ''), authorization=h.get('x-original-authorization', ''))
        service, missing, required, _ = route(body.uri, project['public_ref'])
        if h.get('x-target-service') != service:
            raise _forbidden()
        key, parsed, preserve = await key_identity(conn, project, body, service, missing, required, internal_only=True)
        if not key or not key['functions_internal']:
            raise _forbidden()
    await engine.rate([str(project['id']) + ':functions-internal'], [_INTERNAL_FUNCTIONS_POLICY])
    return Response(status_code=204, headers={'Cache-Control':'no-store', 'X-Opaque-Key-Present':'1',
        'X-Opaque-Preserve-Authorization':'1' if preserve else '0',
        'X-Opaque-Keyset-Version':str(project['api_keyset_version']),
        'X-Opaque-Key-Role':parsed.role, 'X-Opaque-Key-Id':str(key['id'])})
