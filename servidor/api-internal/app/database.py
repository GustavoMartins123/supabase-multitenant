"""Estado e ciclo de vida do pool e locks consultivos do control plane."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import asyncpg


_pool: asyncpg.Pool | None = None
_dsn: str | None = None
_DEDICATED_LISTENER_CONNECTIONS = 2


async def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool not initialized")
    return _pool


def get_dsn() -> str:
    if _dsn is None:
        raise RuntimeError("Database pool not initialized")
    return _dsn


async def _compute_pool_max_size(dsn: str) -> int:
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            """
            SELECT
                current_setting('max_connections')::int AS max_connections,
                current_setting('superuser_reserved_connections')::int AS reserved,
                (SELECT rolconnlimit FROM pg_roles WHERE rolname = current_user) AS rolconnlimit
            """
        )
    finally:
        await conn.close()
    if row is None:
        raise RuntimeError("Unable to inspect PostgreSQL connection limits")
    effective_max = int(row["max_connections"]) - int(row["reserved"])
    role_limit = row["rolconnlimit"]
    if role_limit is not None and int(role_limit) > 0:
        effective_max = min(effective_max, int(role_limit))
    # Reserve the LISTEN hub connections and split the remaining backend
    # budget between short HTTP-pool borrows and dedicated lock sessions.
    return max(1, (effective_max - _DEDICATED_LISTENER_CONNECTIONS) // 2)


async def initialize_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int | None = None,
) -> asyncpg.Pool:
    global _pool, _dsn
    if _pool is not None:
        return _pool
    resolved_max_size = (
        max_size if max_size is not None else await _compute_pool_max_size(dsn)
    )
    resolved_min_size = min(min_size, resolved_max_size)
    pool = await asyncpg.create_pool(
        dsn,
        min_size=resolved_min_size,
        max_size=resolved_max_size,
    )
    _pool = pool
    _dsn = dsn
    return pool


async def close_pool() -> None:
    global _pool, _dsn
    if _pool is None:
        _dsn = None
        return
    try:
        await _pool.close()
    finally:
        _pool = None
        _dsn = None


async def open_advisory_lock_connection() -> asyncpg.Connection:
    """Abre conexao dedicada fora do pool HTTP para advisory locks de sessao."""
    return await asyncpg.connect(get_dsn())


def _consume_task_exception(task: asyncio.Task[None]) -> None:
    try:
        task.exception()
    except (asyncio.CancelledError, Exception):
        pass


async def _unlock_and_close_connection(
    conn: asyncpg.Connection,
    acquired: list[str],
) -> None:
    clean = not conn.is_closed()
    try:
        if clean:
            for lock_key in reversed(acquired):
                released = await conn.fetchval(
                    "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                    lock_key,
                )
                if released is not True:
                    clean = False
                    print(
                        "[advisory-lock] pg_advisory_unlock did not return True; "
                        "terminating dedicated lock connection"
                    )
                    break
    except BaseException:
        clean = False
        raise
    finally:
        if not clean:
            conn.terminate()
        else:
            try:
                await conn.close()
            except BaseException:
                conn.terminate()
                raise


async def _release_dedicated_lock_connection(
    conn: asyncpg.Connection,
    acquired: list[str],
    *,
    poisoned: bool,
) -> None:
    if poisoned or conn.is_closed():
        conn.terminate()
        return

    if not acquired:
        close_task = asyncio.create_task(conn.close())
        close_task.add_done_callback(_consume_task_exception)
        try:
            await asyncio.shield(close_task)
        except asyncio.CancelledError:
            close_task.cancel()
            conn.terminate()
            raise
        except Exception:
            conn.terminate()
        return

    unlock_task = asyncio.create_task(
        _unlock_and_close_connection(conn, acquired)
    )
    unlock_task.add_done_callback(_consume_task_exception)
    try:
        await asyncio.shield(unlock_task)
    except asyncio.CancelledError:
        unlock_task.cancel()
        conn.terminate()
        raise
    except Exception:
        if not conn.is_closed():
            conn.terminate()
        print(
            "[advisory-lock] unlock failed; terminated dedicated lock connection "
            f"for {len(acquired)} lock(s)"
        )


@asynccontextmanager
async def advisory_lock_session(
    lock_keys: Sequence[str],
    *,
    try_lock: bool = False,
) -> AsyncIterator[bool]:
    """Adquire advisory locks de sessao em conexao isolada fora do pool HTTP.

    Cada escopo abre uma sessao propria no PostgreSQL para evitar reentrancia
    entre corrotinas no mesmo processo e nunca reter conexoes do pool HTTP
    durante esperas externas. Falhas ou cancelamentos terminam a sessao.
    """
    keys = tuple(lock_keys)
    if not keys:
        yield True
        return

    conn = await open_advisory_lock_connection()
    acquired: list[str] = []
    poisoned = False
    try:
        for lock_key in keys:
            if try_lock:
                try:
                    locked = await conn.fetchval(
                        "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                        lock_key,
                    )
                except BaseException:
                    poisoned = True
                    raise
                if locked is not True:
                    yield False
                    return
                acquired.append(lock_key)
            else:
                try:
                    await conn.execute(
                        "SELECT pg_advisory_lock(hashtextextended($1, 0))",
                        lock_key,
                    )
                except BaseException:
                    poisoned = True
                    raise
                acquired.append(lock_key)
        yield True
    finally:
        await _release_dedicated_lock_connection(
            conn, acquired, poisoned=poisoned
        )
