"""Contract, unit, and runtime validation tests for GoTrue DB pool defaults and NGINX stream keepalive."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = ROOT / "servidor"
GENERATE = SERVER / "generateProject"
TOOLS = ROOT / "tools"

NGINX_TEST_IMAGES = (
    "nginx/nginx-unprivileged:1.31.11-alpine3.24-slim",
    "nginx:1.31.11",
)

EXPECTED_GOTRUE_DEFAULTS = {
    "GOTRUE_DB_MAX_POOL_SIZE": "10",
    "GOTRUE_DB_MAX_IDLE_POOL_SIZE": "2",
    "GOTRUE_DB_CONN_MAX_IDLE_TIME": "0s",
    "GOTRUE_DB_CONN_MAX_LIFETIME": "0s",
}


def _load_sync_tool():
    spec = importlib.util.spec_from_file_location(
        "gotrue_pool_sync_tool",
        TOOLS / "sync_existing_projects_security.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync_tool = _load_sync_tool()


def _docker_compose_available() -> bool:
    if os.name == "nt" or not shutil.which("docker"):
        return False
    probe = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def _available_nginx_image() -> str | None:
    if os.name == "nt" or not shutil.which("docker"):
        return None
    for image in NGINX_TEST_IMAGES:
        probe = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            return image
    return None


def _service_block(compose_text: str, service_name: str) -> str:
    lines = compose_text.splitlines()
    for index, line in enumerate(lines):
        if line == f"  {service_name}:":
            block: list[str] = []
            for inner in lines[index + 1 :]:
                if inner.strip() and not inner.startswith("    "):
                    break
                block.append(inner)
            return "\n".join(block)
    raise AssertionError(f"service {service_name!r} not found")


def _render_compose_and_envs(
    base_dir: pathlib.Path,
    *,
    slug: str = "demo_proj",
    proj_overrides: dict[str, str] | None = None,
    omit_gotrue_pool_from_proj_env: bool = False,
) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    project_uuid = "11111111-2222-4333-8444-555555555555"
    public_ref = "abcdefghijklmnopqrst"
    server_env = base_dir / "server.env"
    server_env.write_text(
        "\n".join(
            [
                "SERVER_URL=api.example.test",
                "SERVER_PROTO=https",
                "SUPABASE_NETWORK_SUBNET=172.50.0.0/16",
                "PROJECT_GATEWAYS_SUBNET=172.54.0.0/23",
                "POOLER_PROXY_PORT_SESSION=5432",
                "POOLER_PROXY_PORT_TRANSACTION=6543",
                "PROJECT_NGINX_MEM_LIMIT=128m",
                "PROJECT_NGINX_CPUS=0.5",
                "PROJECT_NGINX_PIDS_LIMIT=128",
                "PROJECT_AUTH_MEM_LIMIT=256m",
                "PROJECT_AUTH_CPUS=0.5",
                "PROJECT_AUTH_PIDS_LIMIT=128",
                "PROJECT_REST_MEM_LIMIT=256m",
                "PROJECT_REST_CPUS=0.5",
                "PROJECT_REST_PIDS_LIMIT=128",
                "PROJECT_REST_GHC_MAX_HEAP=192m",
                "GOTRUE_MAILER_EXTERNAL_HOSTS=api.example.test",
                "MAILER_TEMPLATE_KEY=test-mailer-key-0123456789abcdef",
                "SMTP_ADMIN_EMAIL=noreply@example.test",
                "SMTP_HOST=smtp.example.test",
                "SMTP_PORT=587",
                "SMTP_USER=smtp-user",
                "SMTP_PASS=smtp-pass",
                "SMTP_SENDER_NAME=Supabase",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    env_tpl = (GENERATE / ".envtemplate").read_text(encoding="utf-8")
    replacements = {
        "project_id": slug,
        "project_uuid": project_uuid,
        "project_public_ref": public_ref,
        "project_internal_subnet": "172.52.1.0/28",
        "project_root": str(base_dir),
        "auth_db_user": f"tenant_auth_{project_uuid.replace('-', '')}",
        "auth_db_password": "A" * 43,
        "postgrest_db_user": f"tenant_rest_{project_uuid.replace('-', '')}",
        "postgrest_db_password": "B" * 43,
        "s3_protocol_credential_id": project_uuid,
        "s3_protocol_access_key_id": "k" * 32,
        "s3_protocol_access_key_secret": "s" * 64,
        "project_public_url": f"https://api.example.test/{public_ref}",
        "project_auth_external_url": f"https://api.example.test/{public_ref}/auth/v1",
        "anon_key": "aaa.bbb.ccc",
        "service_role_key": "ddd.eee.fff",
        "jwt_secret": "j" * 43,
        "api_gateway_token": "a" * 64,
    }
    rendered_env = env_tpl
    for key, value in replacements.items():
        rendered_env = rendered_env.replace("{{" + key + "}}", value)
    if omit_gotrue_pool_from_proj_env:
        rendered_env = "\n".join(
            line
            for line in rendered_env.splitlines()
            if not any(line.startswith(f"{key}=") for key in EXPECTED_GOTRUE_DEFAULTS)
        ) + "\n"
    if proj_overrides:
        rendered_env = sync_tool._upsert_env_text(rendered_env, proj_overrides)
    proj_env = base_dir / ".env"
    proj_env.write_text(rendered_env, encoding="utf-8")

    compose_tpl = (GENERATE / "dockercomposetemplate").read_text(encoding="utf-8")
    rendered_compose = compose_tpl.replace("{{project_id}}", slug).replace(
        "{{project_public_ref}}", public_ref
    )
    compose_path = base_dir / "docker-compose.yml"
    compose_path.write_text(rendered_compose, encoding="utf-8")
    return server_env, proj_env, compose_path


class GoTrueDbPoolAndKeepaliveTemplateTests(unittest.TestCase):
    def test_dockercomposetemplate_declares_gotrue_db_pool_defaults(self) -> None:
        compose = (GENERATE / "dockercomposetemplate").read_text(encoding="utf-8")
        auth_block = _service_block(compose, "auth")
        for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
            self.assertIn(f"      {key}: ${{{key}:-{default_val}}}", auth_block)

    def test_envtemplate_and_env_renderers_emit_and_preserve_gotrue_db_pool_vars(self) -> None:
        env_tpl = (GENERATE / ".envtemplate").read_text(encoding="utf-8")
        for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
            self.assertIn(f"{key}={default_val}", env_tpl)

        tenant_uuid = "11111111-2222-4333-8444-555555555555"
        replacements = {
            "project_id": "demo_proj",
            "project_uuid": tenant_uuid,
            "project_public_ref": "abcdefghijklmnopqrst",
            "project_internal_subnet": "172.52.1.0/28",
            "project_root": "/srv/supabase",
            "project_public_url": "https://api.example.test/abcdefghijklmnopqrst",
            "project_auth_external_url": "https://api.example.test/abcdefghijklmnopqrst/auth/v1",
            "anon_key": "a.b.c",
            "service_role_key": "d.e.f",
            "jwt_secret": "j" * 43,
            "api_gateway_token": "f" * 64,
            "s3_protocol_credential_id": tenant_uuid,
            "s3_protocol_access_key_id": "k" * 32,
            "s3_protocol_access_key_secret": "s" * 64,
            "auth_db_password": "m" * 43,
            "postgrest_db_password": "n" * 43,
        }
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            # Case A: missing keys in old.env receive defaults from .envtemplate.
            old_missing = base / "old_missing.env"
            old_missing.write_text(
                "API_EXTERNAL_URL=https://api.example.test/old/auth/v1\n"
                "SITE_URL=https://api.example.test/old/verify-success.html\n"
                "ADDITIONAL_REDIRECT_URLS=https://api.example.test/old/verify-success.html\n",
                encoding="utf-8",
            )
            # Case B: custom values in old.env are preserved while missing keys get defaults.
            old_custom = base / "old_custom.env"
            old_custom.write_text(
                "API_EXTERNAL_URL=https://api.example.test/old/auth/v1\n"
                "SITE_URL=https://api.example.test/old/verify-success.html\n"
                "ADDITIONAL_REDIRECT_URLS=https://api.example.test/old/verify-success.html\n"
                "GOTRUE_DB_MAX_POOL_SIZE=25\n"
                "GOTRUE_DB_CONN_MAX_IDLE_TIME=5m\n",
                encoding="utf-8",
            )
            for script in ("render_project_env.py", "render_migrated_project_env.py"):
                for label, source_env, expected in (
                    ("defaults", old_missing, EXPECTED_GOTRUE_DEFAULTS),
                    (
                        "custom",
                        old_custom,
                        {
                            "GOTRUE_DB_MAX_POOL_SIZE": "25",
                            "GOTRUE_DB_MAX_IDLE_POOL_SIZE": "2",
                            "GOTRUE_DB_CONN_MAX_IDLE_TIME": "5m",
                            "GOTRUE_DB_CONN_MAX_LIFETIME": "0s",
                        },
                    ),
                ):
                    with self.subTest(script=script, case=label):
                        out_path = base / f"{script}.{label}.env"
                        proc = subprocess.run(
                            [
                                sys.executable,
                                str(GENERATE / script),
                                str(GENERATE / ".envtemplate"),
                                str(source_env),
                                str(out_path),
                            ],
                            input=json.dumps(replacements),
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(proc.returncode, 0, proc.stderr)
                        parsed, _ = sync_tool.parse_env_file(out_path)
                        for key, val in expected.items():
                            self.assertEqual(parsed.get(key), val)

    def test_nginxtemplate_stream_pooler_listeners_enable_so_keepalive(self) -> None:
        nginx_tpl = (GENERATE / "nginxtemplate").read_text(encoding="utf-8")
        stream_block = nginx_tpl.split("stream {", 1)[1]
        self.assertRegex(
            stream_block,
            r"server\s*\{\s*listen\s+5432\s+so_keepalive=on;\s*"
            r"allow\s+\$\{PROJECT_INTERNAL_SUBNET\};\s*deny\s+all;\s*"
            r"proxy_pass\s+\$stream_pooler_session_upstream;\s*\}",
        )
        self.assertRegex(
            stream_block,
            r"server\s*\{\s*listen\s+6543\s+so_keepalive=on;\s*"
            r"allow\s+\$\{PROJECT_INTERNAL_SUBNET\};\s*deny\s+all;\s*"
            r"proxy_pass\s+\$stream_pooler_transaction_upstream;\s*\}",
        )

    @unittest.skipUnless(_docker_compose_available(), "docker compose is required")
    def test_docker_compose_config_resolves_defaults_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            # Defaults via compose fallback when omitted from project .env.
            server_env, proj_env, compose_path = _render_compose_and_envs(
                base, omit_gotrue_pool_from_proj_env=True
            )
            proc = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    "demo_proj",
                    "--project-directory",
                    str(base),
                    "--env-file",
                    str(server_env),
                    "--env-file",
                    str(proj_env),
                    "-f",
                    str(compose_path),
                    "config",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            parsed = json.loads(proc.stdout)
            auth_env = parsed["services"]["auth"]["environment"]
            for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
                self.assertEqual(str(auth_env[key]), default_val)

            # Explicit overrides from project .env win over compose fallback defaults.
            overrides = {
                "GOTRUE_DB_MAX_POOL_SIZE": "24",
                "GOTRUE_DB_MAX_IDLE_POOL_SIZE": "4",
                "GOTRUE_DB_CONN_MAX_IDLE_TIME": "3m",
                "GOTRUE_DB_CONN_MAX_LIFETIME": "30m",
            }
            server_env, proj_env, compose_path = _render_compose_and_envs(
                base, proj_overrides=overrides
            )
            proc_override = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    "demo_proj",
                    "--project-directory",
                    str(base),
                    "--env-file",
                    str(server_env),
                    "--env-file",
                    str(proj_env),
                    "-f",
                    str(compose_path),
                    "config",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_override.returncode, 0, proc_override.stderr)
            auth_env_override = json.loads(proc_override.stdout)["services"]["auth"]["environment"]
            for key, expected_val in overrides.items():
                self.assertEqual(str(auth_env_override[key]), expected_val)

    def test_nginx_template_passes_live_nginx_t_with_so_keepalive(self) -> None:
        image = _available_nginx_image()
        if image is None:
            self.skipTest("No local nginx 1.31.11 image available for live nginx -t")

        nginx_tpl = (GENERATE / "nginxtemplate").read_text(encoding="utf-8")
        rendered = (
            nginx_tpl.replace("{{project_id}}", "demo_proj")
            .replace("{{project_uuid}}", "11111111-2222-4333-8444-555555555555")
            .replace("{{project_public_ref}}", "abcdefghijklmnopqrst")
            .replace("{{server_url}}", "api.example.test")
        )
        envsubst_values = {
            "${FILE_SIZE_LIMIT}": "524288000",
            "${SUPABASE_NETWORK_SUBNET}": "172.50.0.0/16",
            "${PROJECT_GATEWAYS_SUBNET}": "172.54.0.0/23",
            "${PROJECT_INTERNAL_SUBNET}": "172.52.1.0/28",
            "${POOLER_PROXY_PORT_SESSION}": "5432",
            "${POOLER_PROXY_PORT_TRANSACTION}": "6543",
            "${ANON_KEY_PROJETO}": "aaa.bbb.ccc",
            "${SERVICE_ROLE_KEY_PROJETO}": "ddd.eee.fff",
            "${API_GATEWAY_TOKEN_PROJETO}": "a" * 64,
        }
        for token, val in envsubst_values.items():
            rendered = rendered.replace(token, val)
        self.assertNotIn("{{", rendered)

        with tempfile.TemporaryDirectory() as tmp:
            conf_path = pathlib.Path(tmp) / "nginx.conf"
            conf_path.write_text(rendered, encoding="utf-8")
            os.chmod(conf_path, 0o644)
            proc = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-v",
                    f"{conf_path}:/tmp/nginx.conf:ro",
                    image,
                    "nginx",
                    "-t",
                    "-c",
                    "/tmp/nginx.conf",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn("syntax is ok", proc.stderr)
            self.assertIn("test is successful", proc.stderr)


class SyncExistingProjectsGoTruePoolTests(unittest.TestCase):
    def _strip_gotrue_pool_from_compose(self, compose_text: str) -> str:
        lines = []
        for line in compose_text.splitlines(keepends=True):
            if "Bound GoTrue's SQL pool size" in line:
                continue
            if any(f"      {key}:" in line for key in EXPECTED_GOTRUE_DEFAULTS):
                continue
            lines.append(line)
        return "".join(lines)

    def _strip_so_keepalive_from_nginx(self, nginx_text: str) -> str:
        return nginx_text.replace("listen 5432 so_keepalive=on;", "listen 5432;").replace(
            "listen 6543 so_keepalive=on;", "listen 6543;"
        )

    def test_sync_env_backfill_is_nondestructive_and_handles_empty_values(self) -> None:
        current_compose = (GENERATE / "dockercomposetemplate").read_text(encoding="utf-8")
        current_nginx = (GENERATE / "nginxtemplate").read_text(encoding="utf-8")
        current_dockerfile = (GENERATE / "Dockerfile").read_text(encoding="utf-8")
        slug = "demo_proj"
        proj_uuid = "11111111-2222-4333-8444-555555555555"
        public_ref = "abcdefghijklmnopqrst"

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            templates = root / "generateProject"
            templates.mkdir()
            (templates / "dockercomposetemplate").write_text(current_compose, encoding="utf-8")
            (templates / "nginxtemplate").write_text(current_nginx, encoding="utf-8")
            (templates / "Dockerfile").write_text(current_dockerfile, encoding="utf-8")
            server_env = root / ".env"
            server_env.write_text(
                "SERVER_URL=api.example.test\nSERVER_PROTO=https\nSUPABASE_NETWORK_SUBNET=172.50.0.0/16\n",
                encoding="utf-8",
            )
            projects = root / "projects"
            proj = projects / slug
            (proj / "nginx" / "public").mkdir(parents=True)

            env_path = proj / ".env"
            env_path.write_text(
                f"PROJECT_ID={slug}\n"
                f"PROJECT_UUID={proj_uuid}\n"
                f"PROJECT_PUBLIC_REF={public_ref}\n"
                "PROJECT_INTERNAL_SUBNET=172.52.1.0/28\n"
                f"AUTH_DB_USER=tenant_auth_{proj_uuid.replace('-', '')}\n"
                f"AUTH_DB_PASSWORD={'a' * 43}\n"
                f"POSTGREST_DB_USER=tenant_rest_{proj_uuid.replace('-', '')}\n"
                f"POSTGREST_DB_PASSWORD={'b' * 43}\n"
                f"API_GATEWAY_TOKEN_PROJETO={'c' * 64}\n"
                "GOTRUE_DB_MAX_POOL_SIZE=25\n"
                "GOTRUE_DB_MAX_IDLE_POOL_SIZE=\n"
                "export GOTRUE_DB_CONN_MAX_IDLE_TIME=\n"
                "# GOTRUE_DB_CONN_MAX_LIFETIME=5m\n",
                encoding="utf-8",
            )
            os.chmod(env_path, 0o600)
            (proj / "docker-compose.yml").write_text(
                current_compose.replace("{{project_id}}", slug).replace(
                    "{{project_public_ref}}", public_ref
                ),
                encoding="utf-8",
            )
            (proj / "Dockerfile").write_text(
                current_dockerfile.replace("{{project_id}}", slug), encoding="utf-8"
            )
            (proj / "nginx" / f"nginx_{slug}.conf").write_text(
                sync_tool.render_project_nginx(
                    current_nginx,
                    slug,
                    {"SERVER_URL": "api.example.test", "SERVER_PROTO": "https"},
                    {"PROJECT_UUID": proj_uuid, "PROJECT_PUBLIC_REF": public_ref},
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res = sync_tool.sync_projects(
                    projects_dir=projects,
                    server_env_path=server_env,
                    templates_dir=templates,
                    apply=True,
                    skip_compose_validate=True,
                    segregate_networks=True,
                    template_history={},
                )
            self.assertEqual(res, {slug: "UPDATED"})
            parsed, _ = sync_tool.parse_env_file(env_path)
            # Custom non-empty value preserved; empty & missing keys backfilled.
            self.assertEqual(parsed["GOTRUE_DB_MAX_POOL_SIZE"], "25")
            self.assertEqual(parsed["GOTRUE_DB_MAX_IDLE_POOL_SIZE"], "2")
            self.assertEqual(parsed["GOTRUE_DB_CONN_MAX_IDLE_TIME"], "0s")
            self.assertEqual(parsed["GOTRUE_DB_CONN_MAX_LIFETIME"], "0s")
            self.assertEqual(env_path.stat().st_mode & 0o777, 0o600)
            # Comment line stays intact.
            self.assertIn("# GOTRUE_DB_CONN_MAX_LIFETIME=5m\n", env_path.read_text(encoding="utf-8"))

            # Idempotent second pass.
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                res2 = sync_tool.sync_projects(
                    projects_dir=projects,
                    server_env_path=server_env,
                    templates_dir=templates,
                    apply=False,
                    skip_compose_validate=True,
                    segregate_networks=True,
                    template_history={},
                )
            self.assertEqual(res2, {slug: "UP_TO_DATE"})

    def test_sync_three_way_merge_adds_gotrue_pool_and_keepalive_preserving_hooks_and_schemas(
        self,
    ) -> None:
        current_compose = (GENERATE / "dockercomposetemplate").read_text(encoding="utf-8")
        old_compose = self._strip_gotrue_pool_from_compose(current_compose)
        current_nginx = (GENERATE / "nginxtemplate").read_text(encoding="utf-8")
        old_nginx = self._strip_so_keepalive_from_nginx(current_nginx)
        current_dockerfile = (GENERATE / "Dockerfile").read_text(encoding="utf-8")

        slug = "custom_hooks_proj"
        proj_uuid = "22222222-3333-4444-8555-666666666666"
        public_ref = "bcdefghijklmnopqrstu"

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            templates = root / "generateProject"
            templates.mkdir()
            (templates / "dockercomposetemplate").write_text(current_compose, encoding="utf-8")
            (templates / "nginxtemplate").write_text(current_nginx, encoding="utf-8")
            (templates / "Dockerfile").write_text(current_dockerfile, encoding="utf-8")
            server_env = root / ".env"
            server_env.write_text(
                "SERVER_URL=api.example.test\nSERVER_PROTO=https\nSUPABASE_NETWORK_SUBNET=172.50.0.0/16\n",
                encoding="utf-8",
            )
            projects = root / "projects"
            proj = projects / slug
            (proj / "nginx" / "public").mkdir(parents=True)

            (proj / ".env").write_text(
                f"PROJECT_ID={slug}\n"
                f"PROJECT_UUID={proj_uuid}\n"
                f"PROJECT_PUBLIC_REF={public_ref}\n"
                "PROJECT_INTERNAL_SUBNET=172.52.2.0/28\n"
                "PGRST_DB_SCHEMAS=public,graphql_public,analytics,reporting\n"
                f"AUTH_DB_USER=tenant_auth_{proj_uuid.replace('-', '')}\n"
                f"AUTH_DB_PASSWORD={'d' * 43}\n"
                f"POSTGREST_DB_USER=tenant_rest_{proj_uuid.replace('-', '')}\n"
                f"POSTGREST_DB_PASSWORD={'e' * 43}\n"
                f"API_GATEWAY_TOKEN_PROJETO={'f' * 64}\n",
                encoding="utf-8",
            )
            os.chmod(proj / ".env", 0o600)

            custom_compose = (
                old_compose.replace("{{project_id}}", slug)
                .replace("{{project_public_ref}}", public_ref)
                .replace(
                    '      # GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"\n'
                    '      # GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_URI: "pg-functions://postgres/public/custom_access_token_hook"\n',
                    '      GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"\n'
                    '      GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_URI: "pg-functions://postgres/public/custom_access_token_hook"\n',
                )
                .replace(
                    '      # GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_ENABLED: "true"\n'
                    '      # GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_URI: "pg-functions://postgres/public/password_verification_attempt"\n',
                    '      GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_ENABLED: "true"\n'
                    '      GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_URI: "pg-functions://postgres/public/password_verification_gate"\n',
                )
                .replace(
                    "      PGRST_DB_SCHEMAS: ${PGRST_DB_SCHEMAS}\n",
                    "      PGRST_DB_SCHEMAS: public,graphql_public,analytics,reporting\n",
                )
            )
            (proj / "docker-compose.yml").write_text(custom_compose, encoding="utf-8")
            (proj / "Dockerfile").write_text(
                current_dockerfile.replace("{{project_id}}", slug), encoding="utf-8"
            )
            (proj / "nginx" / f"nginx_{slug}.conf").write_text(
                sync_tool.render_project_nginx(
                    old_nginx,
                    slug,
                    {"SERVER_URL": "api.example.test", "SERVER_PROTO": "https"},
                    {"PROJECT_UUID": proj_uuid, "PROJECT_PUBLIC_REF": public_ref},
                ),
                encoding="utf-8",
            )

            history = {
                "dockercomposetemplate": [("a" * 40, old_compose)],
                "nginxtemplate": [("b" * 40, old_nginx)],
                "Dockerfile": [("c" * 40, current_dockerfile)],
            }

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res = sync_tool.sync_projects(
                    projects_dir=projects,
                    server_env_path=server_env,
                    templates_dir=templates,
                    apply=True,
                    skip_compose_validate=True,
                    segregate_networks=True,
                    template_history=history,
                )
            self.assertEqual(res, {slug: "UPDATED"}, buf.getvalue())

            compose_after = (proj / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertNotIn("{{project_public_ref}}", compose_after)
            for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
                self.assertEqual(len(re.findall(rf"(?m)^\s+{key}:", compose_after)), 1)
                self.assertIn(f"      {key}: ${{{key}:-{default_val}}}", compose_after)
            # Custom hooks and schemas preserved untouched.
            self.assertIn('GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"', compose_after)
            self.assertIn(
                'GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_URI: "pg-functions://postgres/public/custom_access_token_hook"',
                compose_after,
            )
            self.assertIn('GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_ENABLED: "true"', compose_after)
            self.assertIn(
                'GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_URI: "pg-functions://postgres/public/password_verification_gate"',
                compose_after,
            )
            self.assertIn(
                "PGRST_DB_SCHEMAS: public,graphql_public,analytics,reporting", compose_after
            )

            nginx_after = (proj / "nginx" / f"nginx_{slug}.conf").read_text(encoding="utf-8")
            self.assertIn("listen 5432 so_keepalive=on;", nginx_after)
            self.assertIn("listen 6543 so_keepalive=on;", nginx_after)

            env_after, _ = sync_tool.parse_env_file(proj / ".env")
            for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
                self.assertEqual(env_after[key], default_val)
            self.assertEqual(
                env_after["PGRST_DB_SCHEMAS"], "public,graphql_public,analytics,reporting"
            )

            # Second pass is idempotent.
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                res2 = sync_tool.sync_projects(
                    projects_dir=projects,
                    server_env_path=server_env,
                    templates_dir=templates,
                    apply=False,
                    skip_compose_validate=True,
                    segregate_networks=True,
                    template_history=history,
                )
            self.assertEqual(res2, {slug: "UP_TO_DATE"}, buf2.getvalue())

    def test_surgical_render_project_compose_injects_gotrue_pool_without_git_history_and_preserves_custom_values(
        self,
    ) -> None:
        custom_compose_not_in_history = (
            "services:\n"
            "  nginx:\n"
            "    container_name: supabase-nginx-bespoke_proj\n"
            "    environment:\n"
            "      ANON_KEY_PROJETO: ${ANON_KEY_PROJETO}\n"
            "      SERVICE_ROLE_KEY_PROJETO: ${SERVICE_ROLE_KEY_PROJETO}\n"
            "      API_GATEWAY_TOKEN_PROJETO: ${API_GATEWAY_TOKEN_PROJETO}\n"
            "  auth:\n"
            "    container_name: supabase-auth-bespoke_proj\n"
            "    environment:\n"
            "      GOTRUE_DB_DRIVER: ${GOTRUE_DB_DRIVER}\n"
            "      GOTRUE_DB_DATABASE_URL: postgres://${AUTH_DB_USER}.bespoke_proj:${AUTH_DB_PASSWORD:?defina AUTH_DB_PASSWORD no .env do projeto}@supabase-nginx-bespoke_proj:${POOLER_PROXY_PORT_SESSION}/${POSTGRES_DATABASE}\n"
            "      GOTRUE_DB_MAX_POOL_SIZE: 30\n"
            '      GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"\n'
            '      GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_URI: "pg-functions://postgres/public/custom_access_token_hook"\n'
            '      GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_ENABLED: "true"\n'
            '      GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_URI: "pg-functions://postgres/public/password_verification_gate"\n'
            "      # GOTRUE_HOOK_MFA_VERIFICATION_ATTEMPT_ENABLED: \"true\"\n"
            "  rest:\n"
            "    container_name: supabase-rest-bespoke_proj\n"
            "    environment:\n"
            "      PGRST_DB_SCHEMAS: public,custom_schema\n"
        )
        hardened = sync_tool.render_project_compose(
            "",
            "bespoke_proj",
            custom_compose_not_in_history,
            {},
            {},
            segregate_networks=False,
        )
        # Custom GOTRUE_DB_MAX_POOL_SIZE is preserved without duplication.
        self.assertEqual(hardened.count("GOTRUE_DB_MAX_POOL_SIZE:"), 1)
        self.assertIn("      GOTRUE_DB_MAX_POOL_SIZE: 30\n", hardened)
        # Missing 3 pool vars are injected surgically.
        self.assertIn(
            "      GOTRUE_DB_MAX_IDLE_POOL_SIZE: ${GOTRUE_DB_MAX_IDLE_POOL_SIZE:-2}\n", hardened
        )
        self.assertIn(
            "      GOTRUE_DB_CONN_MAX_IDLE_TIME: ${GOTRUE_DB_CONN_MAX_IDLE_TIME:-0s}\n", hardened
        )
        self.assertIn(
            "      GOTRUE_DB_CONN_MAX_LIFETIME: ${GOTRUE_DB_CONN_MAX_LIFETIME:-0s}\n", hardened
        )
        # Custom hooks, trailing comments, and custom schemas stay intact.
        self.assertIn('GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"', hardened)
        self.assertIn(
            'GOTRUE_HOOK_PASSWORD_VERIFICATION_ATTEMPT_URI: "pg-functions://postgres/public/password_verification_gate"',
            hardened,
        )
        self.assertIn('# GOTRUE_HOOK_MFA_VERIFICATION_ATTEMPT_ENABLED: "true"', hardened)
        self.assertIn("PGRST_DB_SCHEMAS: public,custom_schema", hardened)
        # Idempotent on second call.
        self.assertEqual(
            sync_tool.render_project_compose("", "bespoke_proj", hardened, {}, {}),
            hardened,
        )

        # Also verify list-style environment works cleanly.
        list_compose = (
            "services:\n"
            "  nginx:\n"
            "    environment:\n"
            "      - ANON_KEY_PROJETO=${ANON_KEY_PROJETO}\n"
            "      - SERVICE_ROLE_KEY_PROJETO=${SERVICE_ROLE_KEY_PROJETO}\n"
            "      - API_GATEWAY_TOKEN_PROJETO=${API_GATEWAY_TOKEN_PROJETO}\n"
            "  auth:\n"
            "    environment:\n"
            "      - GOTRUE_DB_DRIVER=${GOTRUE_DB_DRIVER}\n"
            '      - GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED=true\n'
        )
        hardened_list = sync_tool.render_project_compose("", "bespoke_proj", list_compose, {}, {})
        for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
            self.assertIn(f"      - {key}=${{{key}:-{default_val}}}\n", hardened_list)
        self.assertIn("      - GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED=true\n", hardened_list)

        # Also verify sync_projects applies surgical injection when compose has no git history.
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            templates = root / "generateProject"
            templates.mkdir()
            current_compose = (GENERATE / "dockercomposetemplate").read_text(encoding="utf-8")
            current_nginx = (GENERATE / "nginxtemplate").read_text(encoding="utf-8")
            current_dockerfile = (GENERATE / "Dockerfile").read_text(encoding="utf-8")
            (templates / "dockercomposetemplate").write_text(current_compose, encoding="utf-8")
            (templates / "nginxtemplate").write_text(current_nginx, encoding="utf-8")
            (templates / "Dockerfile").write_text(current_dockerfile, encoding="utf-8")
            server_env = root / ".env"
            server_env.write_text(
                "SERVER_URL=api.example.test\nSERVER_PROTO=https\nSUPABASE_NETWORK_SUBNET=172.50.0.0/16\n",
                encoding="utf-8",
            )
            projects = root / "projects"
            proj = projects / "bespoke_proj"
            (proj / "nginx" / "public").mkdir(parents=True)
            proj_uuid = "33333333-4444-4555-8666-777777777777"
            public_ref = "cdefghijklmnopqrstuv"
            (proj / ".env").write_text(
                f"PROJECT_ID=bespoke_proj\n"
                f"PROJECT_UUID={proj_uuid}\n"
                f"PROJECT_PUBLIC_REF={public_ref}\n"
                "PROJECT_INTERNAL_SUBNET=172.52.3.0/28\n"
                f"API_GATEWAY_TOKEN_PROJETO={'a' * 64}\n",
                encoding="utf-8",
            )
            os.chmod(proj / ".env", 0o600)
            (proj / "docker-compose.yml").write_text(
                custom_compose_not_in_history, encoding="utf-8"
            )
            (proj / "Dockerfile").write_text(
                current_dockerfile.replace("{{project_id}}", "bespoke_proj"), encoding="utf-8"
            )
            (proj / "nginx" / "nginx_bespoke_proj.conf").write_text(
                sync_tool.render_project_nginx(
                    current_nginx,
                    "bespoke_proj",
                    {"SERVER_URL": "api.example.test", "SERVER_PROTO": "https"},
                    {"PROJECT_UUID": proj_uuid, "PROJECT_PUBLIC_REF": public_ref},
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res = sync_tool.sync_projects(
                    projects_dir=projects,
                    server_env_path=server_env,
                    templates_dir=templates,
                    apply=True,
                    skip_compose_validate=True,
                    segregate_networks=True,
                    template_history={},
                )
            self.assertEqual(res, {"bespoke_proj": "NEEDS_MERGE"}, buf.getvalue())
            compose_written = (proj / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertIn("      GOTRUE_DB_MAX_POOL_SIZE: 30\n", compose_written)
            self.assertIn(
                "      GOTRUE_DB_MAX_IDLE_POOL_SIZE: ${GOTRUE_DB_MAX_IDLE_POOL_SIZE:-2}\n",
                compose_written,
            )
            self.assertIn(
                "      GOTRUE_DB_CONN_MAX_IDLE_TIME: ${GOTRUE_DB_CONN_MAX_IDLE_TIME:-0s}\n",
                compose_written,
            )
            self.assertIn(
                "      GOTRUE_DB_CONN_MAX_LIFETIME: ${GOTRUE_DB_CONN_MAX_LIFETIME:-0s}\n",
                compose_written,
            )
            self.assertIn('GOTRUE_HOOK_CUSTOM_ACCESS_TOKEN_ENABLED: "true"', compose_written)
            self.assertIn("PGRST_DB_SCHEMAS: public,custom_schema", compose_written)
            env_written, _ = sync_tool.parse_env_file(proj / ".env")
            for key, default_val in EXPECTED_GOTRUE_DEFAULTS.items():
                self.assertEqual(env_written[key], default_val)


if __name__ == "__main__":
    unittest.main()
