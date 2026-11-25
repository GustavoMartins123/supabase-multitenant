from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile
import textwrap
import unittest

REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPOSITORY_ROOT / "servidor/generateProject/update_extensions.sh"

FAKE_DOCKER = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    printf '%s\\n' "$*" >> "$FAKE_LOG"
    [ -t 0 ] || cat >/dev/null
    sql="${@: -1}"
    case "$sql" in
      *"pg_extension_update_paths"*)
        case "$sql" in *"'pg_graphql'"*) ;; *) printf '1\\n' ;; esac ;;
      *"FROM pg_database"*) printf '_supabase_alpha\\n_supabase_template\\npostgres\\n' ;;
      *"pg_available_extensions"*)
        case "$*" in
          *"-d _supabase_alpha"*) printf 'pg_graphql|1.5.11|1.6.3\\npg_net|0.20.0|0.20.4\\n' ;;
          *"-d _supabase_template"*) printf 'vector|0.8.0|0.8.2\\n' ;;
        esac ;;
    esac
    exit 0
    """
)


class UpdateExtensionsScriptTest(unittest.TestCase):
    def run_script(self, *args: str) -> tuple[subprocess.CompletedProcess, list[str]]:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            server = root / "servidor"
            (server / "generateProject").mkdir(parents=True)
            (server / "generateProject/update_extensions.sh").write_text(SCRIPT.read_text())
            (server / ".env").write_text("POSTGRES_USER=supabase_admin\nPOSTGRES_DB=postgres\n")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            docker = bin_dir / "docker"
            docker.write_text(FAKE_DOCKER)
            docker.chmod(0o755)
            log = root / "docker.log"
            log.touch()
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_LOG": str(log)}
            result = subprocess.run(
                ["bash", str(server / "generateProject/update_extensions.sh"), *args],
                capture_output=True, text=True, env=env, timeout=60,
            )
            return result, log.read_text().splitlines()

    def test_script_syntax(self) -> None:
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)

    def test_dry_run_reports_and_changes_nothing(self) -> None:
        result, calls = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("_supabase_alpha: pg_graphql 1.5.11 -> 1.6.3", result.stdout)
        self.assertIn("_supabase_alpha: pg_net 0.20.0 -> 0.20.4", result.stdout)
        self.assertFalse([c for c in calls if "ALTER " in c], calls)

    def test_apply_updates_each_extension_and_closes_the_template_again(self) -> None:
        result, calls = self.run_script("--apply")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        updates = [c for c in calls if "ALTER EXTENSION" in c]
        self.assertEqual(len(updates), 2, updates)
        self.assertTrue(any('-d _supabase_alpha' in c and 'ALTER EXTENSION "pg_net" UPDATE' in c for c in updates))
        self.assertTrue(any('-d _supabase_template' in c and 'ALTER EXTENSION "vector" UPDATE' in c for c in updates))
        self.assertIn("pg_graphql: sem caminho de atualização", result.stdout)
        self.assertIn("Atualizadas: 2. Sem caminho de atualização: 1. Falhas: 0.", result.stdout)
        opened = [i for i, c in enumerate(calls) if "ALLOW_CONNECTIONS true" in c]
        closed = [i for i, c in enumerate(calls) if "ALLOW_CONNECTIONS false" in c]
        self.assertEqual(len(opened), 1, calls)
        self.assertEqual(len(closed), 1, calls)
        self.assertLess(opened[0], closed[0])

    def test_only_listed_extensions_are_considered(self) -> None:
        text = SCRIPT.read_text()
        self.assertIn("'pg_net','vector','supabase_vault','pg_graphql'", text)


if __name__ == "__main__":
    unittest.main()
