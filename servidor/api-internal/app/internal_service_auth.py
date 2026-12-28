"""Autenticacao HMAC de chamadas Studio Gateway -> Projects API.

A identidade do servico e vinculada ao metodo, request-target, timestamp,
nonce e hash do body. A identidade/autorizacao do usuario permanece uma
camada separada por X-User-Token nas rotas que representam acoes humanas.
"""

from __future__ import annotations

import asyncio
import re
import socket
import time
from collections import OrderedDict
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.internal_hmac import (
    INTERNAL_HMAC_VERSION,
    request_target_from_scope,
    verify_internal_hmac_signature,
)
from app.runtime_config import (
    INTERNAL_HMAC_MAX_SKEW_SECONDS,
    INTERNAL_HMAC_REDIS_HOST,
    INTERNAL_HMAC_REDIS_PASSWORD,
    INTERNAL_HMAC_REDIS_PORT,
    INTERNAL_HMAC_REDIS_USERNAME,
    STUDIO_GATEWAY_HMAC_SECRET,
)

_NONCE_RE = re.compile(r"^[0-9a-fA-F]{32,128}$")
_SIGNATURE_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_nonce_lock = asyncio.Lock()
_nonce_expirations: OrderedDict[str, float] = OrderedDict()
_nonce_redis_client: Any = None
_nonce_redis_loop: asyncio.AbstractEventLoop | None = None


def _json_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _create_nonce_redis_client() -> Any:
    from redis.asyncio import ConnectionPool, Redis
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
                    raise OSError(f"Unable to resolve {self.host}:{self.port}")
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
                    raise last_error or OSError(
                        f"Unable to connect to {self.host}:{self.port}"
                    )
            self._reader = reader
            self._writer = writer
            sock = writer.transport.get_extra_info("socket")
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
        host=INTERNAL_HMAC_REDIS_HOST,
        port=INTERNAL_HMAC_REDIS_PORT,
        username=INTERNAL_HMAC_REDIS_USERNAME,
        password=INTERNAL_HMAC_REDIS_PASSWORD,
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
        retry_on_timeout=False,
        lib_name=None,
        lib_version=None,
    )
    return Redis.from_pool(pool)


def _get_nonce_redis_client() -> Any:
    global _nonce_redis_client, _nonce_redis_loop
    loop = asyncio.get_running_loop()
    if _nonce_redis_client is not None and _nonce_redis_loop is loop:
        return _nonce_redis_client
    _nonce_redis_client = _create_nonce_redis_client()
    _nonce_redis_loop = loop
    return _nonce_redis_client


async def close_internal_nonce_client() -> None:
    global _nonce_redis_client, _nonce_redis_loop
    client = _nonce_redis_client
    loop = _nonce_redis_loop
    _nonce_redis_client = None
    _nonce_redis_loop = None
    if client is not None and loop is asyncio.get_running_loop():
        await client.aclose()


async def _claim_nonce_in_redis(service: str, nonce: str, *, ttl: int) -> bool:
    """Reivindica o nonce atomicamente no Redis compartilhado (`SET ... NX EX`)."""
    client = _get_nonce_redis_client()
    key = f"internal:hmac:{service}:{nonce.lower()}"
    claimed = await client.set(key, "1", nx=True, ex=int(ttl))
    return claimed is True


def _prune_expired_nonces_locked(now: float) -> None:
    while _nonce_expirations:
        first_key, expires_at = next(iter(_nonce_expirations.items()))
        if expires_at > now:
            break
        _nonce_expirations.pop(first_key, None)


async def _is_nonce_seen_in_memory(service: str, nonce: str, *, now: float) -> bool:
    cache_key = f"{service}:{nonce.lower()}"
    async with _nonce_lock:
        _prune_expired_nonces_locked(now)
        current_expiry = _nonce_expirations.get(cache_key)
        return current_expiry is not None and current_expiry > now


async def _record_nonce_in_memory(
    service: str, nonce: str, *, now: float, ttl: int
) -> None:
    cache_key = f"{service}:{nonce.lower()}"
    async with _nonce_lock:
        _prune_expired_nonces_locked(now)
        _nonce_expirations[cache_key] = now + ttl
        _nonce_expirations.move_to_end(cache_key)


async def _claim_nonce(service: str, nonce: str, *, now: float) -> bool:
    """Registra nonce por toda a janela na qual o timestamp seria aceito.

    O cache em processo atua apenas como filtro previo de replays locais;
    o nonce so entra nele depois que o Redis confirma `SET ... NX EX`, para
    que indisponibilidade transitoria falhe fechado (503) sem poluir memoria.
    """
    ttl = INTERNAL_HMAC_MAX_SKEW_SECONDS * 2 + 5
    if await _is_nonce_seen_in_memory(service, nonce, now=now):
        return False
    if not await _claim_nonce_in_redis(service, nonce, ttl=ttl):
        return False
    await _record_nonce_in_memory(service, nonce, now=now, ttl=ttl)
    return True


def _validate_internal_headers(
    request: Request,
) -> tuple[str, int, str, str, str] | JSONResponse:
    headers = request.headers
    version = headers.get("X-Internal-Version") or ""
    service = headers.get("X-Internal-Service") or ""
    raw_timestamp = headers.get("X-Internal-Timestamp") or ""
    nonce = headers.get("X-Internal-Nonce") or ""
    signature = headers.get("X-Internal-Signature") or ""

    if version != INTERNAL_HMAC_VERSION:
        return _json_error(401, "Unauthorized: Missing or unsupported internal HMAC version")
    if service != "studio-nginx":
        return _json_error(403, "Forbidden: Internal service is not allowed")
    if not _NONCE_RE.fullmatch(nonce):
        return _json_error(401, "Unauthorized: Invalid internal HMAC nonce")
    if not _SIGNATURE_RE.fullmatch(signature):
        return _json_error(401, "Unauthorized: Invalid internal HMAC signature")

    try:
        timestamp = int(raw_timestamp)
    except ValueError:
        return _json_error(401, "Unauthorized: Invalid internal HMAC timestamp")

    now = int(time.time())
    if abs(now - timestamp) > INTERNAL_HMAC_MAX_SKEW_SECONDS:
        return _json_error(401, "Unauthorized: Expired internal HMAC signature")

    return service, timestamp, nonce, signature, version


async def _verify_internal_body_and_nonce(
    request: Request,
    body: bytes,
    parsed: tuple[str, int, str, str, str],
) -> JSONResponse | None:
    service, timestamp, nonce, signature, version = parsed
    target = request_target_from_scope(request.scope)
    if not verify_internal_hmac_signature(
        STUDIO_GATEWAY_HMAC_SECRET,
        service=service,
        method=request.method,
        target=target,
        body=body,
        timestamp=timestamp,
        nonce=nonce,
        signature=signature,
        version=version,
    ):
        return _json_error(403, "Forbidden: Invalid internal HMAC signature")

    now = int(time.time())
    try:
        claimed = await _claim_nonce(service, nonce, now=float(now))
    except Exception:  # noqa: BLE001
        return _json_error(503, "Internal replay protection is unavailable")
    if not claimed:
        return _json_error(401, "Unauthorized: Replayed internal HMAC signature")

    request.state.internal_service = service
    return None


async def authenticate_internal_request(request: Request) -> JSONResponse | None:
    """Exige internal-hmac-v1 em toda a Projects API, exceto healthz."""
    if request.url.path == "/healthz":
        return None

    parsed = _validate_internal_headers(request)
    if isinstance(parsed, JSONResponse):
        return parsed

    body = await request.body()
    return await _verify_internal_body_and_nonce(request, body, parsed)


class InternalServiceAuthenticationMiddleware:
    """Camada externa ASGI pura que valida a identidade criptografica do caller."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        if request.url.path == "/healthz":
            await self.app(scope, receive, send)
            return

        parsed = _validate_internal_headers(request)
        if isinstance(parsed, JSONResponse):
            await parsed(scope, receive, send)
            return

        body_chunks: list[bytes] = []
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if chunk:
                body_chunks.append(chunk)
            more_body = bool(message.get("more_body", False))
        body = b"".join(body_chunks)

        auth_error = await _verify_internal_body_and_nonce(request, body, parsed)
        if auth_error is not None:
            await auth_error(scope, receive, send)
            return

        replayed = False

        async def replay_receive() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)
