"""Contract checks for PostgreSQL buffer tuning, role timeouts, audit index, and Supavisor pooling."""

from __future__ import annotations

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = ROOT / "servidor"
GENERATE = SERVER / "generateProject"
MIGRATION_0038 = (
    SERVER / "api-internal" / "app" / "migrations" / "0038_db_audit_index_and_role_timeouts.sql"
)


def _db_command_settings(compose_path: pathlib.Path) -> dict[str, str]:
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    cmd = data["services"]["db"]["command"]
    settings: dict[str, str] = {}
    i = 0
    while i < len(cmd):
        if cmd[i] == "-c" and i + 1 < len(cmd):
            key, _, val = str(cmd[i + 1]).partition("=")
            settings[key] = val
            i += 2
        else:
            i += 1
    return settings


class DbRuntimeTuningContractTest(unittest.TestCase):
    def test_postgres_command_buffers_stats_and_archive_mode(self) -> None:
        settings = _db_command_settings(SERVER / "docker-compose.yml")
        self.assertEqual(settings.get("wal_buffers"), "-1")
        self.assertEqual(settings.get("temp_buffers"), "8MB")
        self.assertEqual(settings.get("default_statistics_target"), "100")
        self.assertEqual(settings.get("archive_mode"), "${POSTGRES_ARCHIVE_MODE:-off}")
        self.assertNotIn("archive_timeout", settings)

        env_example = (SERVER / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(env_example, r"(?m)^POSTGRES_ARCHIVE_MODE=off$")
        self.assertRegex(env_example, r"(?m)^POOLER_TENANT_MAX_CLIENT_CONN=200$")

    def test_db_bootstrap_preserves_role_tiered_timeouts(self) -> None:
        script = (SERVER / "volumes" / "db" / "create_template.sh").read_text(encoding="utf-8")
        for role, stmt, idle_tx, lock in (
            ("anon", "8s", "15s", "5s"),
            ("authenticated", "30s", "30s", "10s"),
        ):
            with self.subTest(role=role):
                self.assertIn(f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN", script)
                self.assertIn(f"ALTER ROLE {role} SET statement_timeout = '{stmt}';", script)
                self.assertIn(
                    f"ALTER ROLE {role} SET idle_in_transaction_session_timeout = '{idle_tx}';",
                    script,
                )
                self.assertIn(f"ALTER ROLE {role} SET lock_timeout = '{lock}';", script)
        self.assertNotIn("ALTER ROLE service_role SET statement_timeout", script)
        self.assertNotIn("ALTER ROLE supabase_admin SET statement_timeout", script)

    def test_migration_0038_adds_audit_index_and_guarded_role_timeouts(self) -> None:
        sql = MIGRATION_0038.read_text(encoding="utf-8")
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_studio_audit_log_created_at", sql)
        self.assertIn("ON studio_audit_log (created_at DESC);", sql)
        for role, stmt, idle_tx, lock in (
            ("anon", "8s", "15s", "5s"),
            ("authenticated", "30s", "30s", "10s"),
        ):
            with self.subTest(role=role):
                self.assertIn(f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN", sql)
                self.assertIn(f"ALTER ROLE {role} SET statement_timeout = '{stmt}';", sql)
                self.assertIn(
                    f"ALTER ROLE {role} SET idle_in_transaction_session_timeout = '{idle_tx}';",
                    sql,
                )
                self.assertIn(f"ALTER ROLE {role} SET lock_timeout = '{lock}';", sql)
        self.assertNotIn("ALTER ROLE service_role", sql)
        self.assertNotIn("ALTER ROLE supabase_admin", sql)

    def test_postgrest_uses_transaction_pooling_and_gotrue_keeps_session_mode(self) -> None:
        compose = yaml.safe_load((GENERATE / "dockercomposetemplate").read_text(encoding="utf-8"))
        auth_env = compose["services"]["auth"]["environment"]
        rest_env = compose["services"]["rest"]["environment"]

        self.assertIn(
            "@supabase-nginx-{{project_id}}:${POOLER_PROXY_PORT_SESSION}/${POSTGRES_DATABASE}",
            auth_env["GOTRUE_DB_DATABASE_URL"],
        )
        self.assertIn(
            "@supabase-nginx-{{project_id}}:${POOLER_PROXY_PORT_TRANSACTION:-6543}/${POSTGRES_DATABASE}",
            rest_env["PGRST_DB_URI"],
        )
        self.assertEqual(str(rest_env["PGRST_DB_PREPARED_STATEMENTS"]), "false")
        self.assertEqual(rest_env["PGRST_DB_MAX_ROWS"], "${PGRST_DB_MAX_ROWS}")

    def test_poolertemplate_uses_per_tenant_client_cap_and_pool_size_default(self) -> None:
        pooler = (GENERATE / "poolertemplate").read_text(encoding="utf-8")
        self.assertIn(
            '"default_max_clients" => System.get_env("POOLER_TENANT_MAX_CLIENT_CONN") || "200"',
            pooler,
        )
        self.assertNotIn('System.get_env("POOLER_MAX_CLIENT_CONN")', pooler)
        self.assertEqual(
            pooler.count('System.get_env("POOLER_DEFAULT_POOL_SIZE") || "15"'),
            2,
        )


if __name__ == "__main__":
    unittest.main()
