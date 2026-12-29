from __future__ import annotations

import asyncio
from collections import OrderedDict
import errno
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID

import asyncpg
from fastapi import HTTPException

from app.meta_connections import (
    get_project_assistant_reader_connection_string,
    get_project_meta_connection_string,
)


class TenantPoolUnavailable(Exception):
    pass


def _is_resource_exhaustion(exc: BaseException) -> bool:
    return isinstance(exc, asyncpg.TooManyConnectionsError) or (
        isinstance(exc, OSError) and exc.errno in (errno.EMFILE, errno.ENFILE)
    )


async def reset_tenant_session(connection):
    await connection.reset()
    await connection.execute("SET SESSION AUTHORIZATION DEFAULT; RESET ROLE")


@dataclass
class TenantPools:
    dsns: dict[str, str] = field(repr=False)
    pools: dict = field(default_factory=dict)
    users: int = 0
    touched: float = field(default_factory=time.monotonic)
    invalidated: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


class TenantPoolManager:
    def __init__(self, *, size_per_role=2, max_tenants: int | None = None, max_requests=8,
                 acquire_timeout=2.0, idle_seconds=60.0, factory=asyncpg.create_pool):
        if min(size_per_role, max_requests, acquire_timeout, idle_seconds) <= 0:
            raise ValueError("Tenant pool settings must be positive")
        if max_tenants is not None and max_tenants <= 0:
            raise ValueError("Tenant pool max_tenants must be positive when set")
        self.size_per_role = size_per_role
        self.max_tenants = max_tenants
        self.max_requests = max_requests
        self.acquire_timeout = acquire_timeout
        self.idle_seconds = idle_seconds
        self.factory = factory
        self._tenants: OrderedDict[str, TenantPools] = OrderedDict()
        self._lock = asyncio.Lock()
        self._closed = False

    async def _close(self, entry):
        pools = list(entry.pools.values())
        entry.pools.clear()
        if not pools:
            return
        try:
            async with asyncio.timeout(5):
                await asyncio.gather(*(pool.close() for pool in pools))
        except BaseException as exc:
            for pool in pools:
                pool.terminate()
            if not isinstance(exc, TimeoutError):
                raise

    def _collect_expired_locked(self, now: float) -> list[TenantPools]:
        to_close: list[TenantPools] = []
        for key, candidate in list(self._tenants.items()):
            if candidate.users == 0 and (
                candidate.invalidated or now - candidate.touched >= self.idle_seconds
            ):
                del self._tenants[key]
                to_close.append(candidate)
        return to_close

    async def _evict_one_idle(self, *, exclude: TenantPools | None = None) -> bool:
        victim: TenantPools | None = None
        async with self._lock:
            for key, candidate in list(self._tenants.items()):
                if candidate is not exclude and candidate.users == 0 and candidate.pools:
                    victim = self._tenants.pop(key)
                    victim.invalidated = True
                    break
        if victim is None:
            return False
        await self._close(victim)
        return True

    async def _release_reservation(self, identity: str, entry: TenantPools) -> None:
        to_close: list[TenantPools] = []
        async with self._lock:
            entry.users -= 1
            now = time.monotonic()
            entry.touched = now
            if entry.invalidated and entry.users == 0:
                if self._tenants.get(identity) is entry:
                    del self._tenants[identity]
                to_close.append(entry)
            elif self._tenants.get(identity) is entry:
                self._tenants.move_to_end(identity)
            to_close.extend(self._collect_expired_locked(now))
        if to_close:
            await asyncio.gather(*(self._close(item) for item in to_close), return_exceptions=True)

    async def _reserve(self, identity, dsns, access):
        to_close: list[TenantPools] = []
        async with self._lock:
            if self._closed:
                raise TenantPoolUnavailable("Tenant pools are shutting down")
            now = time.monotonic()
            to_close.extend(self._collect_expired_locked(now))
            entry = self._tenants.get(identity)
            if entry and entry.dsns != dsns:
                if entry.users:
                    raise TenantPoolUnavailable("Tenant database identity changed during use")
                del self._tenants[identity]
                entry.invalidated = True
                to_close.append(entry)
                entry = None
            if entry is None:
                if self.max_tenants is not None and len(self._tenants) >= self.max_tenants:
                    victim_key = next(
                        (key for key, value in self._tenants.items() if not value.users),
                        None,
                    )
                    if victim_key is None:
                        raise TenantPoolUnavailable("Tenant pool capacity exhausted")
                    expired = self._tenants.pop(victim_key)
                    expired.invalidated = True
                    to_close.append(expired)
                entry = TenantPools(dict(dsns), touched=now)
                self._tenants[identity] = entry
            else:
                entry.touched = now
                self._tenants.move_to_end(identity)
            if entry.users >= self.max_requests:
                raise TenantPoolUnavailable("Tenant request capacity exhausted")
            entry.users += 1

        try:
            if to_close:
                await asyncio.gather(*(self._close(expired) for expired in to_close))
            async with entry.lock:
                if access not in entry.pools:
                    while True:
                        try:
                            entry.pools[access] = await self.factory(
                                dsns[access], min_size=0, max_size=self.size_per_role,
                                timeout=5, command_timeout=30, reset=reset_tenant_session,
                                max_inactive_connection_lifetime=self.idle_seconds,
                            )
                            break
                        except Exception as exc:
                            if _is_resource_exhaustion(exc) and await self._evict_one_idle(exclude=entry):
                                continue
                            raise TenantPoolUnavailable("Tenant database pool creation failed") from exc
                return entry, entry.pools[access]
        except BaseException:
            await self._release_reservation(identity, entry)
            raise

    async def invalidate(self, tenant_uuid: str | UUID) -> bool:
        identity = str(UUID(str(tenant_uuid)))
        entry: TenantPools | None = None
        async with self._lock:
            entry = self._tenants.pop(identity, None)
            if entry is None:
                return False
            entry.invalidated = True
            should_close = entry.users == 0
        if should_close:
            await self._close(entry)
        return True

    @asynccontextmanager
    async def connection(self, tenant_uuid, dsns, access):
        identity = str(UUID(str(tenant_uuid)))
        if access not in {"reader", "admin"} or set(dsns) != {"reader", "admin"}:
            raise ValueError("Explicit reader and admin database identities required")
        try:
            async with asyncio.timeout(self.acquire_timeout):
                entry, pool = await self._reserve(identity, dsns, access)
        except TimeoutError as exc:
            raise TenantPoolUnavailable("Tenant pool admission timed out") from exc
        try:
            while True:
                try:
                    connection = await pool.acquire(timeout=self.acquire_timeout)
                    break
                except Exception as exc:
                    if _is_resource_exhaustion(exc) and await self._evict_one_idle(exclude=entry):
                        continue
                    raise TenantPoolUnavailable("Tenant database acquisition failed") from exc
            try:
                yield connection
            finally:
                try:
                    await pool.release(connection, timeout=self.acquire_timeout)
                except Exception as exc:
                    raise TenantPoolUnavailable("Tenant database session cleanup failed") from exc
        finally:
            await self._release_reservation(identity, entry)

    async def close(self):
        async with self._lock:
            self._closed = True
            entries = list(self._tenants.values())
            for entry in entries:
                entry.invalidated = True
            self._tenants.clear()
        await asyncio.gather(*(self._close(entry) for entry in entries))


tenant_pools = TenantPoolManager()


@asynccontextmanager
async def tenant_connection(project, access):
    try:
        dsns = {
            "reader": get_project_assistant_reader_connection_string(project["name"], project["tenant_uuid"]),
            "admin": get_project_meta_connection_string(project["name"], project["tenant_uuid"]),
        }
        async with tenant_pools.connection(project["tenant_uuid"], dsns, access) as connection:
            yield connection
    except TenantPoolUnavailable as exc:
        raise HTTPException(503, "Tenant database pool unavailable or saturated") from exc
