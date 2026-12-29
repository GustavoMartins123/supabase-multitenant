"""Cliente da API interna de cache de service keys do OpenResty."""

import asyncio
import json
import weakref

import httpx

from app.internal_hmac import build_internal_hmac_headers
from app.project_public_ref import validate_public_ref
from app.runtime_config import (
    PROJECTS_API_HMAC_SECRET,
    STUDIO_CACHE_INVALIDATION_URL,
    build_studio_cache_ssl_context,
)

_DEFAULT_HTTPX = httpx
_DEFAULT_BUILD_SSL_CONTEXT = build_studio_cache_ssl_context
_loop_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def _get_pooled_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _loop_clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=3.0,
            verify=build_studio_cache_ssl_context(),
        )
        _loop_clients[loop] = client
    return client


async def close_service_key_cache_clients() -> None:
    loop = asyncio.get_running_loop()
    client = _loop_clients.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


async def _post_invalidation(url: str, body: bytes, label: str) -> None:
    headers = {
        "Content-Type": "application/json",
        **build_internal_hmac_headers(
            PROJECTS_API_HMAC_SECRET,
            "POST",
            url,
            body,
            service="projects-api",
        ),
    }
    use_pool = (
        httpx is _DEFAULT_HTTPX
        and build_studio_cache_ssl_context is _DEFAULT_BUILD_SSL_CONTEXT
    )
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            if use_pool:
                client = _get_pooled_client()
                response = await client.post(
                    url,
                    headers=headers,
                    content=body,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=3.0,
                    verify=build_studio_cache_ssl_context(),
                ) as client:
                    response = await client.post(
                        url,
                        headers=headers,
                        content=body,
                    )
            response.raise_for_status()
            return
        except (httpx.HTTPError, httpx.TimeoutException) as exc:
            last_error = exc
            if attempt < 3:
                await asyncio.sleep(0.2 * attempt)
                headers.update(
                    build_internal_hmac_headers(
                        PROJECTS_API_HMAC_SECRET,
                        "POST",
                        url,
                        body,
                        service="projects-api",
                    )
                )
    raise RuntimeError(f"{label} failed after 3 attempts: {last_error}")


async def invalidate_service_key_cache(project_ref: str, version: int) -> None:
    project_ref = validate_public_ref(project_ref)
    url = f"{STUDIO_CACHE_INVALIDATION_URL}/internal/cache/service-key/{project_ref}"
    body = json.dumps(
        {"project_key_version": version},
        separators=(",", ":"),
    ).encode("utf-8")
    await _post_invalidation(url, body, "service key cache invalidation")


async def invalidate_studio_context_cache(project_ref: str) -> None:
    project_ref = validate_public_ref(project_ref)
    url = f"{STUDIO_CACHE_INVALIDATION_URL}/internal/cache/studio-context/{project_ref}"
    await _post_invalidation(url, b"{}", "studio context cache invalidation")
