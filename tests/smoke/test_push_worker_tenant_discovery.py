from __future__ import annotations

import asyncio
import importlib
import os
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "servidor/api-internal"))
with patch.dict(
    os.environ,
    {
        "DB_DSN": "postgres://test@localhost/postgres",
        "PUSH_API_URL": "https://push.test/api/internal/push",
        "INTERNAL_HMAC_SECRET": "internal-test-secret",
        "PUSH_CA_FILE": "",
        "PUSH_VERIFY_TLS": "true",
    },
):
    worker = importlib.import_module("app.push_worker")


class FakeDiscoveryConnection:
    def __init__(self, has_projects_table: bool) -> None:
        self.has_projects_table = has_projects_table
        self.queries: list[str] = []

    async def fetchval(self, sql):
        self.queries.append(sql)
        return self.has_projects_table

    async def fetch(self, sql):
        self.queries.append(sql)
        return [{"datname": "_supabase_alpha"}, {"datname": "_supabase_beta"}]


class TenantDiscoveryAndSchemaWaitTests(unittest.IsolatedAsyncioTestCase):
    def test_schema_retry_delay_grows_and_stops_at_the_limit(self) -> None:
        delays = []
        delay = None
        for _ in range(12):
            delay = worker.schema_retry_delay(delay)
            delays.append(delay)
        self.assertEqual(delays[0], worker.PUSH_SCHEMA_RETRY_SECONDS)
        self.assertEqual(delays[1], worker.PUSH_SCHEMA_RETRY_SECONDS * 2)
        self.assertEqual(delays[-1], worker.PUSH_SCHEMA_RETRY_MAX_SECONDS)
        self.assertEqual(delays, sorted(delays))

    async def test_discovery_uses_registered_projects_when_the_table_exists(self) -> None:
        conn = FakeDiscoveryConnection(has_projects_table=True)
        found = await worker.discover_tenant_databases(conn)
        self.assertEqual(found, {"_supabase_alpha", "_supabase_beta"})
        self.assertIn("JOIN public.projects", conn.queries[-1])

    async def test_discovery_lists_project_databases_without_a_projects_table(self) -> None:
        conn = FakeDiscoveryConnection(has_projects_table=False)
        found = await worker.discover_tenant_databases(conn)
        self.assertEqual(found, {"_supabase_alpha", "_supabase_beta"})
        self.assertNotIn("public.projects", conn.queries[-1])

    async def test_missing_schema_is_reported_once_and_waits_longer_each_time(self) -> None:
        class Conn:
            def is_closed(self):
                return False

            async def close(self, timeout=None):
                return None

        async def connect(*args, **kwargs):
            return Conn()

        async def missing(conn):
            raise worker.NotificationSchemaUnavailable("missing")

        waits = []

        async def fake_sleep(seconds):
            waits.append(seconds)
            if len(waits) >= 4:
                raise asyncio.CancelledError

        events = []
        with patch.object(worker.asyncpg, "connect", connect), \
                patch.object(worker, "validate_notification_schema", missing), \
                patch.object(worker.asyncio, "sleep", fake_sleep), \
                patch.object(worker, "event", lambda name, **fields: events.append(name)):
            with self.assertRaises(asyncio.CancelledError):
                await worker.poll_tenant("_supabase_alpha", asyncio.Semaphore(1), client=object())
        self.assertEqual(events.count("SCHEMA_UNAVAILABLE"), 1)
        base = worker.PUSH_SCHEMA_RETRY_SECONDS
        self.assertEqual(waits[:3], [base, base * 2, base * 4])


if __name__ == "__main__":
    unittest.main()
