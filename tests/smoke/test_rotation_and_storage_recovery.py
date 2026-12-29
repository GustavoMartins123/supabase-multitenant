"""Behavioral tests for rotation safety, host-agent recovery, and enqueue compensation."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
AGENT_ROOT = ROOT / "servidor" / "host-agent"
API_ROOT = ROOT / "servidor" / "api-internal"
SCRIPTS_ROOT = ROOT / "servidor" / "generateProject"

for path in (str(AGENT_ROOT), str(API_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "x" * 32)
try:
    from cryptography.fernet import Fernet

    _fernet_keys = [Fernet.generate_key().decode() for _ in range(3)]
except Exception:
    _fernet_keys = ["x" * 44, "y" * 44, "z" * 44]
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", _fernet_keys[0])
os.environ.setdefault("PG_META_CRYPTO_KEY", _fernet_keys[1])
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", _fernet_keys[2])
os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
os.environ.setdefault("EDGE_BUNDLER_HMAC_SECRET", "6" * 64)
os.environ.setdefault("INTERNAL_HMAC_REDIS_PASSWORD", "4" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "s" * 16)

from hostagent import commands as agent_commands
from hostagent import config as agent_config
from hostagent import host_agent_protocol as protocol
from hostagent import storage_recovery

try:
    import asyncpg as _asyncpg  # noqa: F401
except ModuleNotFoundError:
    asyncpg_stub = types.ModuleType("asyncpg")

    class _PostgresError(Exception):
        pass

    asyncpg_stub.PostgresError = _PostgresError
    asyncpg_stub.Pool = object
    asyncpg_stub.Connection = object
    asyncpg_stub.Record = dict
    asyncpg_stub.connect = None
    sys.modules["asyncpg"] = asyncpg_stub
    from hostagent import agent as host_agent_module
    from hostagent import db as agent_db
else:
    from hostagent import agent as host_agent_module
    from hostagent import db as agent_db

TENANT_UUID = "11111111-1111-4111-8111-111111111111"
PROJECT_NAME = "demo_proj"
PUBLIC_REF = "abcdefghijklmnopqrst"


def make_agent_config(root: pathlib.Path, **overrides) -> agent_config.AgentConfig:
    projects_root = root / "projects"
    scripts_dir = root / "generateProject"
    backups_root = root / "backups"
    projects_root.mkdir(parents=True, exist_ok=True)
    scripts_dir.mkdir(parents=True, exist_ok=True)
    backups_root.mkdir(parents=True, exist_ok=True)
    defaults = dict(
        root=root,
        projects_root=projects_root,
        scripts_dir=scripts_dir,
        backups_root=backups_root,
        dsn="postgresql://u:p@localhost:5432/db",
        hmac_secret="h" * 32,
        worker_id="worker-test",
        poll_interval=0.05,
        heartbeat_interval=15.0,
        lease_seconds=60,
        state_refresh_interval=10.0,
        max_parallel_commands=3,
        shutdown_grace=agent_config.DEFAULT_SHUTDOWN_GRACE,
        schema_wait_timeout=180.0,
        db_command_timeout=30.0,
        studio_directory_url="https://studio.internal",
        studio_directory_secret="s" * 32,
        studio_directory_ca_file=str(root / "certs" / "ca.pem"),
    )
    defaults.update(overrides)
    return agent_config.AgentConfig(**defaults)


class RotateKeysEnvironmentAndProtocolTest(unittest.IsolatedAsyncioTestCase):
    def test_rotate_keys_has_term_grace_and_identical_protocol(self) -> None:
        self.assertGreaterEqual(protocol.COMMAND_TERM_GRACE["rotate_keys"], 180)
        self.assertEqual(
            (AGENT_ROOT / "hostagent" / "host_agent_protocol.py").read_bytes(),
            (API_ROOT / "app" / "host_agent_protocol.py").read_bytes(),
        )

    async def test_handle_rotate_keys_preserves_parent_environment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            project_dir = root / "projects" / PROJECT_NAME
            project_dir.mkdir(parents=True)
            cfg = make_agent_config(root)
            captured_envs: list[dict[str, str]] = []

            async def fake_run_lifecycle(ctx, script_name, script_args, *, env=None, **kwargs):
                captured_envs.append(dict(env or {}))
                return agent_commands.CommandOutcome(status="done", exit_code=0), agent_commands.ProcessResult(0, False, set())

            parent_env = {
                "PATH": "/custom/bin:/usr/bin:/bin",
                "HOME": "/home/agent",
                "DOCKER_CONFIG": "/home/agent/.docker",
                "ROTATE_JWT_SECRET": "true",
            }
            with (
                mock.patch.dict(os.environ, parent_env, clear=True),
                mock.patch.object(agent_commands, "_run_lifecycle_script", side_effect=fake_run_lifecycle),
            ):
                ctx = agent_commands.CommandContext(cfg, agent_commands.RunningCommandState(), 900, "rotate_keys")
                outcome_jwt = await agent_commands.handle_rotate_keys(
                    ctx, PROJECT_NAME, {"trigger": "manual", "rotate_jwt_secret": True}
                )
                outcome_keep = await agent_commands.handle_rotate_keys(
                    ctx, PROJECT_NAME, {"trigger": "manual", "rotate_jwt_secret": False}
                )

            self.assertEqual(outcome_jwt.status, "done")
            self.assertEqual(outcome_keep.status, "done")
            for env in captured_envs:
                self.assertEqual(env["PATH"], "/custom/bin:/usr/bin:/bin")
                self.assertEqual(env["HOME"], "/home/agent")
                self.assertEqual(env["DOCKER_CONFIG"], "/home/agent/.docker")
            self.assertEqual(captured_envs[0]["ROTATE_JWT_SECRET"], "true")
            self.assertEqual(captured_envs[1]["ROTATE_JWT_SECRET"], "false")

    async def test_run_process_injects_command_id_without_stripping_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_agent_config(pathlib.Path(tmp))
            command_id = str(uuid.uuid4())
            ctx = agent_commands.CommandContext(
                cfg,
                agent_commands.RunningCommandState(),
                30,
                "backup_project",
                command_id=command_id,
            )
            result = await agent_commands.run_process(
                [sys.executable, "-c", "import os; print(os.environ.get('HOST_AGENT_COMMAND_ID', ''))"],
                ctx,
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn(command_id, ctx.state.stdout_tail())


class HostAgentConfigAndShutdownTest(unittest.TestCase):
    def _write_server_root(self, root: pathlib.Path, extra_env: str = "") -> None:
        (root / "projects").mkdir()
        (root / "generateProject").mkdir()
        (root / ".env").write_text(
            "POSTGRES_HOST=db\n"
            "POSTGRES_PORT=5432\n"
            "POSTGRES_DB=postgres\n"
            "HOST_AGENT_DB_PASSWORD=strong-dedicated-password-12345\n"
            "HOST_AGENT_HMAC_SECRET=strong-hmac-secret-12345\n"
            "STUDIO_CACHE_INVALIDATION_URL=https://nginx:443\n"
            "PROJECTS_API_HMAC_SECRET=strong-projects-api-hmac\n"
            + extra_env,
            encoding="utf-8",
        )

    def test_config_honors_studio_cache_invalidation_ca_file_and_shutdown_grace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_server_root(root, "STUDIO_CACHE_INVALIDATION_CA_FILE=/docker/push-certs/ca.pem\n")
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = agent_config.load_config(root)
            self.assertEqual(cfg.studio_directory_ca_file, "/docker/push-certs/ca.pem")
            expected_grace = max(protocol.COMMAND_TIMEOUTS.values()) + max(protocol.COMMAND_TERM_GRACE.values())
            self.assertEqual(cfg.shutdown_grace, expected_grace)
            self.assertGreaterEqual(cfg.shutdown_grace, 3840)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_server_root(root, "STUDIO_CACHE_INVALIDATION_CA_FILE=\n")
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = agent_config.load_config(root)
            self.assertIsNone(cfg.studio_directory_ca_file)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_server_root(root)
            with mock.patch.dict(os.environ, {"STUDIO_CACHE_INVALIDATION_CA_FILE": "/env/override/ca.pem"}, clear=True):
                cfg = agent_config.load_config(root)
            self.assertEqual(cfg.studio_directory_ca_file, "/env/override/ca.pem")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_server_root(root)
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = agent_config.load_config(root)
            self.assertEqual(cfg.studio_directory_ca_file, str(root.resolve() / "certs" / "ca.pem"))

    def test_systemd_timeout_stop_sec_covers_long_commands_and_rollback(self) -> None:
        unit = (AGENT_ROOT / "supabase-host-agent.service").read_text(encoding="utf-8")
        match = re.search(r"^TimeoutStopSec=(\d+)$", unit, re.MULTILINE)
        self.assertIsNotNone(match)
        timeout_stop = int(match.group(1))
        min_required = max(protocol.COMMAND_TIMEOUTS.values()) + max(protocol.COMMAND_TERM_GRACE.values())
        self.assertGreaterEqual(timeout_stop, min_required)


class DirectoryOutageRequeueTest(unittest.IsolatedAsyncioTestCase):
    async def test_transient_directory_outage_requeues_instead_of_rejecting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_agent_config(pathlib.Path(tmp), poll_interval=0.01)
            agent = host_agent_module.HostAgent(cfg)
            agent.pool = object()
            cmd_id = uuid.uuid4()
            record = {
                "id": cmd_id,
                "command": "rotate_keys",
                "project": PROJECT_NAME,
                "project_uuid": uuid.uuid4(),
                "requested_by": uuid.uuid4(),
                "args": {"trigger": "manual"},
                "issued_at": 1,
                "timeout_seconds": 900,
                "signature": "sig",
            }
            with (
                mock.patch.object(
                    agent,
                    "_revalidate",
                    new=mock.AsyncMock(return_value=("authorization_denied:directory_unavailable", "offline")),
                ),
                mock.patch.object(agent_db, "requeue_command", new=mock.AsyncMock(return_value=True)) as requeue,
                mock.patch.object(agent_db, "reject_command", new=mock.AsyncMock()) as reject,
            ):
                await agent._execute_command(record)

            requeue.assert_awaited_once()
            reject.assert_not_awaited()
            self.assertEqual(requeue.await_args.args[1], cmd_id)
            self.assertEqual(requeue.await_args.args[2], cfg.worker_id)

    async def test_permanent_authorization_denial_still_rejects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_agent_config(pathlib.Path(tmp), poll_interval=0.01)
            agent = host_agent_module.HostAgent(cfg)
            agent.pool = object()
            record = {
                "id": uuid.uuid4(),
                "command": "rotate_keys",
                "project": PROJECT_NAME,
                "project_uuid": uuid.uuid4(),
                "requested_by": uuid.uuid4(),
                "args": {"trigger": "manual"},
                "issued_at": 1,
                "timeout_seconds": 900,
                "signature": "sig",
            }
            with (
                mock.patch.object(
                    agent,
                    "_revalidate",
                    new=mock.AsyncMock(return_value=("authorization_denied:directory_revoked", "revoked")),
                ),
                mock.patch.object(agent_db, "requeue_command", new=mock.AsyncMock()) as requeue,
                mock.patch.object(agent_db, "reject_command", new=mock.AsyncMock()) as reject,
            ):
                await agent._execute_command(record)

            requeue.assert_not_awaited()
            reject.assert_awaited_once()


class FakeRecoveryPool:
    def __init__(self, *, project_name: str | None = PROJECT_NAME, running_rows=None, cmd_status=None) -> None:
        self.project_name = project_name
        self.running_rows = list(running_rows or [])
        self.cmd_status = cmd_status
        self.executed: list[tuple[str, tuple]] = []

    async def fetchval(self, query: str, *args):
        if "SELECT name FROM projects" in query:
            return self.project_name
        if "SELECT status FROM host_agent_commands" in query:
            return self.cmd_status
        raise AssertionError(f"unexpected fetchval: {query}")

    async def fetch(self, query: str, *args):
        if "FROM host_agent_commands" in query:
            return self.running_rows
        raise AssertionError(f"unexpected fetch: {query}")

    async def execute(self, query: str, *args):
        self.executed.append((query, args))
        return "UPDATE 0"


class StorageMaintenanceRecoveryTest(unittest.IsolatedAsyncioTestCase):
    def _write_project(self, root: pathlib.Path, project_name: str = PROJECT_NAME, tenant_uuid: str = TENANT_UUID) -> pathlib.Path:
        project_dir = root / "projects" / project_name
        project_dir.mkdir(parents=True, exist_ok=True)
        (project_dir / ".env").write_text(f"PROJECT_UUID={tenant_uuid}\nPROJECT_ID={project_name}\n", encoding="utf-8")
        return project_dir

    def _write_journal(
        self,
        root: pathlib.Path,
        *,
        project_name: str = PROJECT_NAME,
        tenant_uuid: str = TENANT_UUID,
        pid: int = 999999,
        command_id: str | None = None,
        hostname: str | None = None,
    ) -> pathlib.Path:
        import socket

        jdir = storage_recovery.maintenance_journal_dir(root)
        jdir.mkdir(parents=True, exist_ok=True)
        jpath = jdir / f"{tenant_uuid}.json"
        payload = {
            "project_name": project_name,
            "tenant_uuid": tenant_uuid,
            "project_dir": str(root / "projects" / project_name),
            "timestamp": 1700000000,
            "pid": pid,
            "hostname": hostname or socket.gethostname(),
            "command_id": command_id,
        }
        jpath.write_text(json.dumps(payload), encoding="utf-8")
        return jpath

    async def test_startup_and_reaper_recover_stale_journal_after_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self._write_project(root)
            jpath = self._write_journal(root, pid=999999)
            cfg = make_agent_config(root)
            pool = FakeRecoveryPool()
            restored: list[tuple[str, str]] = []

            async def fake_restore(config, tenant_uuid, project_name):
                restored.append((tenant_uuid, project_name))

            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool, cfg, busy_projects=set(), restore_fn=fake_restore
                )

            self.assertEqual(recovered, [TENANT_UUID])
            self.assertEqual(restored, [(TENANT_UUID, PROJECT_NAME)])
            self.assertFalse(jpath.exists())

    async def test_recovery_skips_active_command_and_busy_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self._write_project(root)
            cmd_id = uuid.uuid4()
            jpath = self._write_journal(root, pid=os.getpid(), command_id=str(cmd_id))
            cfg = make_agent_config(root)
            pool = FakeRecoveryPool(running_rows=[{"id": cmd_id, "lease_expired": False}])
            restored: list[str] = []

            async def fake_restore(config, tenant_uuid, project_name):
                restored.append(tenant_uuid)

            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=True):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool, cfg, busy_projects=set(), restore_fn=fake_restore
                )
            self.assertEqual(recovered, [])
            self.assertTrue(jpath.exists())

            recovered_busy = await storage_recovery.recover_stale_storage_maintenance_journals(
                FakeRecoveryPool(), cfg, busy_projects={PROJECT_NAME}, restore_fn=fake_restore
            )
            self.assertEqual(recovered_busy, [])
            self.assertTrue(jpath.exists())

    async def test_recovery_runs_when_lease_expired_or_command_pid_dead(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self._write_project(root)
            cmd_id = uuid.uuid4()
            jpath = self._write_journal(root, pid=999999, command_id=str(cmd_id))
            cfg = make_agent_config(root)
            pool = FakeRecoveryPool(running_rows=[{"id": cmd_id, "lease_expired": False}])
            calls: list[str] = []

            async def fake_restore(config, tenant_uuid, project_name):
                calls.append(tenant_uuid)

            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool, cfg, busy_projects=set(), restore_fn=fake_restore
                )
            self.assertEqual(recovered, [TENANT_UUID])
            self.assertFalse(jpath.exists())

            jpath2 = self._write_journal(root, pid=os.getpid(), command_id=str(cmd_id))
            pool_expired = FakeRecoveryPool(running_rows=[{"id": cmd_id, "lease_expired": True}])
            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=True):
                recovered2 = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool_expired, cfg, busy_projects=set(), restore_fn=fake_restore
                )
            self.assertEqual(recovered2, [TENANT_UUID])
            self.assertFalse(jpath2.exists())

    async def test_transient_restore_failure_retains_journal_for_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self._write_project(root)
            jpath = self._write_journal(root, pid=999999)
            cfg = make_agent_config(root)
            pool = FakeRecoveryPool()

            async def failing_restore(config, tenant_uuid, project_name):
                raise RuntimeError("storage unavailable")

            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool, cfg, busy_projects=set(), restore_fn=failing_restore
                )
            self.assertEqual(recovered, [])
            self.assertTrue(jpath.exists())

    async def test_mismatched_env_uuid_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            self._write_project(root, tenant_uuid="22222222-2222-4222-8222-222222222222")
            jpath = self._write_journal(root, pid=999999)
            cfg = make_agent_config(root)
            calls: list[str] = []

            async def fake_restore(config, tenant_uuid, project_name):
                calls.append(tenant_uuid)

            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    FakeRecoveryPool(), cfg, busy_projects=set(), restore_fn=fake_restore
                )
            self.assertEqual(recovered, [])
            self.assertEqual(calls, [])
            self.assertTrue(jpath.exists())

    async def test_obsolete_journal_removed_when_project_deleted_from_db_and_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            (root / "projects").mkdir(parents=True)
            jpath = self._write_journal(root, pid=999999)
            cfg = make_agent_config(root)
            calls: list[str] = []

            async def fake_restore(config, tenant_uuid, project_name):
                calls.append(tenant_uuid)

            pool = FakeRecoveryPool(project_name=None)
            with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    pool, cfg, busy_projects=set(), restore_fn=fake_restore
                )
            self.assertEqual(recovered, [])
            self.assertEqual(calls, [])
            self.assertFalse(jpath.exists())

    async def test_symlinked_journal_state_parent_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            outside = pathlib.Path(tempfile.mkdtemp()).resolve()
            try:
                (outside / "storage-maintenance").mkdir()
                victim_journal = outside / "storage-maintenance" / f"{TENANT_UUID}.json"
                victim_journal.write_text(
                    json.dumps(
                        {
                            "project_name": PROJECT_NAME,
                            "tenant_uuid": TENANT_UUID,
                            "project_dir": str(root / "projects" / PROJECT_NAME),
                            "timestamp": 1700000000,
                            "pid": 999999,
                            "command_id": None,
                        }
                    ),
                    encoding="utf-8",
                )
                (root / ".host-agent-state").symlink_to(outside)
                self._write_project(root)
                cfg = make_agent_config(root)
                calls: list[str] = []

                async def fake_restore(config, tenant_uuid, project_name):
                    calls.append(tenant_uuid)

                with mock.patch.object(storage_recovery, "is_pid_alive", return_value=False):
                    recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                        FakeRecoveryPool(), cfg, busy_projects=set(), restore_fn=fake_restore
                    )
                self.assertEqual(recovered, [])
                self.assertEqual(calls, [])
                self.assertTrue(victim_journal.exists())
                symlinked_journal = root / ".host-agent-state" / "storage-maintenance" / f"{TENANT_UUID}.json"
                storage_recovery.remove_maintenance_journal(symlinked_journal)
                self.assertTrue(victim_journal.exists())
            finally:
                import shutil

                shutil.rmtree(outside, ignore_errors=True)

    async def test_agent_run_and_reaper_trigger_storage_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_agent_config(pathlib.Path(tmp), lease_seconds=60)
            agent = host_agent_module.HostAgent(cfg)
            agent.pool = FakeRecoveryPool()
            recover_mock = mock.AsyncMock(return_value=[TENANT_UUID])

            async def stop_quickly():
                await asyncio.sleep(0.02)
                agent.request_stop()

            with (
                mock.patch.object(host_agent_module.db, "create_pool", new=mock.AsyncMock(return_value=agent.pool)),
                mock.patch.object(host_agent_module.db, "register_worker", new=mock.AsyncMock()),
                mock.patch.object(host_agent_module.db, "mark_worker_stopped", new=mock.AsyncMock()),
                mock.patch.object(host_agent_module, "recover_stale_storage_maintenance_journals", recover_mock),
                mock.patch.object(agent, "_start_listener", new=mock.AsyncMock()),
                mock.patch.object(agent, "_close_listener", new=mock.AsyncMock()),
                mock.patch.object(agent, "_close_pool", new=mock.AsyncMock()),
                mock.patch.object(agent, "_worker_heartbeat_loop", new=mock.AsyncMock()),
                mock.patch.object(agent, "_state_refresh_loop", new=mock.AsyncMock()),
                mock.patch.object(agent, "_lease_loop", new=mock.AsyncMock()),
            ):
                runner = asyncio.create_task(agent.run())
                stopper = asyncio.create_task(stop_quickly())
                await asyncio.gather(runner, stopper)

            self.assertGreaterEqual(recover_mock.await_count, 2)


@unittest.skipIf(sys.platform == "win32", "requires POSIX bash")
class ShellQuiesceJournalAndRotateKeyTest(unittest.IsolatedAsyncioTestCase):
    def _create_fake_server(self, root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        scripts = root / "generateProject"
        (scripts / "lib").mkdir(parents=True)
        for rel in (
            "rotate_key.sh",
            "lib/storage_multitenant.sh",
            "lib/functions_config.sh",
            "lib/vector_lifecycle.sh",
            "lib/project_public_ref.sh",
            "nginxtemplate",
            "Dockerfile",
            "dockercomposetemplate",
            ".dockerignore",
        ):
            src = SCRIPTS_ROOT / rel
            dst = scripts / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
        (scripts / "public").mkdir(parents=True)
        for p in (SCRIPTS_ROOT / "public").iterdir():
            if p.is_file():
                (scripts / "public" / p.name).write_bytes(p.read_bytes())
        (root / "host-agent" / "hostagent").mkdir(parents=True)
        for p in (AGENT_ROOT / "hostagent").glob("*.py"):
            (root / "host-agent" / "hostagent" / p.name).write_bytes(p.read_bytes())
        (root / "secrets" / "mailer").mkdir(parents=True)
        (root / "secrets" / "mailer" / "URL_SECRET").write_text("a" * 64, encoding="utf-8")
        (root / ".env").write_text(
            "SERVER_URL=https://api.example.test\n"
            "SERVER_PROTO=https\n"
            "HOST_PROJECT_ROOT=/srv/supabase\n"
            "POSTGRES_PORT=5432\n"
            "POSTGRES_USER=supabase_admin\n"
            "POSTGRES_DB=postgres\n"
            "POSTGRES_PASSWORD='p@ss/word!secret'\n"
            "POOLER_PROXY_PORT_TRANSACTION=6543\n"
            "STORAGE_IMAGE=supabase/storage-api:v1.109.0\n"
            "STORAGE_DATA_PLANE_PROXY_IMAGE=nginx/nginx-unprivileged:1.31.11-alpine3.24-slim\n"
            "STORAGE_BACKEND=file\n"
            "STORAGE_FILE_BACKEND_PATH=/var/lib/storage\n"
            "STORAGE_INTERNAL_BUCKET=objects\n"
            "STORAGE_TENANT_DB_USER=supabase_storage_admin\n"
            "STORAGE_TENANT_HOST_REGEXP='^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})[.]storage[.]internal$'\n"
            "STORAGE_RUN_AS_USER=1000:1000\n"
            "STORAGE_TENANT_MAX_CONNECTIONS=10\n"
            "JWT_SECRET=" + "g" * 43 + "\n",
            encoding="utf-8",
        )
        project_dir = root / "projects" / PROJECT_NAME
        (project_dir / "nginx" / "public").mkdir(parents=True)
        (project_dir / "nginx" / "public" / "reset-custom.html").write_text("<h1>Reset</h1>", encoding="utf-8")
        (project_dir / ".env").write_text(
            f"PROJECT_ID={PROJECT_NAME}\n"
            f"PROJECT_UUID={TENANT_UUID}\n"
            f"PROJECT_PUBLIC_REF={PUBLIC_REF}\n"
            "PROJECT_INTERNAL_SUBNET=172.52.10.0/24\n"
            f"JWT_SECRET_PROJETO={'c' * 43}\n"
            f"API_GATEWAY_TOKEN_PROJETO={'b' * 64}\n"
            "ANON_KEY_PROJETO=aaa.bbb.ccc\n"
            "SERVICE_ROLE_KEY_PROJETO=ddd.eee.fff\n"
            "S3_PROTOCOL_CREDENTIAL_ID=33333333-3333-4333-8333-333333333333\n"
            "S3_PROTOCOL_ACCESS_KEY_ID=" + "1" * 32 + "\n"
            "S3_PROTOCOL_ACCESS_KEY_SECRET=" + "2" * 64 + "\n"
            "S3_PROTOCOL_ENABLED=true\n"
            "VECTOR_BUCKETS_ENABLED=true\n",
            encoding="utf-8",
        )
        os.chmod(project_dir / ".env", 0o600)
        (project_dir / "nginx" / f"nginx_{PROJECT_NAME}.conf").write_text("# old nginx\n", encoding="utf-8")
        (project_dir / "Dockerfile").write_text("# old dockerfile\n", encoding="utf-8")
        (project_dir / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        (project_dir / ".dockerignore").write_text("**\n!Dockerfile\n!nginx/nginx_*.conf\n", encoding="utf-8")
        return scripts, project_dir, root / "bin"

    async def test_quiesce_writes_passwordless_journal_and_agent_restores_via_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            scripts, _project_dir, fake_bin = self._create_fake_server(root)
            fake_bin.mkdir()
            log_file = root / "docker_calls.log"
            docker_stub = fake_bin / "docker"
            docker_stub.write_text(
                "#!/usr/bin/env bash\n"
                f"log={str(log_file)!r}\n"
                "if [[ \"$1\" == \"inspect\" ]]; then\n"
                "  if [[ \"$*\" == *\"Config.Image\"* ]]; then echo 'supabase/storage-api:v1.109.0'; exit 0; fi\n"
                "  if [[ \"$*\" == *\"NetworkSettings.Networks\"* ]]; then\n"
                "    printf 'supabase-storage-control\\nsupabase-storage-data-plane\\nsupabase-imgproxy-internal\\n'\n"
                "    exit 0\n"
                "  fi\n"
                "fi\n"
                "if [[ \"$1\" == \"exec\" ]]; then\n"
                "  body=\"$(cat)\"\n"
                "  if [[ \"$*\" == *\"PATCH\"* ]]; then\n"
                "    jpath=\"$STORAGE_MAINTENANCE_JOURNAL_DIR/" + TENANT_UUID + ".json\"\n"
                "    journal_exists=0; [[ -f \"$jpath\" ]] && journal_exists=1\n"
                "    printf 'PATCH journal=%s body=%s\\n' \"$journal_exists\" \"$body\" >> \"$log\"\n"
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            os.chmod(docker_stub, 0o755)
            jdir = storage_recovery.maintenance_journal_dir(root)
            cmd_id = str(uuid.uuid4())
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"
            env["STORAGE_MAINTENANCE_JOURNAL_DIR"] = str(jdir)
            env["HOST_AGENT_COMMAND_ID"] = cmd_id

            probe_file = root / "probe_count"
            quiesce_cmd = (
                "set -euo pipefail; set -a; source .env; set +a; "
                "source generateProject/lib/storage_multitenant.sh; "
                f"probe_file={str(probe_file)!r}; "
                "storage_data_plane_status() { "
                "  local n=0; [[ -f \"$probe_file\" ]] && n=\"$(cat \"$probe_file\")\"; "
                "  n=$((n + 1)); printf '%s' \"$n\" > \"$probe_file\"; "
                "  if [[ $n -eq 1 ]]; then echo 200; else echo 503; fi; "
                "}; "
                f"storage_quiesce_tenant {TENANT_UUID} {PROJECT_NAME} 'svc-key-never-logged'"
            )
            subprocess.run(["bash", "-c", quiesce_cmd], cwd=root, env=env, check=True)

            jpath = jdir / f"{TENANT_UUID}.json"
            self.assertTrue(jpath.is_file())
            self.assertEqual(jpath.stat().st_mode & 0o777, 0o600)
            journal_text = jpath.read_text(encoding="utf-8")
            self.assertNotIn("p@ss/word!secret", journal_text)
            self.assertNotIn("svc-key-never-logged", journal_text)
            journal = json.loads(journal_text)
            self.assertEqual(journal["project_name"], PROJECT_NAME)
            self.assertEqual(journal["tenant_uuid"], TENANT_UUID)
            self.assertEqual(journal["command_id"], cmd_id)

            lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertTrue(any(line.startswith("PATCH journal=1 ") and "127.0.0.1:1/storage_maintenance" in line for line in lines))

            cfg = make_agent_config(root)
            with (
                mock.patch.dict(os.environ, {"PATH": env["PATH"]}, clear=False),
                mock.patch.object(storage_recovery, "is_pid_alive", return_value=False),
            ):
                recovered = await storage_recovery.recover_stale_storage_maintenance_journals(
                    FakeRecoveryPool(), cfg, busy_projects=set()
                )
            self.assertEqual(recovered, [TENANT_UUID])
            self.assertFalse(jpath.exists())
            log_after = log_file.read_text(encoding="utf-8")
            self.assertIn(
                f"supabase_storage_admin.{PROJECT_NAME}:p%40ss%2Fword%21secret@supavisor:6543/_supabase_{PROJECT_NAME}",
                log_after,
            )
            self.assertIn(
                f"supabase_storage_admin:p%40ss%2Fword%21secret@db:5432/_supabase_{PROJECT_NAME}",
                log_after,
            )
            self.assertEqual(
                sum(1 for line in log_after.splitlines() if line.startswith("PATCH ")),
                2,
                log_after,
            )

    def test_rotate_key_preserves_custom_mailer_assets_and_rolls_back_on_term(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            scripts, project_dir, fake_bin = self._create_fake_server(root)
            fake_bin.mkdir()
            docker_stub = fake_bin / "docker"
            docker_stub.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$1\" == \"compose\" ]]; then\n"
                "  if [[ \"${SLEEP_ON_COMPOSE:-0}\" == \"1\" && ! -f \"$SIGNAL_READY_FILE\" ]]; then\n"
                "    echo ready > \"$SIGNAL_READY_FILE\"\n"
                "    sleep 2\n"
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                "if [[ \"$1\" == \"inspect\" ]]; then\n"
                "  if [[ \"$*\" == *\"Config.Image\"* ]]; then echo 'supabase/storage-api:v1.109.0'; exit 0; fi\n"
                "  if [[ \"$*\" == *\"NetworkSettings.Networks\"* ]]; then\n"
                "    printf 'supabase-storage-control\\nsupabase-storage-data-plane\\nsupabase-imgproxy-internal\\n'\n"
                "    exit 0\n"
                "  fi\n"
                "fi\n"
                "if [[ \"$1\" == \"exec\" ]]; then\n"
                "  if [[ \"$*\" == *\"SELECT public_ref\"* ]]; then echo '" + PUBLIC_REF + "'; exit 0; fi\n"
                "  if [[ \"$*\" == *\"SELECT tenant_uuid\"* ]]; then echo '" + TENANT_UUID + "'; exit 0; fi\n"
                "  if [[ \"$*\" == *\"/tenants/\"* ]]; then cat >/dev/null; exit 0; fi\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            os.chmod(docker_stub, 0o755)
            # Patch only helper stubs sourced after storage_multitenant.sh for isolated test execution.
            fn_stub = scripts / "lib" / "functions_config.sh"
            fn_stub.write_text(
                "FUNCTIONS_CONFIG_LOCKED=0\n"
                "declare -A FUNCTIONS_WITHDRAWN=()\n"
                "functions_config_lock() { FUNCTIONS_CONFIG_LOCKED=1; }\n"
                "functions_config_withdraw() { FUNCTIONS_WITHDRAWN[$1]=1; }\n"
                "functions_config_publish() { return 0; }\n",
                encoding="utf-8",
            )
            rotate_path = scripts / "rotate_key.sh"
            rotate_text = rotate_path.read_text(encoding="utf-8")
            rotate_text = rotate_text.replace(
                "storage_wait_global || die",
                "storage_wait_global() { return 0; }; storage_validate_tenant() { return 0; }; storage_assert_project_gateway() { return 0; }; storage_wait_global || die",
            )
            rotate_path.write_text(rotate_text, encoding="utf-8")
            os.chmod(rotate_path, 0o755)

            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"
            proc = subprocess.run(
                ["bash", str(rotate_path), PROJECT_NAME],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            nginx_conf = (project_dir / "nginx" / f"nginx_{PROJECT_NAME}.conf").read_text(encoding="utf-8")
            self.assertIn("location = /reset-custom.html {", nginx_conf)
            self.assertIn("!nginx/public/**", (project_dir / ".dockerignore").read_text(encoding="utf-8"))
            self.assertEqual((project_dir / ".env").stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(project_dir.glob(".*.tmp")), [])

            orig_env = (project_dir / ".env").read_text(encoding="utf-8")
            orig_nginx = nginx_conf
            if os.geteuid() == 0:
                os.chown(project_dir / ".env", 65534, 65534)
                expected_owner = (65534, 65534)
            else:
                st = (project_dir / ".env").stat()
                expected_owner = (st.st_uid, st.st_gid)
            ready_file = root / "compose_ready"
            env_term = dict(env, SLEEP_ON_COMPOSE="1", SIGNAL_READY_FILE=str(ready_file))
            child = subprocess.Popen(
                ["bash", str(rotate_path), PROJECT_NAME],
                cwd=root,
                env=env_term,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            import time

            deadline = time.monotonic() + 10
            while not ready_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready_file.exists(), "compose stub never started")
            child.send_signal(signal.SIGTERM)
            _out, err = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 143, err)
            self.assertEqual((project_dir / ".env").read_text(encoding="utf-8"), orig_env)
            self.assertEqual((project_dir / "nginx" / f"nginx_{PROJECT_NAME}.conf").read_text(encoding="utf-8"), orig_nginx)
            restored_stat = (project_dir / ".env").stat()
            self.assertEqual(restored_stat.st_mode & 0o777, 0o600)
            self.assertEqual((restored_stat.st_uid, restored_stat.st_gid), expected_owner)


class RotateKeyCacheReconciliationTest(unittest.IsolatedAsyncioTestCase):
    async def test_transient_cache_invalidation_error_retries_and_succeeds(self) -> None:
        from app import project_backgrounds as pb

        project_id = uuid.uuid4()
        job_id = str(uuid.uuid4())
        user_id = uuid.uuid4()
        statuses: list[tuple[str, str | None]] = []

        class FakeConn:
            def transaction(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def fetchrow(self, query, *args):
                return {"id": project_id, "public_ref": PUBLIC_REF}

            async def fetchval(self, query, *args):
                return 7

        class FakePool:
            async def fetchval(self, query, *args):
                return "2026-01-01T00:00:00Z"

            def acquire(self):
                return self

            async def __aenter__(self):
                return FakeConn()

            async def __aexit__(self, *exc):
                return False

        async def set_status(jid, status, **kwargs):
            statuses.append((status, kwargs.get("error_code")))

        invalidate = mock.AsyncMock(side_effect=[RuntimeError("nginx reloading"), None])
        fake_schedule = types.SimpleNamespace(expires_at=mock.MagicMock(isoformat=lambda: "2027-01-01T00:00:00Z"))
        with (
            mock.patch.object(pb, "get_pool", new=mock.AsyncMock(return_value=FakePool())),
            mock.patch.object(pb, "_set_job_status", side_effect=set_status),
            mock.patch.object(pb, "_get_job_project_uuid", new=mock.AsyncMock(return_value=project_id)),
            mock.patch.object(pb, "run_host_agent_command_for_job", new=mock.AsyncMock(return_value={"status": "done"})),
            mock.patch.object(pb, "_read_project_secret_keys", return_value={"anon_key": "a.b.c", "service_role": "d.e.f"}),
            mock.patch.object(pb, "project_key_schedule", return_value=fake_schedule),
            mock.patch.object(pb, "store_project_secrets", new=mock.AsyncMock()),
            mock.patch.object(pb, "audit_studio_action", new=mock.AsyncMock()),
            mock.patch.object(pb, "invalidate_service_key_cache", invalidate),
            mock.patch.object(pb.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            await pb._rotate_project_key_background(job_id, PROJECT_NAME, user_id, trigger="manual")

        self.assertEqual(invalidate.await_count, 2)
        self.assertEqual(statuses[-1], ("done", None))

    async def test_persistent_cache_invalidation_failure_schedules_reconciliation(self) -> None:
        from app import project_backgrounds as pb

        project_id = uuid.uuid4()
        job_id = str(uuid.uuid4())
        statuses: list[tuple[str, str | None]] = []

        class FakeConn:
            def transaction(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def fetchrow(self, query, *args):
                return {"id": project_id, "public_ref": PUBLIC_REF}

            async def fetchval(self, query, *args):
                return 9

        class FakePool:
            async def fetchval(self, query, *args):
                return "2026-01-01T00:00:00Z"

            def acquire(self):
                return self

            async def __aenter__(self):
                return FakeConn()

            async def __aexit__(self, *exc):
                return False

        async def set_status(jid, status, **kwargs):
            statuses.append((status, kwargs.get("error_code")))

        invalidate = mock.AsyncMock(side_effect=RuntimeError("studio down"))
        fake_schedule = types.SimpleNamespace(expires_at=mock.MagicMock(isoformat=lambda: "2027-01-01T00:00:00Z"))
        with (
            mock.patch.object(pb, "get_pool", new=mock.AsyncMock(return_value=FakePool())),
            mock.patch.object(pb, "_set_job_status", side_effect=set_status),
            mock.patch.object(pb, "_get_job_project_uuid", new=mock.AsyncMock(return_value=project_id)),
            mock.patch.object(pb, "run_host_agent_command_for_job", new=mock.AsyncMock(return_value={"status": "done"})),
            mock.patch.object(pb, "_read_project_secret_keys", return_value={"anon_key": "a.b.c", "service_role": "d.e.f"}),
            mock.patch.object(pb, "project_key_schedule", return_value=fake_schedule),
            mock.patch.object(pb, "store_project_secrets", new=mock.AsyncMock()),
            mock.patch.object(pb, "audit_studio_action", new=mock.AsyncMock()),
            mock.patch.object(pb, "invalidate_service_key_cache", invalidate),
            mock.patch.object(pb, "_schedule_service_key_cache_reconciliation") as schedule_reconcile,
            mock.patch.object(pb.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            await pb._rotate_project_key_background(job_id, PROJECT_NAME, uuid.uuid4(), trigger="manual")

        self.assertEqual(invalidate.await_count, 2)
        schedule_reconcile.assert_called_once_with(project_id, 9)
        self.assertEqual(statuses[-1], ("failed", "service_key_cache_invalidation_failed"))

    async def test_reconciler_retries_until_success_and_stops_when_superseded(self) -> None:
        from app import project_backgrounds as pb

        project_id = uuid.uuid4()

        class FakePool:
            def __init__(self, row):
                self.row = row

            async def fetchrow(self, query, *args):
                return self.row

        invalidate = mock.AsyncMock(side_effect=[RuntimeError("still down"), None])
        with (
            mock.patch.object(
                pb,
                "get_pool",
                new=mock.AsyncMock(return_value=FakePool({"public_ref": PUBLIC_REF, "project_key_version": 9})),
            ),
            mock.patch.object(pb, "invalidate_service_key_cache", invalidate),
            mock.patch.object(pb.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            await pb._reconcile_service_key_cache_until_done(project_id, 9, initial_delay=0.1)
        self.assertEqual(invalidate.await_count, 2)

        invalidate_superseded = mock.AsyncMock()
        with (
            mock.patch.object(
                pb,
                "get_pool",
                new=mock.AsyncMock(return_value=FakePool({"public_ref": PUBLIC_REF, "project_key_version": 10})),
            ),
            mock.patch.object(pb, "invalidate_service_key_cache", invalidate_superseded),
            mock.patch.object(pb.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            await pb._reconcile_service_key_cache_until_done(project_id, 9, initial_delay=0.1)
        invalidate_superseded.assert_not_awaited()


class ProjectsEnqueueCompensationTest(unittest.IsolatedAsyncioTestCase):
    def _make_pool(self):
        executes: list[tuple[str, tuple]] = []

        class FakeTx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        class FakeConn:
            def transaction(self):
                return FakeTx()

            async def execute(self, query, *args):
                executes.append((query, args))
                return "UPDATE 1"

            async def fetchval(self, query, *args):
                return None

        conn = FakeConn()

        class FakeAcquire:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        class FakePool:
            def acquire(self):
                return FakeAcquire()

        return FakePool(), executes

    async def test_create_project_rolls_back_and_fails_job_on_enqueue_error(self) -> None:
        from fastapi import HTTPException
        from app.routers import projects as router
        from app.schemas import NewProject

        pool, executes = self._make_pool()
        job_id = str(uuid.uuid4())
        user = {"db_user_id": uuid.uuid4(), "is_global_admin": False}
        with (
            mock.patch.object(router, "resolve_authenticated_user", new=mock.AsyncMock(return_value=user)),
            mock.patch.object(router, "_create_project_job", new=mock.AsyncMock(return_value=job_id)),
            mock.patch.object(router, "_enqueue_project_action", new=mock.AsyncMock(side_effect=RuntimeError("queue down"))),
            mock.patch.object(router, "rollback_project_from_db", new=mock.AsyncMock(return_value=True)) as rollback,
        ):
            with self.assertRaises(HTTPException) as ctx:
                await router.create_project(NewProject(name=PROJECT_NAME), object(), pool)

        self.assertEqual(ctx.exception.status_code, 503)
        rollback.assert_awaited_once()
        self.assertEqual(rollback.await_args.args[1], PROJECT_NAME)
        self.assertTrue(any("queue_submit_failed" in q and "status = 'queued'" in q for q, _ in executes))

    async def test_duplicate_project_rolls_back_and_fails_job_on_enqueue_error(self) -> None:
        from fastapi import HTTPException
        from app.routers import projects as router
        from app.schemas import DuplicateProject

        pool, executes = self._make_pool()
        job_id = str(uuid.uuid4())
        user = {"db_user_id": uuid.uuid4(), "is_global_admin": False}
        orig_row = {"id": uuid.uuid4(), "tenant_uuid": uuid.uuid4(), "name": "orig_proj"}
        with (
            mock.patch.object(router, "resolve_authenticated_user", new=mock.AsyncMock(return_value=user)),
            mock.patch.object(router, "get_public_project_row", new=mock.AsyncMock(return_value=orig_row)),
            mock.patch.object(router, "ensure_project_member_access", new=mock.AsyncMock()),
            mock.patch.object(router, "copy_project_access_policy", new=mock.AsyncMock()),
            mock.patch.object(router, "copy_mailer_templates", new=mock.AsyncMock()),
            mock.patch.object(router, "_create_project_job", new=mock.AsyncMock(return_value=job_id)),
            mock.patch.object(router, "_enqueue_project_action", new=mock.AsyncMock(side_effect=RuntimeError("queue down"))),
            mock.patch.object(router, "rollback_project_from_db", new=mock.AsyncMock(return_value=True)) as rollback,
        ):
            with self.assertRaises(HTTPException) as ctx:
                await router.duplicate_project(
                    DuplicateProject(original_public_ref=PUBLIC_REF, new_name="dup_proj", copy_data=False),
                    object(),
                    pool,
                )

        self.assertEqual(ctx.exception.status_code, 503)
        rollback.assert_awaited_once()
        self.assertEqual(rollback.await_args.args[1], "dup_proj")
        self.assertTrue(any("queue_submit_failed" in q and "status = 'queued'" in q for q, _ in executes))

    async def test_delete_project_marks_job_failed_without_deleting_row_on_enqueue_error(self) -> None:
        from fastapi import HTTPException
        from app.routers import projects as router

        pool, executes = self._make_pool()
        job_id = str(uuid.uuid4())
        user = {"db_user_id": uuid.uuid4(), "is_global_admin": True}
        proj_id = uuid.uuid4()
        row = {"id": proj_id, "tenant_uuid": proj_id, "name": PROJECT_NAME}
        with (
            mock.patch.object(router, "resolve_authenticated_user", new=mock.AsyncMock(return_value=user)),
            mock.patch.object(router, "get_public_project_row", new=mock.AsyncMock(return_value=row)),
            mock.patch.object(router, "consume_step_up_grant", new=mock.AsyncMock()),
            mock.patch.object(router, "_create_project_job", new=mock.AsyncMock(return_value=job_id)),
            mock.patch.object(router, "_enqueue_project_action", new=mock.AsyncMock(side_effect=RuntimeError("queue down"))),
            mock.patch.object(router, "rollback_project_from_db", new=mock.AsyncMock()) as rollback,
        ):
            with self.assertRaises(HTTPException) as ctx:
                await router.delete_project(PUBLIC_REF, object(), "token", pool)

        self.assertEqual(ctx.exception.status_code, 503)
        rollback.assert_not_awaited()
        self.assertTrue(any("queue_submit_failed" in q and "status = 'queued'" in q for q, _ in executes))


if __name__ == "__main__":
    unittest.main()
