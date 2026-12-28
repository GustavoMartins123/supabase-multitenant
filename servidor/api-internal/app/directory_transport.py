"""Challenge-bound canonical directory read using pooled HTTPS connections."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import ssl
import time
from urllib.parse import urlsplit
import weakref

import httpx

_MAX_DIRECTORY_BYTES = 4 * 1024 * 1024
_DEFAULT_ASYNC_CLIENT = httpx.AsyncClient
_loop_clients: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    dict[tuple[str, str, tuple[str, int, int, int] | str | None], httpx.AsyncClient],
] = weakref.WeakKeyDictionary()
_ssl_contexts: dict[tuple[str, int, int, int] | str | None, ssl.SSLContext] = {}


class DirectoryUnavailable(RuntimeError):
    pass


def _ca_cache_key(ca_file: str | None) -> tuple[str, int, int, int] | str | None:
    if not ca_file:
        return None
    try:
        st = os.stat(ca_file)
        return (ca_file, st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return ca_file


def _ssl_context_for(ca_file: str | None) -> ssl.SSLContext:
    cache_key = _ca_cache_key(ca_file)
    context = _ssl_contexts.get(cache_key)
    if context is None:
        context = ssl.create_default_context(cafile=ca_file)
        context.check_hostname = True
        if ca_file:
            for existing_key in [k for k in _ssl_contexts if isinstance(k, tuple) and k[0] == ca_file]:
                _ssl_contexts.pop(existing_key, None)
        _ssl_contexts[cache_key] = context
    return context


def _get_pooled_client(scheme: str, netloc: str, ca_file: str | None) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    clients = _loop_clients.get(loop)
    if clients is None:
        clients = {}
        _loop_clients[loop] = clients
    ca_key = _ca_cache_key(ca_file) if scheme == 'https' else None
    key = (scheme, netloc, ca_key)
    client = clients.get(key)
    if client is None or client.is_closed:
        if scheme == 'https' and ca_file:
            stale_keys = [
                k for k in clients
                if k[0] == scheme and k[1] == netloc and k != key
                and ((isinstance(k[2], tuple) and k[2][0] == ca_file) or k[2] == ca_file)
            ]
            for stale_key in stale_keys:
                stale_client = clients.pop(stale_key)
                if not stale_client.is_closed:
                    loop.create_task(stale_client.aclose())
        verify: bool | ssl.SSLContext = _ssl_context_for(ca_file) if scheme == 'https' else True
        client = httpx.AsyncClient(
            verify=verify,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(5.0),
        )
        clients[key] = client
    return client


async def close_directory_clients() -> None:
    loop = asyncio.get_running_loop()
    clients = _loop_clients.pop(loop, None)
    if not clients:
        return
    await asyncio.gather(*(client.aclose() for client in clients.values()), return_exceptions=True)


def _validate_snapshot(body: bytes, nonce: str, signature: str, secret: str) -> dict:
    expected = hmac.new(secret.encode(), b'studio-directory-v1\n' + nonce.encode() + b'\n' + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise DirectoryUnavailable('Invalid directory response signature')
    result = json.loads(body)
    if not isinstance(result, dict) or not isinstance(result.get('sequence'), int) or isinstance(result['sequence'], bool) or not 0 < result['sequence'] <= 9007199254740991 or not isinstance(result.get('revision'), str) or not re.fullmatch('[0-9a-f]{64}', result['revision']) or not isinstance(result.get('users'), list):
        raise DirectoryUnavailable('Invalid directory snapshot')
    seen = set()
    for user in result['users']:
        if not isinstance(user, dict) or not isinstance(user.get('id'), str) or not re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', user['id']) or user['id'] in seen or not isinstance(user.get('is_active'), bool) or not isinstance(user.get('groups'), list) or not all(isinstance(g, str) for g in user['groups']):
            raise DirectoryUnavailable('Invalid directory user')
        seen.add(user['id'])
    return result


async def _fetch(client: httpx.AsyncClient, url: str, headers: dict[str, str], nonce: str, secret: str) -> dict:
    async with client.stream('GET', url, headers=headers) as response:
        response.raise_for_status()
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > _MAX_DIRECTORY_BYTES:
                raise DirectoryUnavailable('Directory exceeds size limit')
            chunks.append(chunk)
        body = b''.join(chunks)
        signature = response.headers.get('X-Directory-Signature', '')
    return _validate_snapshot(body, nonce, signature, secret)


async def read_directory(origin: str, secret: str, ca_file: str | None) -> dict:
    parsed = urlsplit(origin)
    if not secret or parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.path not in {'', '/'} or parsed.username or parsed.query or parsed.fragment:
        raise DirectoryUnavailable('Canonical Studio callback is not configured')
    target = '/internal/users/directory'
    nonce = secrets.token_hex(16)
    timestamp = str(int(time.time()))
    canonical = '\n'.join(('internal-hmac-v1', 'projects-api', 'GET', target, timestamp, nonce, hashlib.sha256(b'').hexdigest()))
    headers = {
        'X-Internal-Version': 'internal-hmac-v1', 'X-Internal-Service': 'projects-api',
        'X-Internal-Timestamp': timestamp, 'X-Internal-Nonce': nonce,
        'X-Internal-Signature': hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest(),
    }
    url = origin.rstrip('/') + target
    try:
        if httpx.AsyncClient is _DEFAULT_ASYNC_CLIENT:
            client = _get_pooled_client(parsed.scheme, parsed.netloc, ca_file)
            return await _fetch(client, url, headers, nonce, secret)
        verify: bool | ssl.SSLContext = _ssl_context_for(ca_file) if parsed.scheme == 'https' else True
        async with httpx.AsyncClient(
            verify=verify,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(5.0),
        ) as client:
            return await _fetch(client, url, headers, nonce, secret)
    except DirectoryUnavailable:
        raise
    except Exception as exc:
        raise DirectoryUnavailable('Canonical directory could not be proved') from exc
