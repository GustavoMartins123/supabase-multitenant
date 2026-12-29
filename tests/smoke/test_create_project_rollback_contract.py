from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
GENERATE_IMPL = (
    ROOT / "servidor" / "generateProject" / "lib" / "generate_project_impl.sh"
)
DUPLICATE_IMPL = (
    ROOT / "servidor" / "generateProject" / "lib" / "duplicate_project_impl.sh"
)
COMMANDS = ROOT / "servidor" / "host-agent" / "hostagent" / "commands.py"
API_MAIN = ROOT / "servidor" / "api-internal" / "app" / "main.py"
API_BACKGROUNDS = ROOT / "servidor" / "api-internal" / "app" / "project_backgrounds.py"


class CreateRollbackContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.generate = GENERATE_IMPL.read_text(encoding="utf-8")
        self.duplicate = DUPLICATE_IMPL.read_text(encoding="utf-8")

    def test_drop_database_is_not_batched_with_terminate(self) -> None:
        broken_shape = (
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = '$CREATED_DB' AND pid <> pg_backend_pid(); "
            "DROP DATABASE"
        )
        self.assertNotIn(broken_shape, self.generate)
        self.assertNotIn("; DROP DATABASE IF EXISTS $NEW_DB;", self.duplicate)
        self.assertIn('"DROP DATABASE IF EXISTS \\"$db\\";"', self.generate)
        self.assertIn('"DROP DATABASE IF EXISTS \\"$NEW_DB\\";"', self.duplicate)

    def test_rollback_is_verified_and_reported(self) -> None:
        self.assertIn("HOST_AGENT_ROLLBACK_COMPLETE=1", self.generate)
        self.assertIn("HOST_AGENT_ROLLBACK_FAILED=1", self.generate)
        self.assertIn("SELECT count(*) FROM pg_database", self.generate)
        self.assertIn("pg_drop_replication_slot", self.generate)
        self.assertIn("ALLOW_CONNECTIONS false", self.generate)

    def test_failed_create_can_recover_known_stale_state(self) -> None:
        self.assertIn("cleanup_stale_state", self.generate)
        self.assertIn("STALE_TENANT_UUIDS", self.generate)
        self.assertIn("HOST_AGENT_STALE_STATE_RECOVERED=1", self.generate)

    def test_create_emits_incremental_progress_markers(self) -> None:
        source = COMMANDS.read_text(encoding="utf-8")
        expected = {
            "files_rendered",
            "database_created",
            "realtime_created",
            "supavisor_created",
            "storage_tenant_created",
            "storage_credentials_created",
            "services_started",
            "storage_verified",
        }
        for marker in expected:
            with self.subTest(marker=marker):
                self.assertIn(f"HOST_AGENT_PROGRESS=create:{marker}", self.generate)
                self.assertIn(f'"HOST_AGENT_PROGRESS=create:{marker}"', source)

    def test_running_create_reattaches_after_api_restart(self) -> None:
        source = API_MAIN.read_text(encoding="utf-8")
        self.assertIn(
            'RECOVERABLE_RUNNING_ACTIONS = IDEMPOTENT_ACTIONS | {"create", "rotate_key"}',
            source,
        )
        self.assertIn("reuse_terminal=True", source)

    def test_create_worker_imports_the_cryptographic_token_generator(self) -> None:
        source = API_BACKGROUNDS.read_text(encoding="utf-8")
        create_worker = source[source.index("async def _provision_and_store_keys"):]

        self.assertIn("import secrets", source)
        self.assertIn("secrets.token_hex(32)", create_worker)

    def _bash_executable(self) -> str:
        if sys.platform == "win32":
            git_bash = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                return str(git_bash)
        bash = shutil.which("bash")
        self.assertIsNotNone(bash, "bash executable is required for rollback behavior tests")
        assert bash is not None
        return bash

    def _extract_shell_function(self, source: str, name: str) -> str:
        marker = f"{name}() {{"
        start = source.index(marker)
        depth = 0
        for index in range(start, len(source)):
            char = source[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return source[start : index + 1]
        raise AssertionError(f"Unclosed shell function: {name}")

    def _run_rollback_harness(self, *, fail_storage_delete: bool) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory(prefix="create-rollback-") as tmp:
            root = pathlib.Path(tmp)
            tx_dir = root / "tx"
            out_dir = root / "project"
            tx_dir.mkdir()
            out_dir.mkdir()
            log_file = root / "actions.log"
            drop_fn = self._extract_shell_function(self.generate, "drop_project_database")
            rollback_fn = self._extract_shell_function(self.generate, "rollback_transaction")
            delete_api_fn = self._extract_shell_function(self.generate, "delete_tenant_api")
            delete_meta_fn = self._extract_shell_function(self.generate, "delete_tenant_metadata")
            script = "\n".join(
                [
                    "set -Eeuo pipefail",
                    'MAIN_SHELL_PID="$BASHPID"',
                    'PROJECT_ID="demo_project"',
                    f'TRANSACTION_DIR="{tx_dir.as_posix()}"',
                    f'OUT_DIR="{out_dir.as_posix()}"',
                    f'LOG_FILE="{log_file.as_posix()}"',
                    f'CREATED_DIRS=("{out_dir.as_posix()}")',
                    'CREATED_DB="_supabase_demo_project"',
                    'CREATED_SERVICE_ROLES_UUID="11111111-1111-4111-8111-111111111111"',
                    'CREATED_REALTIME_TENANT="rt-uuid"',
                    'CREATED_SUPAVISOR_TENANT="sup-uuid"',
                    'CREATED_STORAGE_TENANT="st-uuid"',
                    'GLOBAL_SERVICE_ROLE_TOKEN="tok"',
                    'COMPOSE_STARTED=1',
                    'FUNCTIONS_CONFIG_LOCKED=1',
                    'declare -A FUNCTIONS_WITHDRAWN=([demo_project]=1)',
                    'protected_database_assert_droppable() { printf "protect:%s\\n" "$1" >> "$LOG_FILE"; }',
                    'drop_project_replication_slots() { printf "drop_slots:%s\\n" "$1" >> "$LOG_FILE"; }',
                    'functions_config_withdraw() { printf "functions_withdraw:%s\\n" "$1" >> "$LOG_FILE"; }',
                    'drop_tenant_service_roles() { printf "drop_roles:%s\\n" "$1" >> "$LOG_FILE"; }',
                    (
                        'storage_delete_tenant() { printf "storage_delete:%s\\n" "$1" >> "$LOG_FILE"; return 1; }'
                        if fail_storage_delete
                        else 'storage_delete_tenant() { printf "storage_delete:%s\\n" "$1" >> "$LOG_FILE"; return 0; }'
                    ),
                    'docker() {',
                    '  if [[ "$1" == "compose" ]]; then',
                    '    printf "compose:%s\\n" "$*" >> "$LOG_FILE"',
                    '    return 0',
                    '  fi',
                    '  if [[ "$1" == "exec" && "$2" == "supabase-db" ]]; then',
                    '    printf "psql:%s\\n" "$*" >> "$LOG_FILE"',
                    '    if [[ "$*" == *"SELECT count(*) FROM pg_database"* ]]; then',
                    '      printf "0\\n"',
                    '    fi',
                    '    return 0',
                    '  fi',
                    '  if [[ "$1" == "exec" && "$3" == "curl" ]]; then',
                    '    printf "api_delete:%s\\n" "$2" >> "$LOG_FILE"',
                    '    printf "204"',
                    '    return 0',
                    '  fi',
                    '  return 1',
                    '}',
                    delete_api_fn,
                    delete_meta_fn,
                    drop_fn,
                    rollback_fn,
                    f'rollback_transaction {7 if fail_storage_delete else 42}',
                ]
            )
            completed = subprocess.run(
                [self._bash_executable(), "-c", script],
                capture_output=True,
                text=True,
                timeout=30,
            )
            actions = log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []
            completed.stdout = completed.stdout + "\n__ACTIONS__\n" + "\n".join(actions)
            completed.args = {
                "tx_exists": tx_dir.exists(),
                "out_exists": out_dir.exists(),
            }
            return completed

    def test_rollback_transaction_cleans_all_registered_resources_in_order(self) -> None:
        result = self._run_rollback_harness(fail_storage_delete=False)
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        output, actions_raw = result.stdout.split("\n__ACTIONS__\n", 1)
        actions = actions_raw.splitlines()
        self.assertIn("HOST_AGENT_ROLLBACK_COMPLETE=1", output)
        self.assertNotIn("HOST_AGENT_ROLLBACK_FAILED=1", output)
        self.assertFalse(result.args["tx_exists"])
        self.assertFalse(result.args["out_exists"])
        self.assertIn("functions_withdraw:demo_project", actions)
        self.assertIn("api_delete:supabase-pooler", actions)
        self.assertIn("api_delete:realtime-dev.supabase-realtime", actions)
        self.assertIn("storage_delete:st-uuid", actions)
        self.assertIn("drop_slots:demo_project", actions)
        self.assertIn("drop_roles:11111111-1111-4111-8111-111111111111", actions)
        psql_actions = [line for line in actions if line.startswith("psql:")]
        self.assertTrue(any("ALLOW_CONNECTIONS false" in line for line in psql_actions))
        self.assertTrue(any('DROP DATABASE IF EXISTS "_supabase_demo_project";' in line for line in psql_actions))
        for line in psql_actions:
            if "DROP DATABASE" in line:
                self.assertNotIn("pg_terminate_backend", line)

    def test_rollback_transaction_preserves_db_and_dirs_when_storage_delete_fails(self) -> None:
        result = self._run_rollback_harness(fail_storage_delete=True)
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
        output, actions_raw = result.stdout.split("\n__ACTIONS__\n", 1)
        actions = actions_raw.splitlines()
        self.assertIn("HOST_AGENT_ROLLBACK_FAILED=1", result.stderr)
        self.assertNotIn("HOST_AGENT_ROLLBACK_COMPLETE=1", output)
        self.assertFalse(result.args["tx_exists"])
        self.assertTrue(result.args["out_exists"])
        self.assertIn("storage_delete:st-uuid", actions)
        self.assertFalse(any("DROP DATABASE" in line for line in actions))
        self.assertFalse(any(line.startswith("drop_roles:") for line in actions))


if __name__ == "__main__":
    unittest.main()
