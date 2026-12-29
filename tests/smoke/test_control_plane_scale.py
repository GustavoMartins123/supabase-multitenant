"""Behavioral tests for adaptive pooling, push fairness, spooled HMAC, and coalescing."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import uuid

import asyncpg
from cryptography.fernet import Fernet
from fastapi import HTTPException
import httpx

ROOT = Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ.setdefault("DB_DSN", "postgresql://u:p@127.0.0.1:5432/db")
os.environ.setdefault("META_ADMIN_DSN", "postgresql://u:p@127.0.0.1:5432/postgres")
os.environ.setdefault("PLATFORM_READER_DB_PASSWORD", "reader-test-password-123")
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", Fernet.generate_key().decode())
os.environ.setdefault("PG_META_CRYPTO_KEY", Fernet.generate_key().decode())
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("NGINX_HMAC_SECRET", "n" * 48)
os.environ.setdefault("NGINX_SHARED_TOKEN", "s" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "g" * 64)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "p" * 64)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "a" * 64)
os.environ.setdefault("STUDIO_ANALYTICS_HMAC_SECRET", "l" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "lf-test-token")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "h" * 64)
os.environ.setdefault("PUSH_API_URL", "https://push.test/api/internal/push")
os.environ.setdefault("INTERNAL_HMAC_SECRET", "i" * 64)

from app import directory_service  # noqa: E402
from app import edge_functions  # noqa: E402
from app import internal_service_auth as isa  # noqa: E402
from app import main as api_main  # noqa: E402
from app import push_worker  # noqa: E402
from app import runtime_config  # noqa: E402
from app.directory_transport import DirectoryUnavailable  # noqa: E402
from app.internal_hmac import build_internal_hmac_headers  # noqa: E402
from app.routers import jobs_api  # noqa: E402
from app.routers import platform_auth  # noqa: E402
from app.routers import studio_edge_functions  # noqa: E402
from app.tenant_pools import TenantPoolManager  # noqa: E402


class FakePool:
    def __init__(self, label: str, **kwargs):
        self.label = label
        self.kwargs = kwargs
        self.closed = False
        self.terminated = False
        self.acquired = 0

    async def acquire(self, timeout=None):
        self.acquired += 1
        return SimpleNamespace(label=self.label, closed=False)

    async def release(self, _conn, timeout=None):
        self.acquired -= 1

    async def close(self):
        self.closed = True

    def terminate(self):
        self.terminated = True
        self.closed = True


class ReaderPoolManagerScaleTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_expiry_rotation_invalidation_and_pressure_eviction(self) -> None:
        created: list[FakePool] = []
        fail_once = {"active": False}

        async def factory(*args, **kwargs):
            if fail_once["active"]:
                fail_once["active"] = False
                raise asyncpg.TooManyConnectionsError("too many clients")
            pool = FakePool(f"{kwargs.get('database')}:{kwargs.get('password')}", **kwargs)
            created.append(pool)
            return pool

        manager = api_main._ReaderPoolManager(idle_seconds=60.0, factory=factory)
        self.addAsyncCleanup(manager.close)

        async with manager.connection_for_params(
            database="_supabase_alpha", host="db", port=5432, user="platform_reader", password="p1"
        ):
            pass
        async with manager.connection_for_params(
            database="_supabase_alpha", host="db", port=5432, user="platform_reader", password="p1"
        ):
            pass
        self.assertEqual(len(created), 1)

        # Password rotation replaces idle pool immediately.
        async with manager.connection_for_params(
            database="_supabase_alpha", host="db", port=5432, user="platform_reader", password="p2"
        ):
            pass
        self.assertEqual(len(created), 2)
        self.assertTrue(created[0].closed)
        self.assertFalse(created[1].closed)

        # Real PG connection pressure evicts idle LRU pool and retries seamlessly.
        fail_once["active"] = True
        async with manager.connection_for_params(
            database="_supabase_beta", host="db", port=5432, user="platform_reader", password="p2"
        ):
            pass
        self.assertTrue(created[1].closed)
        self.assertEqual(len(created), 3)

        # Invalidation while in use closes deterministically on lease release.
        active_entered = asyncio.Event()
        release_active = asyncio.Event()

        async def holder():
            async with manager.connection_for_params(
                database="_supabase_beta", host="db", port=5432, user="platform_reader", password="p2"
            ):
                active_entered.set()
                await release_active.wait()

        task = asyncio.create_task(holder())
        await asyncio.wait_for(active_entered.wait(), timeout=2.0)
        removed = await manager.invalidate("_supabase_beta")
        self.assertEqual(removed, 1)
        self.assertFalse(created[2].closed)
        release_active.set()
        await asyncio.wait_for(task, timeout=2.0)
        self.assertTrue(created[2].closed)

        # Idle expiry sweeps stale entries on next release/reserve.
        async with manager.connection_for_params(
            database="_supabase_gamma", host="db", port=5432, user="platform_reader", password="p3"
        ):
            pass
        gamma_key = ("_supabase_gamma", "db", 5432, "platform_reader")
        manager._entries[gamma_key].touched -= 120.0
        async with manager.connection_for_params(
            database="_supabase_delta", host="db", port=5432, user="platform_reader", password="p4"
        ):
            pass
        self.assertTrue(created[3].closed)
        self.assertNotIn(gamma_key, manager._entries)

        await manager.close()
        self.assertTrue(all(pool.closed for pool in created))
        with self.assertRaises(HTTPException) as ctx:
            async with manager.connection_for_params(
                database="_supabase_after", host="db", port=5432, user="platform_reader", password="p5"
            ):
                pass
        self.assertEqual(ctx.exception.status_code, 503)

    async def test_cancel_while_closing_expired_pool_releases_entry_users(self) -> None:
        close_started = asyncio.Event()
        release_close = asyncio.Event()

        class SlowClosePool(FakePool):
            async def close(self):
                close_started.set()
                await release_close.wait()
                self.closed = True

        async def factory(*args, **kwargs):
            return SlowClosePool(str(kwargs.get("database")), **kwargs)

        manager = api_main._ReaderPoolManager(idle_seconds=60.0, factory=factory)
        self.addAsyncCleanup(manager.close)

        key = ("_supabase_cancel", "db", 5432, "platform_reader")
        async with manager.connection_for_params(
            database="_supabase_cancel", host="db", port=5432, user="platform_reader", password="p1"
        ):
            pass
        manager._entries[key].touched -= 120.0

        async def reopen():
            async with manager.connection_for_params(
                database="_supabase_cancel", host="db", port=5432, user="platform_reader", password="p1"
            ):
                pass

        task = asyncio.create_task(reopen())
        await asyncio.wait_for(close_started.wait(), timeout=2.0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        release_close.set()
        self.assertEqual(manager._entries[key].users, 0)

        # Follow-up invalidation must close and drop the entry immediately since users == 0.
        self.assertEqual(await manager.invalidate("_supabase_cancel"), 1)
        self.assertNotIn(key, manager._entries)

    async def test_ensure_pool_terminates_when_cancelled_during_shutdown_close(self) -> None:
        close_started = asyncio.Event()
        terminated = {"value": False}

        class SlowShutdownPool(FakePool):
            async def close(self):
                close_started.set()
                await asyncio.sleep(10.0)

            def terminate(self):
                terminated["value"] = True
                self.closed = True

        async def factory(*args, **kwargs):
            return SlowShutdownPool(str(kwargs.get("database")), **kwargs)

        manager = api_main._ReaderPoolManager(idle_seconds=60.0, factory=factory)
        key = ("_supabase_shut", "db", 5432, "platform_reader")
        entry = api_main._ReaderPoolEntry(password="p1", users=1)
        manager._entries[key] = entry
        manager._closed = True

        task = asyncio.create_task(manager._ensure_pool(key, entry))
        await asyncio.wait_for(close_started.wait(), timeout=2.0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(terminated["value"])


class TenantPoolManagerAdaptiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_serves_over_twenty_concurrent_active_tenants_without_fixed_cap(self) -> None:
        created: list[FakePool] = []

        async def factory(dsn, **kwargs):
            pool = FakePool(dsn, **kwargs)
            created.append(pool)
            return pool

        manager = TenantPoolManager(factory=factory)
        self.assertIsNone(manager.max_tenants)
        self.addAsyncCleanup(manager.close)

        gate = asyncio.Event()
        entered = 0
        all_entered = asyncio.Event()
        tenant_count = 24

        async def hold_tenant(idx: int):
            nonlocal entered
            dsns = {"reader": f"postgres://r/t{idx}", "admin": f"postgres://a/t{idx}"}
            async with manager.connection(uuid.uuid4(), dsns, "reader"):
                entered += 1
                if entered == tenant_count:
                    all_entered.set()
                await gate.wait()

        tasks = [asyncio.create_task(hold_tenant(i)) for i in range(tenant_count)]
        await asyncio.wait_for(all_entered.wait(), timeout=2.0)
        self.assertEqual(len(created), tenant_count)
        gate.set()
        await asyncio.gather(*tasks)

    async def test_pressure_eviction_and_explicit_invalidate(self) -> None:
        created: list[FakePool] = []
        pressure = {"emfile": False}

        async def factory(dsn, **kwargs):
            if pressure["emfile"]:
                pressure["emfile"] = False
                raise OSError(errno.EMFILE, "too many open files")
            pool = FakePool(dsn, **kwargs)
            created.append(pool)
            return pool

        manager = TenantPoolManager(factory=factory)
        self.addAsyncCleanup(manager.close)
        tid_a = uuid.uuid4()
        tid_b = uuid.uuid4()
        dsns_a = {"reader": "postgres://r/a", "admin": "postgres://a/a"}
        dsns_b = {"reader": "postgres://r/b", "admin": "postgres://a/b"}

        async with manager.connection(tid_a, dsns_a, "reader"):
            pass
        pressure["emfile"] = True
        async with manager.connection(tid_b, dsns_b, "reader"):
            pass
        self.assertTrue(created[0].closed)
        self.assertFalse(created[1].closed)

        entered = asyncio.Event()
        release = asyncio.Event()

        async def hold_b():
            async with manager.connection(tid_b, dsns_b, "reader"):
                entered.set()
                await release.wait()

        task = asyncio.create_task(hold_b())
        await asyncio.wait_for(entered.wait(), timeout=2.0)
        self.assertTrue(await manager.invalidate(tid_b))
        self.assertFalse(created[1].closed)
        release.set()
        await asyncio.wait_for(task, timeout=2.0)
        self.assertTrue(created[1].closed)


class PushWorkerStarvationTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_tenants_release_slots_and_do_not_starve_forty_five_tenants(self) -> None:
        active_connections = 0
        max_seen_connections = 0
        claimed_tenants: list[str] = []
        tenant_44_processed = asyncio.Event()
        wakeups = {f"_supabase_tenant_{i:02d}": asyncio.Event() for i in range(45)}

        class DummyConn:
            def __init__(self, db_name: str):
                self.db_name = db_name
                self._closed = False

            def is_closed(self):
                return self._closed

            async def close(self, timeout=None):
                nonlocal active_connections
                if not self._closed:
                    self._closed = True
                    active_connections -= 1

            def terminate(self):
                nonlocal active_connections
                if not self._closed:
                    self._closed = True
                    active_connections -= 1

        async def fake_connect(dsn, **_kwargs):
            nonlocal active_connections, max_seen_connections
            db_name = dsn.rsplit("/", 1)[-1]
            active_connections += 1
            max_seen_connections = max(max_seen_connections, active_connections)
            await asyncio.sleep(0.001)
            return DummyConn(db_name)

        pending_once = {"_supabase_tenant_44": True}

        async def fake_claim(conn):
            if pending_once.get(conn.db_name):
                pending_once[conn.db_name] = False
                return [{"id": uuid.uuid4(), "user_id": uuid.uuid4(), "body": "hi", "attempts": 1, "claim_id": uuid.uuid4()}]
            return []

        async def fake_process(conn, project_name, row, client, http_slots):
            claimed_tenants.append(project_name)
            tenant_44_processed.set()

        slots = asyncio.Semaphore(4)
        tasks = []
        with (
            patch.object(push_worker.asyncpg, "connect", fake_connect),
            patch.object(push_worker, "validate_notification_schema", new=AsyncMock(return_value=None)),
            patch.object(push_worker, "claim_notifications", fake_claim),
            patch.object(push_worker, "process_notification", fake_process),
            patch.object(push_worker, "next_wakeup", new=AsyncMock(return_value=30.0)),
            patch.object(push_worker, "PUSH_TENANT_SESSION_SECONDS", 300.0),
        ):
            for db_name, event in wakeups.items():
                tasks.append(
                    asyncio.create_task(
                        push_worker.poll_tenant(db_name, slots, client=object(), wakeup=event)
                    )
                )
            await asyncio.wait_for(tenant_44_processed.wait(), timeout=2.0)
            await asyncio.sleep(0.05)
            # Every idle tenant must have released both its slot and DB connection.
            self.assertEqual(active_connections, 0)
            self.assertLessEqual(max_seen_connections, 4)
            self.assertEqual(claimed_tenants, ["tenant_44"])
            # Waking tenant_44 externally triggers an immediate re-check without waiting 30s.
            pending_once["_supabase_tenant_44"] = True
            tenant_44_processed.clear()
            wakeups["_supabase_tenant_44"].set()
            await asyncio.wait_for(tenant_44_processed.wait(), timeout=1.0)
            self.assertEqual(len(claimed_tenants), 2)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class InternalServiceAuthSpoolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory(prefix="hmac-spool-")
        self.store_path = Path(self.tmpdir.name) / "nonces.zst"
        self.patcher = patch.object(runtime_config, "INTERNAL_HMAC_NONCE_STORE_PATH", str(self.store_path))
        self.patcher.start()
        await isa.close_internal_nonce_client()

    async def asyncTearDown(self) -> None:
        await isa.close_internal_nonce_client()
        self.patcher.stop()
        self.tmpdir.cleanup()

    def _scope(self, path: str, headers: dict[str, str]) -> dict:
        return {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("latin-1"),
            "query_string": b"",
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        }

    async def test_spools_large_body_verifies_hmac_replays_chunks_and_cleans_up(self) -> None:
        payload = (b"chunk-data-0123456789abcdef-" * 4000)
        self.assertGreater(len(payload), 100_000)
        headers = build_internal_hmac_headers(
            runtime_config.STUDIO_GATEWAY_HMAC_SECRET,
            "POST",
            "http://projects-api:8000/upload",
            payload,
            service="studio-nginx",
            nonce=secrets.token_hex(16),
        )
        received_chunks: list[bytes] = []
        opened_spools: list = []
        real_spool_cls = tempfile.SpooledTemporaryFile

        def tracked_spool(*args, **kwargs):
            handle = real_spool_cls(*args, **kwargs)
            opened_spools.append(handle)
            return handle

        async def echo_app(_scope, receive, send):
            more = True
            while more:
                msg = await receive()
                if msg["body"]:
                    received_chunks.append(msg["body"])
                more = bool(msg.get("more_body", False))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b'{"ok":true}', "more_body": False})

        middleware = isa.InternalServiceAuthenticationMiddleware(
            echo_app,
            spool_max_memory_bytes=4096,
            replay_chunk_bytes=8192,
        )
        chunk_size = 7000
        parts = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]
        idx = 0

        async def receive():
            nonlocal idx
            if idx < len(parts):
                data = parts[idx]
                idx += 1
                return {"type": "http.request", "body": data, "more_body": idx < len(parts)}
            return {"type": "http.disconnect"}

        status_code = 0

        async def send(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]

        with patch.object(isa.tempfile, "SpooledTemporaryFile", tracked_spool):
            await middleware(self._scope("/upload", headers), receive, send)

        self.assertEqual(status_code, 200)
        self.assertGreater(len(received_chunks), 1)
        self.assertEqual(b"".join(received_chunks), payload)
        self.assertEqual(len(opened_spools), 1)
        self.assertTrue(opened_spools[0].closed)

        # Tampered body fails with 403 and still closes the spool.
        tampered = bytearray(payload)
        tampered[len(tampered) // 2] ^= 0xFF
        tampered_headers = build_internal_hmac_headers(
            runtime_config.STUDIO_GATEWAY_HMAC_SECRET,
            "POST",
            "http://projects-api:8000/upload",
            payload,
            service="studio-nginx",
            nonce=secrets.token_hex(16),
        )
        sent = False

        async def bad_receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(tampered), "more_body": False}
            return {"type": "http.disconnect"}

        bad_status = 0

        async def bad_send(message):
            nonlocal bad_status
            if message["type"] == "http.response.start":
                bad_status = message["status"]

        with patch.object(isa.tempfile, "SpooledTemporaryFile", tracked_spool):
            await middleware(self._scope("/upload", tampered_headers), bad_receive, bad_send)

        self.assertEqual(bad_status, 403)
        self.assertEqual(len(opened_spools), 2)
        self.assertTrue(opened_spools[1].closed)


class DirectoryAndWatchCoalescingTests(unittest.IsolatedAsyncioTestCase):
    def _snapshot(self, seq: int, rev: str) -> dict:
        return {"sequence": seq, "revision": rev, "users": []}

    async def test_concurrent_confirm_directory_coalesces_and_sequential_revalidates(self) -> None:
        calls = 0
        rev_a = "a" * 64
        rev_b = "b" * 64
        current = {"seq": 1, "rev": rev_a}
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_read(*_args):
            nonlocal calls
            calls += 1
            seq = current["seq"]
            rev = current["rev"]
            started.set()
            await release.wait()
            return self._snapshot(seq, rev)

        class DummyAcquire:
            async def __aenter__(self):
                return SimpleNamespace(
                    fetchrow=AsyncMock(return_value={"sequence": current["seq"], "revision": current["rev"]}),
                    transaction=lambda: asynccontextmanager(lambda: _empty_async())(),
                )

            async def __aexit__(self, *_exc):
                return False

        async def _empty_async():
            yield

        class DummyPool:
            def acquire(self):
                return DummyAcquire()

        pool = DummyPool()
        with patch.object(directory_service, "read_directory", fake_read):
            tasks = [asyncio.create_task(directory_service.confirm_directory(pool)) for _ in range(25)]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0.01)
            release.set()
            results = await asyncio.gather(*tasks)

        self.assertEqual(calls, 1)
        self.assertTrue(all(item.revision == rev_a for item in results))

        # Subsequent call after completion must fetch fresh state (immediate revocation).
        current.update({"seq": 2, "rev": rev_b})
        with patch.object(directory_service, "read_directory", fake_read):
            fresh = await directory_service.confirm_directory(pool)
        self.assertEqual(calls, 2)
        self.assertEqual(fresh.revision, rev_b)

    async def test_follower_with_newer_expected_revision_retries_once(self) -> None:
        rev_old = "1" * 64
        rev_new = "2" * 64
        responses = [self._snapshot(1, rev_old), self._snapshot(2, rev_new)]
        call_index = 0
        first_started = asyncio.Event()
        release_first = asyncio.Event()

        async def fake_read(*_args):
            nonlocal call_index
            idx = call_index
            call_index += 1
            if idx == 0:
                first_started.set()
                await release_first.wait()
            return responses[idx]

        class DummyConn:
            async def fetchrow(self, _sql):
                return {"sequence": 2, "revision": rev_new} if call_index > 1 else {"sequence": 1, "revision": rev_old}

            @asynccontextmanager
            async def transaction(self):
                yield

        class DummyPool:
            @asynccontextmanager
            async def acquire(self):
                yield DummyConn()

        pool = DummyPool()
        with patch.object(directory_service, "read_directory", fake_read):
            leader = asyncio.create_task(directory_service.confirm_directory(pool, expected_revision=rev_old))
            await asyncio.wait_for(first_started.wait(), timeout=2.0)
            follower = asyncio.create_task(directory_service.confirm_directory(pool, expected_revision=rev_new))
            await asyncio.sleep(0.01)
            release_first.set()
            res_leader, res_follower = await asyncio.gather(leader, follower)

        self.assertEqual(call_index, 2)
        self.assertEqual(res_leader.revision, rev_old)
        self.assertEqual(res_follower.revision, rev_new)

    async def test_directory_outage_fails_closed_for_all_waiters(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_read(*_args):
            started.set()
            await release.wait()
            raise DirectoryUnavailable("studio down")

        pool = object()
        with patch.object(directory_service, "read_directory", fake_read):
            tasks = [asyncio.create_task(directory_service.confirm_directory(pool)) for _ in range(5)]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0.01)
            release.set()
            results = await asyncio.gather(*tasks, return_exceptions=True)

        self.assertTrue(all(isinstance(err, HTTPException) and err.status_code == 503 for err in results))

    async def test_watch_jobs_coalesces_concurrent_same_version_lookups(self) -> None:
        resolve_calls = 0
        snapshot_calls = 0
        user_id = uuid.uuid4()
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_resolve(_pool, _sid, _claims):
            nonlocal resolve_calls
            resolve_calls += 1
            started.set()
            await release.wait()
            return {"db_user_id": user_id, "is_global_admin": False}

        async def fake_snapshot(_pool, _user, _ids):
            nonlocal snapshot_calls
            snapshot_calls += 1
            await asyncio.sleep(0.02)
            return {"items": [], "cursor": "c" * 64}

        class FakeResponse:
            def __init__(self):
                self.headers = {}

        class FakeHub:
            version = 7

            def ensure_ready(self):
                return None

            async def wait(self, _v, _t):
                return None

        pool = object()
        with (
            patch.object(jobs_api, "job_change_hub", FakeHub()),
            patch.object(jobs_api, "resolve_user_claims_from_hmac_token", return_value=(user_id, {"directory_revision": "r" * 64, "login_session": "s"})),
            patch.object(jobs_api, "resolve_current_user", fake_resolve),
            patch.object(jobs_api, "job_snapshot", fake_snapshot),
        ):
            tasks = [
                asyncio.create_task(
                    jobs_api.watch_jobs(SimpleNamespace(), FakeResponse(), cursor=None, job_id=[], pool=pool)
                )
                for _ in range(10)
            ]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.sleep(0.01)
            release.set()
            results = await asyncio.gather(*tasks)

        self.assertEqual(resolve_calls, 1)
        self.assertEqual(snapshot_calls, 1)
        self.assertTrue(all(item["cursor"] == "c" * 64 for item in results))


class PlatformAuthReuseTests(unittest.IsolatedAsyncioTestCase):
    async def test_proxy_reuses_shared_client_and_streams_and_users_list_uses_reader_pool(self) -> None:
        captured_requests: list[tuple[str, bytes]] = []

        class ChunkedStream(httpx.AsyncByteStream):
            def __init__(self, chunks: list[bytes]):
                self._chunks = chunks

            async def __aiter__(self):
                for chunk in self._chunks:
                    yield chunk

            async def aclose(self) -> None:
                return None

        async def handler(request: httpx.Request) -> httpx.Response:
            body = await request.aread()
            captured_requests.append((str(request.url), body))
            return httpx.Response(
                200,
                stream=ChunkedStream([b'{"ok":', b"true}"]),
                headers={"content-type": "application/json"},
            )

        transport = httpx.MockTransport(handler)
        shared_client = httpx.AsyncClient(transport=transport)
        loop = asyncio.get_running_loop()
        platform_auth._gotrue_clients[loop] = shared_client

        class FakeRequest:
            method = "POST"
            state = SimpleNamespace(internal_service="studio-nginx")
            query_params = SimpleNamespace(multi_items=lambda: [])
            headers = {"content-type": "application/json"}

            async def stream(self):
                yield b'{"email":'
                yield b'"a@b.test"}'

        class FakePool:
            @asynccontextmanager
            async def acquire(self):
                yield object()

        try:
            with (
                patch.object(platform_auth, "resolve_authenticated_user", new=AsyncMock(return_value={"db_user_id": uuid.uuid4(), "is_global_admin": True})),
                patch.object(platform_auth, "get_public_project_row", new=AsyncMock(return_value={"id": uuid.uuid4(), "name": "demo"})),
                patch.object(platform_auth, "ensure_project_member_access", new=AsyncMock(return_value=None)),
                patch.object(platform_auth, "_project_service_key", return_value="svc-key"),
            ):
                for _ in range(2):
                    resp = await platform_auth.proxy_project_auth_admin(
                        "abcdefghijklmnopqrst",
                        "auth/v1/admin/users",
                        FakeRequest(),
                        pool=FakePool(),
                    )
                    chunks = [chunk async for chunk in resp.body_iterator]
                    self.assertEqual(b"".join(chunks), b'{"ok":true}')
            self.assertEqual(len(captured_requests), 2)
            self.assertEqual(captured_requests[0][1], b'{"email":"a@b.test"}')
            self.assertIs(platform_auth._gotrue_clients.get(loop), shared_client)
        finally:
            await platform_auth.close_platform_auth_http_clients()
        self.assertTrue(shared_client.is_closed)

        # list_project_auth_users must use _reader_pools.connection_for_params instead of asyncpg.connect.
        used_params: list[dict] = []

        @asynccontextmanager
        async def fake_conn_for_params(**kwargs):
            used_params.append(kwargs)
            yield SimpleNamespace(
                fetchval=AsyncMock(return_value=0),
                fetch=AsyncMock(return_value=[]),
            )

        with (
            patch.object(platform_auth, "resolve_authenticated_user", new=AsyncMock(return_value={"db_user_id": uuid.uuid4(), "is_global_admin": True})),
            patch.object(platform_auth, "get_public_project_row", new=AsyncMock(return_value={"id": uuid.uuid4(), "name": "demo"})),
            patch.object(platform_auth, "ensure_project_member_access", new=AsyncMock(return_value=None)),
            patch.object(api_main._reader_pools, "connection_for_params", fake_conn_for_params),
            patch.object(platform_auth.asyncpg, "connect", side_effect=AssertionError("raw connect forbidden")),
        ):
            response = await platform_auth.list_project_auth_users(
                "abcdefghijklmnopqrst",
                SimpleNamespace(state=SimpleNamespace(internal_service="studio-nginx")),
                pool=FakePool(),
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(used_params[0]["database"], "_supabase_demo")
        self.assertEqual(used_params[0]["user"], "platform_reader")


class EdgeFunctionsScaleAndLockTests(unittest.IsolatedAsyncioTestCase):
    async def test_configuration_lock_waited_flag_and_cancel_safe_flock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ef-lock-") as tmp:
            root = Path(tmp)
            async with edge_functions.configuration_lock(root, "alpha") as waited_first:
                self.assertFalse(waited_first)

            # In-process contention marks waited=True without polling.
            entered = asyncio.Event()
            release = asyncio.Event()
            second_waited: list[bool] = []

            async def first_holder():
                async with edge_functions.configuration_lock(root, "alpha") as waited:
                    self.assertFalse(waited)
                    entered.set()
                    await release.wait()

            async def second_waiter():
                async with edge_functions.configuration_lock(root, "alpha") as waited:
                    second_waited.append(waited)

            t1 = asyncio.create_task(first_holder())
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            t2 = asyncio.create_task(second_waiter())
            await asyncio.sleep(0.01)
            release.set()
            await asyncio.gather(t1, t2)
            self.assertEqual(second_waited, [True])

            # Caller queuing behind an already-woken waiter must still report waited=True.
            order: list[str] = []
            waited_by_actor: dict[str, bool] = {}
            locked_seen_by_actor: dict[str, bool] = {}
            a_entered = asyncio.Event()
            a_release = asyncio.Event()
            b_release = asyncio.Event()
            c_trigger = asyncio.Event()

            async def actor(
                label: str,
                *,
                wait_before: asyncio.Event | None = None,
                hold: asyncio.Event | None = None,
                on_enter: asyncio.Event | None = None,
            ):
                if wait_before is not None:
                    await wait_before.wait()
                slot_key = (str(root / ".functions-locks"), "alpha")
                slot = edge_functions._project_lock_entries.get(asyncio.get_running_loop(), {}).get(slot_key)
                if slot is not None:
                    locked_seen_by_actor[label] = slot[0].locked()
                async with edge_functions.configuration_lock(root, "alpha") as waited:
                    waited_by_actor[label] = waited
                    order.append(f"{label}_enter")
                    if on_enter is not None:
                        on_enter.set()
                    if hold is not None:
                        await hold.wait()
                    order.append(f"{label}_exit")

            task_a = asyncio.create_task(actor("A", hold=a_release, on_enter=a_entered))
            await asyncio.wait_for(a_entered.wait(), timeout=2.0)
            task_b = asyncio.create_task(actor("B", hold=b_release))
            task_c = asyncio.create_task(actor("C", wait_before=c_trigger))
            await asyncio.sleep(0.01)
            # Wake B and C in the same event-loop turn so C runs while lock.locked() is False.
            a_release.set()
            c_trigger.set()
            await asyncio.sleep(0.01)
            b_release.set()
            await asyncio.gather(task_a, task_b, task_c)
            self.assertEqual(order, ["A_enter", "A_exit", "B_enter", "B_exit", "C_enter", "C_exit"])
            self.assertEqual(waited_by_actor, {"A": False, "B": True, "C": True})
            self.assertFalse(locked_seen_by_actor["C"])

            # Cross-process LOCK_EX contention: cancelling waiter must not fail or leak fds.
            locks_dir = root / ".functions-locks"
            locks_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            tenant_lock = locks_dir / "alpha"
            holder_code = (
                "import fcntl, os, sys, time\n"
                f"fd = os.open({str(tenant_lock)!r}, os.O_CREAT | os.O_RDWR, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "print('locked', flush=True)\n"
                "sys.stdin.readline()\n"
                "os.close(fd)\n"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", holder_code],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdout.readline().strip() == "locked"
                waiter = asyncio.create_task(self._enter_lock(root, "alpha"))
                await asyncio.sleep(0.05)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                # Releasing the external holder lets subsequent acquisition succeed cleanly.
                proc.stdin.write("\n")
                proc.stdin.flush()
                proc.wait(timeout=5)
                async with edge_functions.configuration_lock(root, "alpha") as waited_after:
                    self.assertFalse(waited_after)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdin is not None:
                    proc.stdin.close()
                if proc.stdout is not None:
                    proc.stdout.close()

    async def _enter_lock(self, root: Path, name: str) -> None:
        async with edge_functions.configuration_lock(root, name):
            pass

    async def test_management_context_skips_duplicate_confirm_when_lock_did_not_wait(self) -> None:
        user_id = uuid.uuid4()
        project = {"id": uuid.uuid4(), "name": "demo", "tenant_uuid": uuid.uuid4()}
        user = {"db_user_id": user_id, "username": "u", "display_name": "U", "groups": ["active"], "is_global_admin": False}
        user_row = {"id": user_id, "authelia_username": "u", "display_name": "U", "is_active": True, "groups": ["active"]}
        confirm_calls = 0

        async def fake_confirm(*_args, **_kwargs):
            nonlocal confirm_calls
            confirm_calls += 1
            return SimpleNamespace(revision="rev-1")

        @asynccontextmanager
        async def lock_no_wait(_root, _name):
            yield False

        @asynccontextmanager
        async def lock_waited(_root, _name):
            yield True

        class DummyPool:
            @asynccontextmanager
            async def acquire(self):
                yield SimpleNamespace(fetchrow=AsyncMock(return_value=user_row))

        request = SimpleNamespace(state=SimpleNamespace(internal_service="studio-nginx"), query_params={})
        with (
            patch.object(studio_edge_functions, "resolve_authenticated_user", new=AsyncMock(return_value=user)),
            patch.object(studio_edge_functions, "get_public_project_row", new=AsyncMock(return_value=project)),
            patch.object(studio_edge_functions, "ensure_project_member_access", new=AsyncMock(return_value=None)),
            patch.object(studio_edge_functions, "resolve_user_claims_from_hmac_token", return_value=(user_id, {"directory_revision": "rev-1"})),
            patch.object(studio_edge_functions, "confirm_directory", fake_confirm),
            patch.object(studio_edge_functions, "configuration", new=AsyncMock(return_value={"enabled": True, "network_allowlist": []})),
        ):
            with patch.object(studio_edge_functions.edge_functions, "configuration_lock", lock_no_wait):
                async with studio_edge_functions.management_context("abcdefghijklmnopqrst", request, None, DummyPool()):
                    pass
            self.assertEqual(confirm_calls, 0)

            with patch.object(studio_edge_functions.edge_functions, "configuration_lock", lock_waited):
                async with studio_edge_functions.management_context("abcdefghijklmnopqrst", request, None, DummyPool()):
                    pass
            self.assertEqual(confirm_calls, 1)

    async def test_download_releases_db_before_threaded_zip_build(self) -> None:
        in_context = {"value": False}
        zip_saw_context: list[bool] = []
        zip_thread_ids: list[int] = []
        event_loop_tid = threading.get_ident()

        @asynccontextmanager
        async def fake_mgmt(*_args, **_kwargs):
            in_context["value"] = True
            try:
                yield object(), {"id": uuid.uuid4(), "name": "demo", "tenant_uuid": uuid.uuid4()}, uuid.uuid4(), {"enabled": True}
            finally:
                in_context["value"] = False

        def fake_zip(slug, rev, files, *, verify_jwt):
            zip_saw_context.append(in_context["value"])
            zip_thread_ids.append(threading.get_ident())
            return b"PK\x03\x04fake"

        with (
            patch.object(studio_edge_functions, "management_context", fake_mgmt),
            patch.object(studio_edge_functions, "load_function_configs", new=AsyncMock(return_value={"hello": True})),
            patch.object(studio_edge_functions, "load", return_value={"functions": {}}),
            patch.object(studio_edge_functions, "_resolve_revision_snapshot", return_value=("a" * 64, [{"name": "index.ts", "content": "x"}])),
            patch.object(studio_edge_functions, "_build_function_bundle_zip", fake_zip),
        ):
            resp = await studio_edge_functions.function_download(
                "abcdefghijklmnopqrst",
                "hello",
                SimpleNamespace(query_params={}),
                SimpleNamespace(headers={}),
                pool=object(),
            )
        self.assertEqual(resp.body, b"PK\x03\x04fake")
        self.assertEqual(zip_saw_context, [False])
        self.assertNotEqual(zip_thread_ids[0], event_loop_tid)

    async def test_schedule_scan_uses_advisory_lock_releases_pool_during_disk_and_claims_all_due(self) -> None:
        pool_held = {"value": False}
        disk_saw_pool: list[bool] = []
        lock_used: list[tuple] = []
        now = datetime.now(timezone.utc)
        rows = [
            {
                "id": uuid.uuid4(),
                "project_id": uuid.uuid4(),
                "function_name": f"fn_{i}",
                "cron": "* * * * *",
                "method": "POST",
                "path": "",
                "headers_json": "{}",
                "body": "",
                "auth_mode": "service_role",
                "project_name": f"proj_{i}",
                "public_ref": chr(ord("a") + i) * 20,
                "tenant_uuid": uuid.uuid4(),
            }
            for i in range(20)
        ]

        @asynccontextmanager
        async def fake_lock(keys, *, try_lock=False):
            lock_used.append((keys, try_lock))
            yield True

        class FakeConn:
            async def fetch(self, sql, *_args):
                self.last_sql = sql
                return rows if "FROM project_edge_function_schedules" in sql else []

            async def execute(self, *_args):
                return None

        class FakePool:
            @asynccontextmanager
            async def acquire(self):
                pool_held["value"] = True
                try:
                    yield FakeConn()
                finally:
                    pool_held["value"] = False

        def fake_read_rev(_project, _slug):
            disk_saw_pool.append(pool_held["value"])
            return "a" * 64

        def fake_creds(_project):
            disk_saw_pool.append(pool_held["value"])
            return {"jwt_secret": "j", "anon_key": "a", "service_role_key": "s"}

        with (
            patch.object(studio_edge_functions, "advisory_lock_session", fake_lock),
            patch.object(studio_edge_functions, "configuration", new=AsyncMock(return_value={"enabled": True, "network_allowlist": []})),
            patch.object(studio_edge_functions, "_read_published_revision_sync", fake_read_rev),
            patch.object(studio_edge_functions.store, "next_cron_run", return_value=now + timedelta(minutes=1)),
            patch.object(studio_edge_functions, "canonical_projection_credentials", fake_creds),
            patch.object(studio_edge_functions, "internal_keys", new=AsyncMock(return_value={"publishable": "a", "secret": "s"})),
            patch.object(studio_edge_functions, "load_project_secrets", new=AsyncMock(return_value={})),
            patch.object(studio_edge_functions, "load_project_quotas", new=AsyncMock(return_value=({"worker_timeout_ms": 60000}, {}))),
            patch.object(studio_edge_functions, "_execute_function_http", new=AsyncMock(return_value=(200, {}, "{}", False, 5, "req", None))),
        ):
            count = await studio_edge_functions.scan_edge_function_schedules(FakePool(), now=now)

        self.assertEqual(lock_used, [((studio_edge_functions._SCHEDULE_LOCK_NAME,), True)])
        self.assertEqual(count, 20)
        self.assertTrue(disk_saw_pool)
        self.assertTrue(all(held is False for held in disk_saw_pool))


if __name__ == "__main__":
    unittest.main()
