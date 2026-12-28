"""Contratos de telemetria com role dedicada de leitura e recuperacao de criacao."""

from __future__ import annotations

import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
APP = ROOT / "servidor" / "api-internal" / "app"


class TenantReaderContract(unittest.TestCase):
    def test_telemetry_is_fail_closed_without_reader_identity(self) -> None:
        main = (APP / "main.py").read_text(encoding="utf-8")
        self.assertIn('user="platform_reader"', main)
        self.assertGreaterEqual(main.count("PLATFORM_READER_DB_PASSWORD"), 2)
        self.assertNotIn("else dsn.username", main)

    def test_compose_requires_reader_password(self) -> None:
        compose = (ROOT / "servidor" / "docker-compose-api.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "PLATFORM_READER_DB_PASSWORD: ${PLATFORM_READER_DB_PASSWORD:?defina PLATFORM_READER_DB_PASSWORD}",
            compose,
        )

    def test_tenant_reader_role_helper_is_wired(self) -> None:
        helper = (
            ROOT / "servidor" / "generateProject" / "lib" / "tenant_reader_role.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("provision_platform_reader()", helper)
        self.assertIn(
            "REVOKE ALL ON TABLE auth.users, auth.sessions FROM platform_reader;",
            helper,
        )
        self.assertNotIn("GRANT SELECT ON auth.users", helper)
        self.assertIn("ON auth.users TO platform_reader;", helper)
        self.assertIn("ON auth.sessions TO platform_reader;", helper)
        for sensitive in (
            "encrypted_password",
            "confirmation_token",
            "recovery_token",
            "email_change_token",
            "reauthentication_token",
            "phone_change_token",
        ):
            self.assertNotIn(sensitive, helper)
        for script in (
            ROOT / "servidor/generateProject/lib/generate_project_impl.sh",
            ROOT / "servidor/generateProject/lib/duplicate_project_impl.sh",
            ROOT / "servidor/generateProject/lib/restore_project_impl.sh",
        ):
            with self.subTest(script=script.name):
                source = script.read_text(encoding="utf-8")
                self.assertIn("lib/tenant_reader_role.sh", source)

    def test_secrets_never_reach_the_psql_argv(self) -> None:
        helper = (
            ROOT / "servidor" / "generateProject" / "lib" / "tenant_reader_role.sh"
        ).read_text(encoding="utf-8")
        self.assertNotIn("-v reader_pwd=", helper)
        self.assertIn("\\set reader_pwd", helper)
        self.assertIn(
            'psql -v ON_ERROR_STOP=1 -U supabase_admin -d "$db" "$@"', helper
        )

    def test_grant_waits_for_the_gotrue_migration(self) -> None:
        helper = (
            ROOT / "servidor" / "generateProject" / "lib" / "tenant_reader_role.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("wait_for_auth_sessions()", helper)
        self.assertIn("to_regclass('auth.sessions')", helper)
        self.assertNotIn("ALL TABLES IN SCHEMA auth", helper)
        self.assertNotIn("ALTER DEFAULT PRIVILEGES", helper)

        create = (
            ROOT / "servidor/generateProject/lib/generate_project_impl.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("provision_platform_reader_role", create)
        self.assertIn("grant_platform_reader_on_tenant", create)
        self.assertLess(
            create.index("provision_platform_reader_role"),
            create.index('docker compose -p "$PROJECT_ID" --env-file'),
        )
        self.assertLess(
            create.index('docker compose -p "$PROJECT_ID" --env-file'),
            create.index("grant_platform_reader_on_tenant"),
        )

        clone = (
            ROOT / "servidor/generateProject/lib/duplicate_project_impl.sh"
        ).read_text(encoding="utf-8")
        self.assertNotIn('provision_platform_reader "$NEW_DB"', clone)
        self.assertLess(
            clone.index("provision_platform_reader_role"), clone.index('< "$DUMP_FILE"')
        )
        self.assertLess(
            clone.index('< "$DUMP_FILE"'),
            clone.index('grant_platform_reader_on_tenant "$NEW_DB"'),
        )
        self.assertLess(
            clone.index("up --build -d"),
            clone.index('grant_platform_reader_on_tenant "$NEW_DB"'),
        )


class StaleRecoveryContract(unittest.TestCase):
    def test_rollback_runs_only_in_the_main_shell(self) -> None:
        source = (
            ROOT / "servidor/generateProject/lib/generate_project_impl.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("set -Eeuo pipefail", source)
        self.assertIn('MAIN_SHELL_PID="$BASHPID"', source)
        rollback = source.split("rollback_transaction() {", 1)[1]
        rollback = rollback.split("\ntrap rollback_transaction", 1)[0]
        code = "\n".join(
            line for line in rollback.splitlines() if not line.lstrip().startswith("#")
        )
        guard = '[[ "$BASHPID" != "$MAIN_SHELL_PID" ]]'
        self.assertIn(guard, code)
        for destructive in ("docker compose", "drop_project_database", "rm -rf"):
            with self.subTest(destructive=destructive):
                self.assertLess(code.index(guard), code.index(destructive))

    def test_compose_down_is_skipped_without_env_and_compose(self) -> None:
        source = (
            ROOT / "servidor/generateProject/lib/generate_project_impl.sh"
        ).read_text(encoding="utf-8")
        stale = source.split("cleanup_stale_state() {", 1)[1]
        stale = stale.split("\nnormalize_public_base_url", 1)[0]
        guard = '[[ -f "$OUT_DIR/.env" && -f "$OUT_DIR/docker-compose.yml" ]]'
        self.assertIn(guard, stale)
        self.assertLess(
            stale.index(guard),
            stale.index('docker compose -p "$PROJECT_ID"'),
        )
        self.assertIn("label=com.docker.compose.project=$PROJECT_ID", stale)


if __name__ == "__main__":
    unittest.main()
