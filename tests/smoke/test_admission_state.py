import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
for name, path in (
    ("access_policy", ROOT / "servidor/api-internal/app/access_policy.py"),
    ("access_admission", ROOT / "servidor/key-authorizer/admission.py"),
):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
AdmissionEngine = module.AdmissionEngine


class Context:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *args):
        pass


class AdmissionEpochTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engines = []

    async def asyncTearDown(self):
        for engine in self.engines:
            await engine.http.aclose()

    def engine(self, initialized, stored, size):
        epoch = uuid.uuid4()
        connection = AsyncMock()
        connection.fetchrow.return_value = {"epoch": epoch, "initialized": initialized}
        connection.transaction = lambda: Context(connection)
        pool = type("Pool", (), {"acquire": lambda _: Context(connection)})()
        redis = AsyncMock()
        redis.get.return_value = str(epoch) if stored == "matching" else stored
        redis.dbsize.return_value = size
        engine = AdmissionEngine(pool, redis, "192.0.2.10/32")
        self.engines.append(engine)
        return engine, connection, redis, epoch

    async def test_first_initialization_requires_empty_database(self):
        engine, connection, redis, _ = self.engine(False, None, 1)
        with self.assertRaisesRegex(RuntimeError, "empty Redis"):
            await engine.startup()
        redis.set.assert_not_awaited()
        self.assertEqual(connection.execute.await_count, 1)

    async def test_explicit_empty_database_initializes_epoch(self):
        engine, connection, redis, epoch = self.engine(False, None, 0)
        await engine.startup()
        redis.set.assert_awaited_once_with("access:epoch", str(epoch), nx=True)
        connection.execute.assert_awaited_with("SELECT initialize_access_rate_epoch()")

    async def test_lost_initialized_epoch_auto_reconciles_and_logs_warning(self):
        engine, connection, redis, old_epoch = self.engine(True, None, 0)
        new_epoch = uuid.uuid4()
        connection.fetchval.return_value = new_epoch
        with self.assertLogs("key_authorizer.admission", level="WARNING") as logs:
            await engine.startup()
        connection.fetchval.assert_awaited_once_with(
            "SELECT reconcile_access_rate_epoch($1)", old_epoch
        )
        redis.set.assert_awaited_once_with("access:epoch", str(new_epoch))
        self.assertEqual(engine.epoch, str(new_epoch))
        payload = json.loads(logs.records[0].getMessage())
        self.assertEqual(payload["event"], "access_rate_epoch_reconciled")
        self.assertEqual(payload["reason"], "epoch_missing")
        self.assertEqual(payload["previous_epoch"], str(old_epoch))
        self.assertEqual(payload["new_epoch"], str(new_epoch))

    async def test_mismatched_initialized_epoch_auto_reconciles_and_logs_warning(self):
        stale_epoch = str(uuid.uuid4())
        engine, connection, redis, old_epoch = self.engine(True, stale_epoch, 5)
        new_epoch = uuid.uuid4()
        connection.fetchval.return_value = new_epoch
        with self.assertLogs("key_authorizer.admission", level="WARNING") as logs:
            await engine.startup()
        connection.fetchval.assert_awaited_once_with(
            "SELECT reconcile_access_rate_epoch($1)", old_epoch
        )
        redis.set.assert_awaited_once_with("access:epoch", str(new_epoch))
        self.assertEqual(engine.epoch, str(new_epoch))
        payload = json.loads(logs.records[0].getMessage())
        self.assertEqual(payload["reason"], "epoch_mismatch")
        self.assertEqual(payload["stored_epoch"], stale_epoch)

    async def test_reconcile_propagates_redis_failure_without_adopting_new_epoch(self):
        engine, connection, redis, old_epoch = self.engine(True, None, 0)
        new_epoch = uuid.uuid4()
        connection.fetchval.return_value = new_epoch
        redis.set.side_effect = OSError("redis unavailable")
        with self.assertRaises(OSError):
            await engine.startup()
        self.assertEqual(engine.epoch, str(old_epoch))

    async def test_discovery_normalizes_ipv6_slash64_and_adds_project_and_global_scopes(self):
        project_id = uuid.uuid4()
        slot_id = uuid.uuid4()
        with patch.dict(
            os.environ,
            {
                "ACCESS_DISCOVERY_CLIENT_RPS": "10",
                "ACCESS_DISCOVERY_CLIENT_BURST": "20",
                "ACCESS_DISCOVERY_PROJECT_RPS": "50",
                "ACCESS_DISCOVERY_PROJECT_BURST": "100",
                "ACCESS_DISCOVERY_GLOBAL_RPS": "250",
                "ACCESS_DISCOVERY_GLOBAL_BURST": "500",
            },
            clear=False,
        ):
            engine, _, redis, epoch = self.engine(True, "matching", 1)
        engine.epoch = str(epoch)
        calls = []

        async def record_rate(scopes, policies):
            calls.append((scopes, [p.rate_limit.model_dump() for p in policies]))

        policy = {
            "geo_mode": "unrestricted",
            "allowed_countries": None,
            "allowed_networks": [],
            "rate_limit": None,
            "request_quota": None,
        }
        engine.rate = record_rate
        redis.set.return_value = True
        for ip in ("2001:db8:abcd:1234::1", "2001:db8:abcd:1234:ffff:eeee:dddd:cccc"):
            body = module.AdmissionRequest(
                project_ref="",
                gateway_token="",
                uri="/config/abcdefghijklmnopqrst",
                method="GET",
                client_ip=ip,
                api_key="",
                authorization="",
            )
            await engine.issue(
                body,
                {"id": uuid.uuid4(), "slot_id": slot_id, "administrative": False},
                {"id": project_id},
                "discovery",
                discovery=True,
                prefetched_policies=([module.parse_policy(policy, "project")], [1], [()]),
            )
        expected_client = "discovery:" + hashlib.sha256(b"2001:db8:abcd:1234::/64").hexdigest()
        expected_scopes = [
            "discovery:global",
            f"discovery:project:{project_id}",
            expected_client,
        ]
        self.assertEqual(calls[0][0], expected_scopes)
        self.assertEqual(calls[1][0], expected_scopes)
        self.assertEqual(
            calls[0][1],
            [
                {"requests_per_second": 250, "burst": 500},
                {"requests_per_second": 50, "burst": 100},
                {"requests_per_second": 10, "burst": 20},
            ],
        )

    async def test_discovery_ipv4_and_ipv4_mapped_ipv6_share_client_bucket(self):
        project_id = uuid.uuid4()
        slot_id = uuid.uuid4()
        engine, _, redis, epoch = self.engine(True, "matching", 1)
        engine.epoch = str(epoch)
        seen_client_scopes = []

        async def record_rate(scopes, policies):
            seen_client_scopes.append(scopes[2])

        policy = {
            "geo_mode": "unrestricted",
            "allowed_countries": None,
            "allowed_networks": [],
            "rate_limit": None,
            "request_quota": None,
        }
        engine.rate = record_rate
        redis.set.return_value = True
        for ip in ("203.0.113.7", "::ffff:203.0.113.7"):
            body = module.AdmissionRequest(
                project_ref="",
                gateway_token="",
                uri="/config/abcdefghijklmnopqrst",
                method="GET",
                client_ip=ip,
                api_key="",
                authorization="",
            )
            await engine.issue(
                body,
                {"id": uuid.uuid4(), "slot_id": slot_id, "administrative": False},
                {"id": project_id},
                "discovery",
                discovery=True,
                prefetched_policies=([module.parse_policy(policy, "project")], [1], [()]),
            )
        expected = "discovery:" + hashlib.sha256(b"203.0.113.7").hexdigest()
        self.assertEqual(seen_client_scopes, [expected, expected])

    async def test_intact_epoch_is_read_only(self):
        engine, connection, redis, _ = self.engine(True, "matching", 3)
        await engine.startup()
        redis.set.assert_not_awaited()
        self.assertEqual(connection.execute.await_count, 1)


if __name__ == "__main__":
    unittest.main()
