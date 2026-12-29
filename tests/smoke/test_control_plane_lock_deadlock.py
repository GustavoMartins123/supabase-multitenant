"""Behavioral tests for control-plane pool isolation and advisory locks."""

from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "x" * 32)
try:
    from cryptography.fernet import Fernet

    _keys = [Fernet.generate_key().decode() for _ in range(3)]
except Exception:
    _keys = ["x" * 44, "y" * 44, "z" * 44]
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", _keys[0])
os.environ.setdefault("PG_META_CRYPTO_KEY", _keys[1])
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", _keys[2])
os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
os.environ.setdefault("EDGE_BUNDLER_HMAC_SECRET", "6" * 64)
os.environ.setdefault("INTERNAL_HMAC_REDIS_PASSWORD", "4" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "s" * 16)

from fastapi import HTTPException  # noqa: E402

import app.database as database  # noqa: E402
import app.jobs as jobs  # noqa: E402
import app.routers.opaque_keys as opaque_keys  # noqa: E402


class FakeLockRegistry:
    """Simulates PostgreSQL session-scoped advisory locks across connections."""

    def __init__(self) -> None:
        self.owners: dict[str, FakeDedicatedLockConn] = {}
        self.history: list[tuple[str, str]] = []
        self.connections: list[FakeDedicatedLockConn] = []

    def try_acquire(self, key: str, owner: FakeDedicatedLockConn) -> bool:
        existing = self.owners.get(key)
        if existing is not None and existing is not owner:
            return False
        self.owners[key] = owner
        self.history.append(("lock", key))
        return True

    def release(self, key: str, owner: FakeDedicatedLockConn) -> bool:
        if self.owners.get(key) is not owner:
            return False
        del self.owners[key]
        self.history.append(("unlock", key))
        return True

    def drop_session(self, owner: FakeDedicatedLockConn) -> None:
        for key in [k for k, v in self.owners.items() if v is owner]:
            del self.owners[key]
            self.history.append(("drop", key))


class FakeDedicatedLockConn:
    def __init__(
        self,
        registry: FakeLockRegistry,
        *,
        on_lock: asyncio.Event | None = None,
        lock_started: asyncio.Event | None = None,
        on_unlock: asyncio.Event | None = None,
        unlock_started: asyncio.Event | None = None,
        unlock_error: BaseException | None = None,
        unlock_result: object = True,
        fail_keys: set[str] | None = None,
    ) -> None:
        self.registry = registry
        self.closed = False
        self.terminated = False
        self.close_calls = 0
        self.terminate_calls = 0
        self.on_lock = on_lock
        self.lock_started = lock_started
        self.on_unlock = on_unlock
        self.unlock_started = unlock_started
        self.unlock_error = unlock_error
        self.unlock_result = unlock_result
        self.fail_keys = fail_keys or set()
        self.registry.connections.append(self)

    def is_closed(self) -> bool:
        return self.closed

    async def execute(self, query: str, *args: object) -> str:
        if "pg_advisory_lock" in query:
            key = str(args[0])
            if self.lock_started is not None:
                self.lock_started.set()
            if self.on_lock is not None:
                await self.on_lock.wait()
            while not self.registry.try_acquire(key, self):
                await asyncio.sleep(0.005)
            return "SELECT 1"
        raise AssertionError(f"unexpected execute: {query}")

    async def fetchval(self, query: str, *args: object) -> object:
        key = str(args[0])
        if "pg_try_advisory_lock" in query:
            if self.lock_started is not None:
                self.lock_started.set()
            if self.on_lock is not None:
                await self.on_lock.wait()
            if key in self.fail_keys:
                return False
            return self.registry.try_acquire(key, self)
        if "pg_advisory_unlock" in query:
            if self.unlock_started is not None:
                self.unlock_started.set()
            if self.on_unlock is not None:
                await self.on_unlock.wait()
            if self.unlock_error is not None:
                raise self.unlock_error
            if self.unlock_result is not True:
                return self.unlock_result
            return self.registry.release(key, self)
        raise AssertionError(f"unexpected fetchval: {query}")

    async def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        self.registry.drop_session(self)

    def terminate(self) -> None:
        self.terminate_calls += 1
        self.terminated = True
        self.closed = True
        self.registry.drop_session(self)


class FakeTx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> bool:
        return False


class FakeBoundedConn:
    def __init__(self, pool: FakeBoundedPool) -> None:
        self.pool = pool

    def transaction(self) -> FakeTx:
        return FakeTx()

    async def execute(self, query: str, *args: object) -> str:
        self.pool.executes.append((query, args))
        return "UPDATE 1"

    async def fetchrow(self, query: str, *args: object) -> dict:
        if "FROM projects WHERE public_ref" in query:
            project_ref = str(args[0])
            return self.pool.projects_by_ref[project_ref]
        if "opaque_keys_prepared_at" in query:
            return dict(self.pool.migration_states[args[0]])
        raise AssertionError(f"unexpected fetchrow: {query}")


class FakeBoundedAcquire:
    def __init__(self, pool: FakeBoundedPool) -> None:
        self.pool = pool
        self.conn = FakeBoundedConn(pool)

    async def __aenter__(self) -> FakeBoundedConn:
        await self.pool.semaphore.acquire()
        self.pool.in_use += 1
        self.pool.peak_in_use = max(self.pool.peak_in_use, self.pool.in_use)
        return self.conn

    async def __aexit__(self, *exc: object) -> bool:
        self.pool.in_use -= 1
        self.pool.semaphore.release()
        return False


class FakeBoundedPool:
    def __init__(self, max_size: int) -> None:
        self.max_size = max_size
        self.semaphore = asyncio.Semaphore(max_size)
        self.in_use = 0
        self.peak_in_use = 0
        self.executes: list[tuple[str, tuple[object, ...]]] = []
        self.projects_by_ref: dict[str, dict] = {}
        self.migration_states: dict[uuid.UUID, dict] = {}

    def acquire(self) -> FakeBoundedAcquire:
        return FakeBoundedAcquire(self)

    async def execute(self, query: str, *args: object) -> str:
        async with self.acquire() as conn:
            return await conn.execute(query, *args)


class ControlPlaneLockDeadlockTest(unittest.IsolatedAsyncioTestCase):
    async def test_many_concurrent_actions_do_not_starve_pool_or_self_deadlock(
        self,
    ) -> None:
        pool = FakeBoundedPool(max_size=10)
        registry = FakeLockRegistry()
        queue = jobs.ProjectActionQueue()
        total_actions = 20
        entered = 0
        all_entered = asyncio.Event()
        completed_jobs: list[str] = []

        async def _provider() -> FakeBoundedPool:
            return pool

        async def _open_lock() -> FakeDedicatedLockConn:
            return FakeDedicatedLockConn(registry)

        async def _make_runner(job_id: str):
            nonlocal entered
            entered += 1
            self.assertEqual(pool.in_use, 0)
            if entered == total_actions:
                all_entered.set()
            await all_entered.wait()
            await jobs.set_job_status(job_id, "running", progress=50)
            await jobs.set_job_status(job_id, "done", progress=100)
            completed_jobs.append(job_id)

        with (
            mock.patch.object(jobs, "_pool_provider", _provider),
            mock.patch.object(database, "open_advisory_lock_connection", _open_lock),
        ):
            for idx in range(total_actions):
                job_id = str(uuid.uuid4())
                await queue.submit(
                    f"proj-{idx}",
                    uuid.uuid4(),
                    job_id,
                    lambda jid=job_id: _make_runner(jid),
                )

            await asyncio.wait_for(all_entered.wait(), timeout=5.0)
            self.assertEqual(pool.in_use, 0)

            async def _http_query() -> None:
                async with pool.acquire() as conn:
                    await conn.execute("SELECT 1")

            await asyncio.wait_for(
                asyncio.gather(*[_http_query() for _ in range(15)]),
                timeout=5.0,
            )

            deadline = asyncio.get_running_loop().time() + 5.0
            while len(completed_jobs) < total_actions:
                if asyncio.get_running_loop().time() > deadline:
                    self.fail(
                        f"only {len(completed_jobs)}/{total_actions} jobs completed"
                    )
                await asyncio.sleep(0.01)

            await queue.shutdown()

        self.assertEqual(len(completed_jobs), total_actions)
        self.assertEqual(registry.owners, {})
        self.assertEqual(len(registry.connections), total_actions)
        self.assertTrue(all(conn.closed for conn in registry.connections))
        self.assertEqual(pool.in_use, 0)

    async def test_concurrent_opaque_migrations_never_hold_pool_across_host_agent(
        self,
    ) -> None:
        pool = FakeBoundedPool(max_size=4)
        registry = FakeLockRegistry()
        user_id = uuid.uuid4()
        total = 10
        refs: list[str] = []
        for idx in range(total):
            project_id = uuid.uuid4()
            tenant_uuid = uuid.uuid4()
            ref = f"{chr(ord('a') + idx) * 20}"
            refs.append(ref)
            pool.projects_by_ref[ref] = {
                "id": project_id,
                "tenant_uuid": tenant_uuid,
                "name": f"proj{idx}",
                "display_name": f"Proj {idx}",
                "owner_id": user_id,
                "public_ref": ref,
                "automatic_key_rotation_enabled": True,
                "automatic_key_rotation_blocked_at": None,
                "automatic_key_rotation_last_error": None,
                "opaque_gateway_ready_at": None,
            }
            pool.migration_states[project_id] = {
                "opaque_keys_prepared_at": None,
                "opaque_keys_activated_at": None,
                "opaque_gateway_cutover_started_at": None,
                "opaque_gateway_ready_at": None,
                "api_keyset_version": 1,
            }

        prepare_entered = 0
        all_prepare_entered = asyncio.Event()
        stage_entered = 0
        all_stage_entered = asyncio.Event()
        recreate_entered = 0
        all_recreate_entered = asyncio.Event()

        async def _open_lock() -> FakeDedicatedLockConn:
            return FakeDedicatedLockConn(registry)

        async def _resolve(*args: object, **kwargs: object) -> dict:
            return {"db_user_id": user_id}

        async def _admin(*args: object, **kwargs: object) -> None:
            return None

        async def _audit(*args: object, **kwargs: object) -> None:
            return None

        async def _prepare_keys(*args: object, **kwargs: object):
            return (
                types.SimpleNamespace(key_id=uuid.uuid4(), token_hint="pub"),
                types.SimpleNamespace(key_id=uuid.uuid4(), token_hint="sec"),
            )

        async def _host(target_pool: FakeBoundedPool, **kwargs: object) -> dict:
            nonlocal prepare_entered, stage_entered, recreate_entered
            self.assertEqual(target_pool.in_use, 0)
            command = kwargs["command"]
            if command == "ensure_opaque_gateway_token":
                prepare_entered += 1
                if prepare_entered == total:
                    all_prepare_entered.set()
                await all_prepare_entered.wait()
            elif command == "stage_opaque_gateway":
                stage_entered += 1
                if stage_entered == total:
                    all_stage_entered.set()
                await all_stage_entered.wait()
            elif command == "recreate_services":
                recreate_entered += 1
                if recreate_entered == total:
                    all_recreate_entered.set()
                await all_recreate_entered.wait()
            # Ensure main HTTP pool remains usable during host-agent waits.
            await target_pool.execute("SELECT 1")
            return {"status": "done"}

        def _read_keys(project_name: str) -> dict[str, str]:
            row = next(
                item
                for item in pool.projects_by_ref.values()
                if item["name"] == project_name
            )
            return {
                "tenant_uuid": str(row["tenant_uuid"]),
                "public_ref": row["public_ref"],
                "gateway_token": "tok",
            }

        with (
            mock.patch.object(database, "open_advisory_lock_connection", _open_lock),
            mock.patch.object(opaque_keys, "resolve_authenticated_user", _resolve),
            mock.patch.object(opaque_keys, "ensure_project_admin_access", _admin),
            mock.patch.object(opaque_keys, "audit_studio_action", _audit),
            mock.patch.object(
                opaque_keys,
                "prepare_project_opaque_key_migration",
                _prepare_keys,
            ),
            mock.patch.object(
                opaque_keys, "validate_prepared_project_opaque_keys", return_value=None
            ),
            mock.patch.object(
                opaque_keys, "activate_prepared_project_opaque_keys", return_value=2
            ),
            mock.patch.object(opaque_keys, "run_host_agent_command", _host),
            mock.patch.object(opaque_keys, "read_project_secret_keys", _read_keys),
        ):
            prepared = await asyncio.wait_for(
                asyncio.gather(
                    *[
                        opaque_keys.prepare_opaque_api_key_migration(
                            ref, object(), pool
                        )
                        for ref in refs
                    ]
                ),
                timeout=5.0,
            )
            self.assertTrue(all(item["status"] == "prepared" for item in prepared))

            for state in pool.migration_states.values():
                state["opaque_keys_prepared_at"] = "2026-01-01"

            cutovers = await asyncio.wait_for(
                asyncio.gather(
                    *[
                        opaque_keys.cutover_opaque_api_key_migration(
                            ref, object(), pool
                        )
                        for ref in refs
                    ]
                ),
                timeout=5.0,
            )
            self.assertTrue(all(item["status"] == "active" for item in cutovers))

        self.assertEqual(registry.owners, {})
        self.assertEqual(len(registry.connections), total * 2)
        self.assertTrue(all(conn.closed for conn in registry.connections))
        self.assertEqual(pool.in_use, 0)

    async def test_same_project_prepare_is_mutually_exclusive_in_process(
        self,
    ) -> None:
        pool = FakeBoundedPool(max_size=4)
        registry = FakeLockRegistry()
        user_id = uuid.uuid4()
        project_id = uuid.uuid4()
        tenant_uuid = uuid.uuid4()
        ref = "z" * 20
        pool.projects_by_ref[ref] = {
            "id": project_id,
            "tenant_uuid": tenant_uuid,
            "name": "single",
            "display_name": "Single",
            "owner_id": user_id,
            "public_ref": ref,
            "automatic_key_rotation_enabled": True,
            "automatic_key_rotation_blocked_at": None,
            "automatic_key_rotation_last_error": None,
            "opaque_gateway_ready_at": None,
        }
        pool.migration_states[project_id] = {
            "opaque_keys_prepared_at": None,
            "opaque_keys_activated_at": None,
            "opaque_gateway_cutover_started_at": None,
            "opaque_gateway_ready_at": None,
            "api_keyset_version": 1,
        }
        entered_host = asyncio.Event()
        release_host = asyncio.Event()

        async def _open_lock() -> FakeDedicatedLockConn:
            return FakeDedicatedLockConn(registry)

        async def _resolve(*args: object, **kwargs: object) -> dict:
            return {"db_user_id": user_id}

        async def _admin(*args: object, **kwargs: object) -> None:
            return None

        async def _audit(*args: object, **kwargs: object) -> None:
            return None

        async def _prepare_keys(*args: object, **kwargs: object):
            return (
                types.SimpleNamespace(key_id=uuid.uuid4(), token_hint="pub"),
                types.SimpleNamespace(key_id=uuid.uuid4(), token_hint="sec"),
            )

        async def _host(*args: object, **kwargs: object) -> dict:
            entered_host.set()
            await release_host.wait()
            return {"status": "done"}

        def _read_keys(project_name: str) -> dict[str, str]:
            return {
                "tenant_uuid": str(tenant_uuid),
                "public_ref": ref,
                "gateway_token": "tok",
            }

        with (
            mock.patch.object(database, "open_advisory_lock_connection", _open_lock),
            mock.patch.object(opaque_keys, "resolve_authenticated_user", _resolve),
            mock.patch.object(opaque_keys, "ensure_project_admin_access", _admin),
            mock.patch.object(opaque_keys, "audit_studio_action", _audit),
            mock.patch.object(
                opaque_keys,
                "prepare_project_opaque_key_migration",
                _prepare_keys,
            ),
            mock.patch.object(opaque_keys, "run_host_agent_command", _host),
            mock.patch.object(opaque_keys, "read_project_secret_keys", _read_keys),
        ):
            first = asyncio.create_task(
                opaque_keys.prepare_opaque_api_key_migration(ref, object(), pool)
            )
            await entered_host.wait()
            with self.assertRaises(HTTPException) as ctx:
                await opaque_keys.prepare_opaque_api_key_migration(
                    ref, object(), pool
                )
            self.assertEqual(ctx.exception.status_code, 409)
            release_host.set()
            body = await first
            self.assertEqual(body["status"], "prepared")

        self.assertEqual(len(registry.connections), 2)
        self.assertIsNot(registry.connections[0], registry.connections[1])
        self.assertEqual(registry.owners, {})

    async def test_duplicate_locks_in_sorted_order_and_unlocks_in_reverse(
        self,
    ) -> None:
        registry = FakeLockRegistry()
        id_high = uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
        id_low = uuid.UUID("11111111-1111-4111-8111-111111111111")
        queue = jobs.ProjectActionQueue()
        ran = asyncio.Event()

        async def _open_lock() -> FakeDedicatedLockConn:
            return FakeDedicatedLockConn(registry)

        async def _runner() -> None:
            ran.set()

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            await queue.submit(
                "clone",
                id_high,
                str(uuid.uuid4()),
                _runner,
                additional_project_ids=(id_low,),
            )
            await asyncio.wait_for(ran.wait(), timeout=2.0)
            await asyncio.sleep(0.02)
            await queue.shutdown()

        self.assertEqual(
            registry.history,
            [
                ("lock", str(id_low)),
                ("lock", str(id_high)),
                ("unlock", str(id_high)),
                ("unlock", str(id_low)),
            ],
        )
        self.assertTrue(registry.connections[0].closed)

    async def test_unlock_error_terminates_dedicated_connection_without_masking(
        self,
    ) -> None:
        registry = FakeLockRegistry()
        conn = FakeDedicatedLockConn(
            registry, unlock_error=RuntimeError("socket broken")
        )

        async def _open_lock() -> FakeDedicatedLockConn:
            return conn

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            with self.assertRaisesRegex(ValueError, "runner boom"):
                async with database.advisory_lock_session(("p1",)):
                    raise ValueError("runner boom")

        self.assertTrue(conn.terminated)
        self.assertEqual(conn.terminate_calls, 1)
        self.assertEqual(conn.close_calls, 0)
        self.assertEqual(registry.owners, {})

    async def test_unlock_returning_false_terminates_dedicated_connection(
        self,
    ) -> None:
        registry = FakeLockRegistry()
        conn = FakeDedicatedLockConn(registry, unlock_result=False)

        async def _open_lock() -> FakeDedicatedLockConn:
            return conn

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            async with database.advisory_lock_session(("p1", "p2")):
                pass

        self.assertTrue(conn.terminated)
        self.assertEqual(conn.close_calls, 0)
        self.assertEqual(registry.owners, {})

    async def test_single_cancel_shields_unlock_and_closes_cleanly(self) -> None:
        registry = FakeLockRegistry()
        conn = FakeDedicatedLockConn(registry)
        entered = asyncio.Event()

        async def _open_lock() -> FakeDedicatedLockConn:
            return conn

        async def _worker() -> None:
            async with database.advisory_lock_session(("p1",)):
                entered.set()
                await asyncio.Event().wait()

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            task = asyncio.create_task(_worker())
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertEqual(registry.history, [("lock", "p1"), ("unlock", "p1")])
        self.assertTrue(conn.closed)
        self.assertFalse(conn.terminated)
        self.assertEqual(registry.owners, {})

    async def test_double_cancel_during_unlock_terminates_connection(
        self,
    ) -> None:
        registry = FakeLockRegistry()
        unlock_started = asyncio.Event()
        unlock_gate = asyncio.Event()
        conn = FakeDedicatedLockConn(
            registry,
            unlock_started=unlock_started,
            on_unlock=unlock_gate,
        )
        entered = asyncio.Event()

        async def _open_lock() -> FakeDedicatedLockConn:
            return conn

        async def _worker() -> None:
            async with database.advisory_lock_session(("p1",)):
                entered.set()
                await asyncio.Event().wait()

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            task = asyncio.create_task(_worker())
            await entered.wait()
            task.cancel()
            await asyncio.wait_for(unlock_started.wait(), timeout=2.0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0)

        self.assertTrue(conn.terminated)
        self.assertEqual(registry.owners, {})

    async def test_cancel_during_lock_acquire_terminates_connection(self) -> None:
        for try_lock in (False, True):
            with self.subTest(try_lock=try_lock):
                registry = FakeLockRegistry()
                lock_started = asyncio.Event()
                lock_gate = asyncio.Event()
                conn = FakeDedicatedLockConn(
                    registry,
                    lock_started=lock_started,
                    on_lock=lock_gate,
                )

                async def _open_lock() -> FakeDedicatedLockConn:
                    return conn

                async def _worker() -> None:
                    async with database.advisory_lock_session(
                        ("p1",), try_lock=try_lock
                    ):
                        self.fail("should have been cancelled during acquire")

                with mock.patch.object(
                    database, "open_advisory_lock_connection", _open_lock
                ):
                    task = asyncio.create_task(_worker())
                    await asyncio.wait_for(lock_started.wait(), timeout=2.0)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task

                self.assertTrue(conn.terminated)
                self.assertEqual(conn.close_calls, 0)
                self.assertEqual(registry.history, [])

    async def test_partial_try_lock_releases_previously_acquired_lock(
        self,
    ) -> None:
        registry = FakeLockRegistry()
        conn = FakeDedicatedLockConn(registry, fail_keys={"k2"})

        async def _open_lock() -> FakeDedicatedLockConn:
            return conn

        with mock.patch.object(
            database, "open_advisory_lock_connection", _open_lock
        ):
            async with database.advisory_lock_session(
                ("k1", "k2"), try_lock=True
            ) as owns:
                self.assertFalse(owns)

        self.assertEqual(registry.history, [("lock", "k1"), ("unlock", "k1")])
        self.assertTrue(conn.closed)
        self.assertEqual(registry.owners, {})

    async def test_initialize_pool_computes_max_size_from_postgres_limits(
        self,
    ) -> None:
        cases = (
            (200, 3, 100, 49),
            (100, 3, -1, 47),
            (4, 0, 4, 1),
        )
        for max_conn, reserved, role_limit, expected in cases:
            with self.subTest(
                max_conn=max_conn, reserved=reserved, role_limit=role_limit
            ):
                fake_probe = mock.AsyncMock()
                fake_probe.fetchrow.return_value = {
                    "max_connections": max_conn,
                    "reserved": reserved,
                    "rolconnlimit": role_limit,
                }
                fake_pool = mock.AsyncMock()
                with (
                    mock.patch.object(database, "_pool", None),
                    mock.patch.object(database, "_dsn", None),
                    mock.patch.object(
                        database.asyncpg,
                        "connect",
                        new_callable=mock.AsyncMock,
                        return_value=fake_probe,
                    ),
                    mock.patch.object(
                        database.asyncpg,
                        "create_pool",
                        new_callable=mock.AsyncMock,
                        return_value=fake_pool,
                    ) as create_pool,
                ):
                    await database.initialize_pool("postgresql://u:p@db/app")
                    create_pool.assert_awaited_once_with(
                        "postgresql://u:p@db/app",
                        min_size=1,
                        max_size=expected,
                    )
                    self.assertEqual(
                        database.get_dsn(), "postgresql://u:p@db/app"
                    )
                    fake_probe.close.assert_awaited_once()
                    await database.close_pool()
                    with self.assertRaises(RuntimeError):
                        database.get_dsn()

    async def test_advisory_lock_session_fails_closed_without_dsn(self) -> None:
        with (
            mock.patch.object(database, "_pool", None),
            mock.patch.object(database, "_dsn", None),
        ):
            with self.assertRaises(RuntimeError):
                async with database.advisory_lock_session(("p1",)):
                    self.fail("must not enter lock session without DSN")


if __name__ == "__main__":
    unittest.main()
