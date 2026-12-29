"""Contrato de presenca e cobertura do workflow de integracao continua."""

from __future__ import annotations

import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
CONTAINERS_WORKFLOW = ROOT / ".github" / "workflows" / "containers.yml"
REQUIREMENTS_DEV = ROOT / "requirements-dev.txt"
DB_DOCKERFILE = ROOT / "servidor" / "volumes" / "db" / "Dockerfile"
STUDIO_DOCKERFILE = ROOT / "studio" / "Dockerfile"
USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)", re.MULTILINE)
PINNED_ACTION_RE = re.compile(r"^[^@]+@[0-9a-f]{40}$")
PYTHON_SERVICES = (
    "servidor/api-internal/app",
    "servidor/host-agent/hostagent",
    "servidor/key-authorizer",
    "servidor/client-configuration",
    "servidor/template-service",
    "servidor/edge-bundler",
)
GO_MODULES = (
    "servidor/traefik/plugins-local/src/github.com/GustavoMartins123/gatewayadmission",
    "servidor/traefik/plugins-local/src/github.com/GustavoMartins123/geoblock",
    "servidor/traefik/plugins-local/src/github.com/GustavoMartins123/supabaseguard",
    "servidor/traefik/guard-daemon",
    "servidor/template-service/engine",
)


def _postgres_minor_from_db_dockerfile() -> str:
    match = re.search(
        r"^FROM\s+supabase/postgres:(\d+\.\d+)",
        DB_DOCKERFILE.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match is not None
    return match.group(1)


def _ruff_pin_from_requirements_dev() -> str:
    match = re.search(
        r"^ruff==([0-9.]+)\s*$",
        REQUIREMENTS_DEV.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match is not None
    return match.group(1)


def _flutter_version_from_studio_dockerfile() -> str:
    match = re.search(
        r"^FROM\s+ghcr\.io/cirruslabs/flutter:(\d+\.\d+\.\d+)",
        STUDIO_DOCKERFILE.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match is not None
    return match.group(1)


class CiWorkflowContract(unittest.TestCase):
    def test_workflow_exists_and_runs_the_smoke_and_service_suites(self) -> None:
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("python -m pytest tests/smoke -q", source)
        self.assertIn("python -m unittest discover -s servidor/tests -v", source)
        self.assertIn("bash -n", source)
        self.assertIn("luac -p", source)
        self.assertIn("shellcheck", source)
        self.assertIn("python tools/check-env-contract.py --compose", source)
        self.assertIn("dart pub get --directory=studio/projects_api_client", source)
        self.assertIn("dart analyze studio/projects_api_client/lib", source)
        self.assertIn("dart analyze studio/projects_api_client/test", source)
        self.assertIn("tests/smoke/test_dart_client_contract.py", source)
        self.assertIn("flutter analyze --no-fatal-infos", source)
        self.assertNotIn("--no-fatal-warnings", source)
        self.assertNotIn("channel: stable", source)
        self.assertIn(f'flutter-version: "{_flutter_version_from_studio_dockerfile()}"', source)
        self.assertIn("flutter test", source)

    def test_workflow_scans_secrets_dependencies_and_types(self) -> None:
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("gitleaks", source)
        self.assertIn("sha256sum -c -", source)
        self.assertIn(".gitleaks.toml", source)
        self.assertIn("pip_audit", source)
        for req in (
            "servidor/api-internal/requirements.txt",
            "servidor/host-agent/requirements.txt",
            "servidor/key-authorizer/requirements.txt",
            "servidor/client-configuration/requirements.txt",
            "servidor/template-service/requirements.txt",
            "servidor/traefik/geoip/requirements.txt",
        ):
            with self.subTest(req=req):
                self.assertIn(req, source)
        self.assertIn("python -m mypy", source)
        for service in (
            "servidor/key-authorizer",
            "servidor/client-configuration",
            "servidor/template-service",
            "servidor/edge-bundler",
        ):
            with self.subTest(mypy_service=service):
                self.assertIn(f"python -m mypy {service}", source)

    def test_workflow_pins_actions_ruff_and_postgres_minor(self) -> None:
        ruff_pin = _ruff_pin_from_requirements_dev()
        pg_minor = _postgres_minor_from_db_dockerfile()
        ci_source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(f"'ruff=={ruff_pin}'", ci_source)
        self.assertIn(f"postgres:{pg_minor}", ci_source)
        self.assertIsNone(
            re.search(r"postgres:17(?![.\d])", ci_source),
            "floating postgres:17 tag found in ci.yml",
        )
        for workflow_path in (WORKFLOW, CONTAINERS_WORKFLOW):
            uses_refs = USES_RE.findall(workflow_path.read_text(encoding="utf-8"))
            self.assertTrue(uses_refs, workflow_path.name)
            for ref in uses_refs:
                with self.subTest(workflow=workflow_path.name, action=ref):
                    self.assertRegex(ref, PINNED_ACTION_RE)

    def test_workflow_runs_all_go_modules_with_race_detector(self) -> None:
        source = WORKFLOW.read_text(encoding="utf-8")
        for module_dir in GO_MODULES:
            with self.subTest(module_dir=module_dir):
                self.assertIn(f"working-directory: {module_dir}", source)
        self.assertGreaterEqual(source.count("go test -race ./..."), len(GO_MODULES))

    def test_workflow_runs_migrations_against_real_postgres(self) -> None:
        pg_minor = _postgres_minor_from_db_dockerfile()
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("migrations-live", source)
        self.assertIn(f"postgres:{pg_minor}", source)
        self.assertIn("RUN_MIGRATIONS_INTEGRATION", source)
        self.assertIn(
            "tests/integration/test_control_plane_migrations_postgres.py",
            source,
        )

    def test_workflow_catches_undefined_names(self) -> None:
        """compileall nao pega NameError: o sweep F821 e obrigatorio.

        Dois bugs reais desta classe passaram pelo compileall — `body`
        fora de escopo no worker de criacao e `ensure_inside` sem import
        no host-agent — e so apareceram em runtime, ja no meio do job.
        """
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("--select F821", source)
        compile_line = next(
            line for line in source.splitlines() if "compileall -q" in line
        )
        ruff_idx = source.index("--select F821")
        ruff_block = source[ruff_idx : source.index("\n      - name:", ruff_idx)]
        for target in (*PYTHON_SERVICES, "tools"):
            with self.subTest(target=target):
                self.assertIn(target, compile_line)
                self.assertIn(target, ruff_block)

    def test_required_security_harnesses_are_in_ci_and_reject_skips(self) -> None:
        pg_minor = _postgres_minor_from_db_dockerfile()
        source = WORKFLOW.read_text(encoding="utf-8")
        for name in ("functions", "auth"):
            tool = f"tools/run_{name}_security_tests.py"
            self.assertIn(tool, source)
            runner = (ROOT / tool).read_text(encoding="utf-8")
            self.assertIn("result.skipped", runner)
            self.assertIn("--pull=never", runner)
        self.assertIn(f"--postgres-image postgres:{pg_minor} --postgres-user postgres", source)
        self.assertIn("--edge-image ghcr.io/gustavomartins123/multitenant-edge-runtime:v1.79.5-wsfix", source)

    def test_e2e_suite_stays_opt_in(self) -> None:
        e2e = (
            ROOT / "tests" / "smoke" / "test_platform_e2e_integration.py"
        ).read_text(encoding="utf-8")
        self.assertIn('env_flag("RUN_PLATFORM_E2E")', e2e)
        self.assertNotIn("RUN_PLATFORM_E2E=1", WORKFLOW.read_text(encoding="utf-8"))

    def test_load_suite_stays_opt_in(self) -> None:
        probe = (
            ROOT / "tests" / "smoke" / "test_platform_load_probe_contract.py"
        ).read_text(encoding="utf-8")
        self.assertIn('env_flag("RUN_PLATFORM_LOAD")', probe)
        self.assertNotIn("RUN_PLATFORM_LOAD=1", WORKFLOW.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
