"""Behavioral tests for rollback propagation, safe deletion, and boot sync isolation."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
READER_HELPER = ROOT / "servidor" / "generateProject" / "lib" / "tenant_reader_role.sh"
DELETE_STORAGE_SCRIPT = ROOT / "servidor" / "generateProject" / "delete_storage_tenant.sh"
START_SCRIPT = ROOT / "start.sh"

sys.path.insert(0, str(API_ROOT))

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

import app.project_backgrounds as backgrounds  # noqa: E402
from app.project_deletion import ProjectDeletionError  # noqa: E402
from app.project_identity import ProjectIdentityError  # noqa: E402


def _resolve_bash() -> str:
    if sys.platform == "linux":
        found = shutil.which("bash")
        if found:
            return found
    for candidate in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    found = shutil.which("bash")
    if found:
        return found
    raise RuntimeError("bash executable is required for behavioral shell tests")


def _bash_path(path: Path) -> str:
    resolved = path.resolve().as_posix()
    if sys.platform == "win32" and len(resolved) >= 3 and resolved[1] == ":":
        drive = resolved[0].lower()
        return f"/{drive}{resolved[2:]}"
    return resolved


class TenantReaderRollbackBehaviorTest(unittest.TestCase):
    def _run_bash(self, script: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        bash = _resolve_bash()
        run_env = os.environ.copy()
        if env:
            run_env.update(env)
        return subprocess.run(
            [bash, "-c", script],
            capture_output=True,
            text=True,
            env=run_env,
        )

    def test_tenant_reader_error_triggers_err_trap_rollback(self) -> None:
        helper_path = _bash_path(READER_HELPER)
        with tempfile.TemporaryDirectory() as tmp:
            marker = _bash_path(Path(tmp) / "rollback_ran")
            script = f"""
set -Eeuo pipefail
rollback() {{
  local status="$?"
  trap - ERR
  echo "rolled_back:$status" > "{marker}"
  exit "$status"
}}
trap rollback ERR
source "{helper_path}"
tenant_reader_error "simulated reader failure"
echo "should_not_reach"
"""
            proc = self._run_bash(script)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("should_not_reach", proc.stdout)
            self.assertIn("simulated reader failure", proc.stderr)
            self.assertEqual(Path(tmp, "rollback_ran").read_text(encoding="utf-8").strip(), "rolled_back:1")

    def test_missing_password_triggers_rollback_without_invoking_docker(self) -> None:
        helper_path = _bash_path(READER_HELPER)
        with tempfile.TemporaryDirectory() as tmp:
            marker = _bash_path(Path(tmp) / "rollback_ran")
            docker_marker = _bash_path(Path(tmp) / "docker_called")
            script = f"""
set -Eeuo pipefail
docker() {{
  echo "called" >> "{docker_marker}"
  return 0
}}
rollback() {{
  local status="$?"
  trap - ERR
  echo "rolled_back:$status" > "{marker}"
  exit "$status"
}}
trap rollback ERR
unset PLATFORM_READER_DB_PASSWORD
source "{helper_path}"
provision_platform_reader_role
echo "should_not_reach"
"""
            proc = self._run_bash(script)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("should_not_reach", proc.stdout)
            self.assertFalse(Path(tmp, "docker_called").exists())
            self.assertEqual(Path(tmp, "rollback_ran").read_text(encoding="utf-8").strip(), "rolled_back:1")

    def test_missing_password_with_errexit_off_still_stops_and_rolls_back(self) -> None:
        helper_path = _bash_path(READER_HELPER)
        with tempfile.TemporaryDirectory() as tmp:
            marker = _bash_path(Path(tmp) / "rollback_ran")
            docker_marker = _bash_path(Path(tmp) / "docker_called")
            script = f"""
set +e
docker() {{
  echo "called" >> "{docker_marker}"
  return 0
}}
rollback() {{
  local status="$?"
  trap - ERR
  echo "rolled_back:$status" > "{marker}"
  exit "$status"
}}
trap rollback ERR
unset PLATFORM_READER_DB_PASSWORD
source "{helper_path}"
provision_platform_reader_role
echo "after_failure:$?"
"""
            proc = self._run_bash(script)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(Path(tmp, "docker_called").exists())
            self.assertTrue(Path(tmp, "rollback_ran").is_file())

    def test_psql_and_wait_failures_trigger_rollback(self) -> None:
        helper_path = _bash_path(READER_HELPER)
        valid_pwd = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            marker = _bash_path(Path(tmp) / "rollback_role")
            script_role = f"""
set -Eeuo pipefail
PLATFORM_READER_DB_PASSWORD="{valid_pwd}"
docker() {{ return 42; }}
rollback() {{
  local status="$?"
  trap - ERR
  echo "rolled_back:$status" > "{marker}"
  exit "$status"
}}
trap rollback ERR
source "{helper_path}"
provision_platform_reader_role
"""
            proc_role = self._run_bash(script_role)
            self.assertNotEqual(proc_role.returncode, 0)
            self.assertIn("falha ao provisionar a role platform_reader", proc_role.stderr)
            self.assertTrue(Path(tmp, "rollback_role").is_file())

            marker_grant = _bash_path(Path(tmp) / "rollback_grant")
            script_grant = f"""
set -Eeuo pipefail
PLATFORM_READER_WAIT_TIMEOUT=0
docker() {{ return 1; }}
rollback() {{
  local status="$?"
  trap - ERR
  echo "rolled_back:$status" > "{marker_grant}"
  exit "$status"
}}
trap rollback ERR
source "{helper_path}"
grant_platform_reader_on_tenant "_supabase_demo"
"""
            proc_grant = self._run_bash(script_grant)
            self.assertNotEqual(proc_grant.returncode, 0)
            self.assertIn("auth.sessions nao apareceu", proc_grant.stderr)
            self.assertTrue(Path(tmp, "rollback_grant").is_file())

    def test_delete_storage_tenant_validates_control_plane_when_env_missing(self) -> None:
        script_path = _bash_path(DELETE_STORAGE_SCRIPT)
        tenant_id = "11111111-2222-4333-8444-555555555555"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts_dir = root / "generateProject"
            lib_dir = scripts_dir / "lib"
            lib_dir.mkdir(parents=True)
            (root / "projects" / "demo_proj").mkdir(parents=True)
            (root / ".env").write_text("POSTGRES_USER=postgres\nPOSTGRES_DB=postgres\n", encoding="utf-8")
            shutil.copy2(DELETE_STORAGE_SCRIPT, scripts_dir / "delete_storage_tenant.sh")
            (lib_dir / "functions_config.sh").write_text(
                "functions_config_lock() { return 0; }\nfunctions_config_withdraw() { return 0; }\n",
                encoding="utf-8",
            )
            (lib_dir / "storage_multitenant.sh").write_text(
                """
storage_validate_tenant_id() { [[ "$1" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]; }
storage_assert_project_identity() { [[ "${FAKE_CP_TENANT:-}" == "$2" ]]; }
storage_wait_global() { return 0; }
storage_delete_tenant_registry() { return 0; }
storage_remove_tenant_namespace() { return 0; }
storage_assert_tenant_absent() { return 0; }
""",
                encoding="utf-8",
            )
            copied = _bash_path(scripts_dir / "delete_storage_tenant.sh")
            ok_proc = self._run_bash(f'bash "{copied}" demo_proj "{tenant_id}"', env={"FAKE_CP_TENANT": tenant_id})
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            self.assertIn("ambiente do projeto ausente", ok_proc.stderr)

            bad_proc = self._run_bash(
                f'bash "{copied}" demo_proj "{tenant_id}"',
                env={"FAKE_CP_TENANT": "99999999-2222-4333-8444-555555555555"},
            )
            self.assertNotEqual(bad_proc.returncode, 0)
            self.assertIn("diverge do control plane", bad_proc.stderr)

            (root / "projects" / "demo_proj" / ".env").write_text(
                "PROJECT_UUID=aaaaaaaa-2222-4333-8444-555555555555\n",
                encoding="utf-8",
            )
            mismatch_proc = self._run_bash(
                f'bash "{copied}" demo_proj "{tenant_id}"',
                env={"FAKE_CP_TENANT": tenant_id},
            )
            self.assertNotEqual(mismatch_proc.returncode, 0)
            self.assertIn("nao pertence ao projeto solicitado", mismatch_proc.stderr)

    def test_start_sh_sync_block_survives_withdrawn_project_and_fails_on_global_corruption(self) -> None:
        start_source = START_SCRIPT.read_text(encoding="utf-8")
        block_start = start_source.index('functions_sync_stderr="$(mktemp)"')
        block_end = start_source.index('\nrm -f "$functions_sync_stderr"\n', block_start) + len('\nrm -f "$functions_sync_stderr"\n')
        snippet = start_source[block_start:block_end]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "servidor" / "generateProject"
            scripts.mkdir(parents=True)
            shutil.copy2(ROOT / "servidor" / "generateProject" / "functions_config.py", scripts / "functions_config.py")
            shutil.copy2(ROOT / "servidor" / "generateProject" / "functions_network.py", scripts / "functions_network.py")
            for ref, public_ref in (("test_alpha", "a" * 20), ("test_beta", "b" * 20)):
                proj = root / "servidor" / "projects" / ref
                proj.mkdir(parents=True)
                (proj / ".env").write_text(
                    f"PROJECT_ID={ref}\n"
                    "PROJECT_UUID=11111111-1111-4111-8111-111111111111\n"
                    f"PROJECT_PUBLIC_REF={public_ref}\n"
                    f"ANON_KEY_PROJETO=anon-{ref}\n"
                    f"SERVICE_ROLE_KEY_PROJETO=service-{ref}\n"
                    f"JWT_SECRET_PROJETO=jwt-{ref}\n",
                    encoding="utf-8",
                )
            locks = root / "servidor" / ".functions-locks"
            locks.mkdir(parents=True)
            (locks / "test_alpha.withdrawn").write_text("lifecycle-in-progress\n", encoding="utf-8")
            root_bash = _bash_path(root)
            python_bash = _bash_path(Path(sys.executable))
            wrapper = f"""
set -euo pipefail
ROOT_DIR="{root_bash}"
die() {{ echo "Erro: $*" >&2; exit 1; }}
python3() {{ "{python_bash}" "$@"; }}
{snippet}
echo "BOOT_CONTINUED=1"
"""
            if sys.platform != "linux":
                return_code = subprocess.run(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--pull=never",
                        "--entrypoint",
                        "bash",
                        "--mount",
                        f"type=bind,src={root.resolve()},dst=/fixture",
                        "servidor-projects-api:latest",
                        "-c",
                        f'set -euo pipefail; ROOT_DIR=/fixture; die() {{ echo "Erro: $*" >&2; exit 1; }}; {snippet}; echo "BOOT_CONTINUED=1"',
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(return_code.returncode, 0, return_code.stderr)
                self.assertIn("BOOT_CONTINUED=1", return_code.stdout)
                self.assertIn("AVISO:", return_code.stderr)
                self.assertIn("test_alpha", return_code.stderr)
                self.assertFalse((root / "servidor" / ".functions-tenants" / "test_alpha.json").exists())
                self.assertTrue((root / "servidor" / ".functions-tenants" / "test_beta.json").is_file())

                (root / "servidor" / ".functions-tenants" / "unexpected_dir").mkdir()
                fatal = subprocess.run(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--pull=never",
                        "--entrypoint",
                        "bash",
                        "--mount",
                        f"type=bind,src={root.resolve()},dst=/fixture",
                        "servidor-projects-api:latest",
                        "-c",
                        f'set -euo pipefail; ROOT_DIR=/fixture; die() {{ echo "Erro: $*" >&2; exit 1; }}; {snippet}; echo "BOOT_CONTINUED=1"',
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(fatal.returncode, 0)
                self.assertNotIn("BOOT_CONTINUED=1", fatal.stdout)
                self.assertTrue((root / "servidor" / ".functions-tenants" / "test_beta.json").is_file())
            else:
                ok_proc = self._run_bash(wrapper)
                self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
                self.assertIn("BOOT_CONTINUED=1", ok_proc.stdout)
                self.assertIn("AVISO:", ok_proc.stderr)
                self.assertFalse((root / "servidor" / ".functions-tenants" / "test_alpha.json").exists())
                self.assertTrue((root / "servidor" / ".functions-tenants" / "test_beta.json").is_file())

                (root / "servidor" / ".functions-tenants" / "unexpected_dir").mkdir()
                fatal = self._run_bash(wrapper)
                self.assertNotEqual(fatal.returncode, 0)
                self.assertNotIn("BOOT_CONTINUED=1", fatal.stdout)
                self.assertTrue((root / "servidor" / ".functions-tenants" / "test_beta.json").is_file())


class _FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeControlPlaneConn:
    def __init__(self, pool: "_FakeDeletePool") -> None:
        self.pool = pool

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction()

    async def fetchval(self, query: str, *args: object):
        if "FROM projects WHERE name = $1" in query:
            return self.pool.project_row["id"] if self.pool.project_row else None
        raise AssertionError(f"Unexpected fetchval: {query}")

    async def execute(self, query: str, *args: object) -> str:
        self.pool.control_plane_executes.append((query, args))
        if "DELETE FROM projects" in query:
            self.pool.project_row = None
        return "DELETE 1"


class _FakeAcquire:
    def __init__(self, conn: _FakeControlPlaneConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeControlPlaneConn:
        return self._conn

    async def __aexit__(self, *exc):
        return False


class _FakeDeletePool:
    def __init__(
        self,
        *,
        project_id: uuid.UUID,
        name: str,
        tenant_uuid: uuid.UUID,
        public_ref: str,
        job_id: uuid.UUID,
        prior_storage_done: bool = False,
    ) -> None:
        self.project_row: dict[str, object] | None = {
            "id": project_id,
            "name": name,
            "tenant_uuid": tenant_uuid,
            "public_ref": public_ref,
        }
        self.job_row = {
            "created_by": uuid.uuid4(),
            "project_uuid": project_id,
            "payload": json.dumps({"tenant_uuid": str(tenant_uuid)}),
        }
        self.prior_storage_done = prior_storage_done
        self.control_plane_executes: list[tuple[str, tuple[object, ...]]] = []
        self.conn = _FakeControlPlaneConn(self)

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.conn)

    async def fetchrow(self, query: str, *args: object):
        if "FROM jobs WHERE job_id = $1" in query:
            return self.job_row
        if "FROM projects WHERE name = $1" in query:
            return self.project_row
        raise AssertionError(f"Unexpected fetchrow: {query}")

    async def fetchval(self, query: str, *args: object):
        if "FROM host_agent_commands" in query:
            return 1 if self.prior_storage_done else None
        raise AssertionError(f"Unexpected pool.fetchval: {query}")


class _FakeAdminConn:
    def __init__(self, *, db_exists: bool = False, supavisor_exists: bool = False) -> None:
        self.db_exists = db_exists
        self.supavisor_exists = supavisor_exists
        self.executes: list[tuple[str, tuple[object, ...]]] = []

    async def execute(self, query: str, *args: object) -> str:
        self.executes.append((query, args))
        return "DELETE 0"

    async def fetchval(self, query: str, *args: object):
        if "FROM pg_database" in query:
            return 1 if self.db_exists else None
        if "FROM _supavisor." in query:
            return 1 if self.supavisor_exists else None
        return None


class SafeProjectDeletionBehaviorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.projects_root = Path(self.tmp.name) / "projects"
        self.projects_root.mkdir(parents=True)
        self.project_name = "demo_proj"
        self.project_id = uuid.uuid4()
        self.tenant_uuid = uuid.uuid4()
        self.public_ref = "abcdefghijklmnopqrst"
        self.job_id = str(uuid.uuid4())
        self.project_dir = self.projects_root / self.project_name
        self.project_dir.mkdir()
        (self.project_dir / ".env").write_text(
            f"PROJECT_ID={self.project_name}\n"
            f"PROJECT_UUID={self.tenant_uuid}\n"
            f"PROJECT_PUBLIC_REF={self.public_ref}\n",
            encoding="utf-8",
        )
        (self.project_dir / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

    def _run_delete_patches(
        self,
        *,
        commands_log: list[str],
        invalidated: list[str],
        slot_errors: list[str] | None = None,
        storage_status: str = "done",
        files_status: str = "done",
        invalidate_exc: Exception | None = None,
        drop_db_exc: Exception | None = None,
        admin_conn: _FakeAdminConn | None = None,
    ):
        admin = admin_conn or _FakeAdminConn()

        @contextlib.asynccontextmanager
        async def _global_admin():
            yield admin

        async def _agent(pool, *, job_id, command, project, project_uuid, requested_by, args=None, reuse_terminal=False, on_progress=None):
            commands_log.append(command)
            if command == "delete_project_files" and files_status == "done":
                shutil.rmtree(self.project_dir, ignore_errors=True)
            status = "done"
            if command == "delete_project_storage":
                status = storage_status
            elif command == "delete_project_files":
                status = files_status
            return {
                "status": status,
                "message": f"{command} {status}",
                "stderr_tail": "" if status == "done" else f"{command} failed",
                "error_code": None if status == "done" else f"{command}_failed",
                "result": {},
            }

        async def _noop(*args, **kwargs):
            return None

        async def _slots(conn, project_name):
            return list(slot_errors or [])

        async def _drop_db(conn, db_name):
            commands_log.append("drop_database_force")
            if drop_db_exc is not None:
                raise drop_db_exc

        async def _drop_roles(conn, tenant_uuid):
            commands_log.append("drop_tenant_service_roles")

        async def _invalidate(ref: str):
            if invalidate_exc is not None:
                raise invalidate_exc
            invalidated.append(ref)

        return [
            mock.patch.object(backgrounds, "PROJECTS_ROOT", self.projects_root),
            mock.patch.object(backgrounds, "_set_job_status", _noop),
            mock.patch.object(backgrounds, "run_host_agent_command_for_job", _agent),
            mock.patch.object(backgrounds, "global_admin_connection", _global_admin),
            mock.patch.object(backgrounds, "build_global_delete_token", lambda issuer: "tok"),
            mock.patch.object(backgrounds, "build_realtime_delete_token", lambda env: "tok"),
            mock.patch.object(backgrounds, "terminate_supavisor_pools", _noop),
            mock.patch.object(backgrounds, "delete_realtime_tenant", _noop),
            mock.patch.object(backgrounds, "delete_supavisor_tenant", _noop),
            mock.patch.object(backgrounds, "drain_database_connections", _noop),
            mock.patch.object(backgrounds, "drop_supabase_replication_slots", _slots),
            mock.patch.object(backgrounds, "drop_database_force", _drop_db),
            mock.patch.object(backgrounds, "drop_tenant_service_roles", _drop_roles),
            mock.patch.object(backgrounds, "invalidate_studio_context_cache", _invalidate),
            mock.patch.object(backgrounds.asyncio, "sleep", _noop),
        ]

    async def test_partial_failure_preserves_env_files_and_db_row_then_retry_completes(self) -> None:
        pool = _FakeDeletePool(
            project_id=self.project_id,
            name=self.project_name,
            tenant_uuid=self.tenant_uuid,
            public_ref=self.public_ref,
            job_id=uuid.UUID(self.job_id),
        )
        for label, patch_kwargs in (
            ("slots", {"slot_errors": ["slot busy"]}),
            ("storage", {"storage_status": "failed"}),
            ("database", {"drop_db_exc": RuntimeError("db locked")}),
        ):
            with self.subTest(failure=label):
                commands: list[str] = []
                invalidated: list[str] = []
                with contextlib.ExitStack() as stack:
                    for p in self._run_delete_patches(commands_log=commands, invalidated=invalidated, **patch_kwargs):
                        stack.enter_context(p)
                    with self.assertRaises(ProjectDeletionError):
                        await backgrounds._delete_project_impl(self.project_name, pool, current_job_id=self.job_id)
                self.assertNotIn("delete_project_files", commands)
                self.assertTrue((self.project_dir / ".env").is_file())
                self.assertTrue((self.project_dir / "docker-compose.yml").is_file())
                self.assertIsNotNone(pool.project_row)
                self.assertEqual(pool.control_plane_executes, [])
                self.assertEqual(invalidated, [])

        retry_commands: list[str] = []
        retry_invalidated: list[str] = []
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(commands_log=retry_commands, invalidated=retry_invalidated):
                stack.enter_context(p)
            result = await backgrounds._delete_project_impl(self.project_name, pool, current_job_id=self.job_id)
        self.assertTrue(result["success"])
        self.assertLess(retry_commands.index("drop_database_force"), retry_commands.index("delete_project_files"))
        self.assertLess(retry_commands.index("drop_tenant_service_roles"), retry_commands.index("delete_project_files"))
        self.assertFalse(self.project_dir.exists())
        self.assertIsNone(pool.project_row)
        self.assertEqual(retry_invalidated, [self.public_ref])

    async def test_retry_with_missing_env_uses_control_plane_metadata(self) -> None:
        shutil.rmtree(self.project_dir)
        pool_done = _FakeDeletePool(
            project_id=self.project_id,
            name=self.project_name,
            tenant_uuid=self.tenant_uuid,
            public_ref=self.public_ref,
            job_id=uuid.UUID(self.job_id),
            prior_storage_done=True,
        )
        commands: list[str] = []
        invalidated: list[str] = []
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(commands_log=commands, invalidated=invalidated):
                stack.enter_context(p)
            result = await backgrounds._delete_project_impl(self.project_name, pool_done, current_job_id=self.job_id)
        self.assertTrue(result["success"])
        self.assertNotIn("delete_project_storage", commands)
        self.assertIn("delete_project_files", commands)
        self.assertIsNone(pool_done.project_row)
        self.assertEqual(invalidated, [self.public_ref])

        pool_unknown = _FakeDeletePool(
            project_id=self.project_id,
            name=self.project_name,
            tenant_uuid=self.tenant_uuid,
            public_ref=self.public_ref,
            job_id=uuid.UUID(self.job_id),
            prior_storage_done=False,
        )
        commands_unknown: list[str] = []
        invalidated_unknown: list[str] = []
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(
                commands_log=commands_unknown,
                invalidated=invalidated_unknown,
                storage_status="failed",
            ):
                stack.enter_context(p)
            with self.assertRaises(ProjectDeletionError):
                await backgrounds._delete_project_impl(self.project_name, pool_unknown, current_job_id=self.job_id)
        self.assertIn("delete_project_storage", commands_unknown)
        self.assertNotIn("delete_project_files", commands_unknown)
        self.assertIsNotNone(pool_unknown.project_row)
        self.assertEqual(invalidated_unknown, [])

    async def test_retry_with_missing_env_and_existing_dir_runs_storage_and_finishes(self) -> None:
        (self.project_dir / ".env").unlink()
        pool = _FakeDeletePool(
            project_id=self.project_id,
            name=self.project_name,
            tenant_uuid=self.tenant_uuid,
            public_ref=self.public_ref,
            job_id=uuid.UUID(self.job_id),
            prior_storage_done=False,
        )
        commands: list[str] = []
        invalidated: list[str] = []
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(
                commands_log=commands,
                invalidated=invalidated,
                invalidate_exc=RuntimeError("openresty unavailable"),
            ):
                stack.enter_context(p)
            result = await backgrounds._delete_project_impl(self.project_name, pool, current_job_id=self.job_id)
        self.assertTrue(result["success"])
        self.assertIn("delete_project_storage", commands)
        self.assertIn("delete_project_files", commands)
        self.assertIsNone(pool.project_row)

    async def test_files_step_failure_and_identity_mismatch_preserve_control_plane(self) -> None:
        pool = _FakeDeletePool(
            project_id=self.project_id,
            name=self.project_name,
            tenant_uuid=self.tenant_uuid,
            public_ref=self.public_ref,
            job_id=uuid.UUID(self.job_id),
        )
        commands: list[str] = []
        invalidated: list[str] = []
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(
                commands_log=commands,
                invalidated=invalidated,
                files_status="failed",
            ):
                stack.enter_context(p)
            with self.assertRaises(ProjectDeletionError):
                await backgrounds._delete_project_impl(self.project_name, pool, current_job_id=self.job_id)
        self.assertIn("delete_project_files", commands)
        self.assertIsNotNone(pool.project_row)
        self.assertEqual(invalidated, [])

        (self.project_dir / ".env").write_text(
            f"PROJECT_ID={self.project_name}\n"
            f"PROJECT_UUID={uuid.uuid4()}\n",
            encoding="utf-8",
        )
        with contextlib.ExitStack() as stack:
            for p in self._run_delete_patches(commands_log=[], invalidated=[]):
                stack.enter_context(p)
            with self.assertRaises(ProjectIdentityError):
                await backgrounds._delete_project_impl(self.project_name, pool, current_job_id=self.job_id)
        self.assertIsNotNone(pool.project_row)


if __name__ == "__main__":
    unittest.main()
