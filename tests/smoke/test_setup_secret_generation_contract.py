"""Toda senha de identidade nova precisa nascer preenchida pelo setup.sh.

O cutover estrito das identidades de banco (host_agent_rw, platform_app,
platform_meta_admin, platform_reader, key_authorizer) e fail-closed: se o
setup esquecer de gerar uma delas, a instalacao limpa quebra na porta
seguinte (install.sh do agent ou compose das migrations). Este contrato
deriva as chaves diretamente do .env.example para que uma nova identidade
adicionada la precise, obrigatoriamente, de geracao no setup.
"""

from __future__ import annotations

import pathlib
import re
import unittest
import os
import shutil
import subprocess
import sys
import tempfile


ROOT = pathlib.Path(__file__).resolve().parents[2]

IDENTITY_PASSWORD_RE = re.compile(
    r"^(KEY_AUTHORIZER|HOST_AGENT|PLATFORM_READER|PLATFORM_APP|META_ADMIN|CLIENT_CONFIGURATION)"
    r"_DB_PASSWORD=(pass)$"
)


class SetupSecretGenerationContract(unittest.TestCase):
    def setUp(self) -> None:
        self.example = (
            ROOT / "servidor" / ".env.example"
        ).read_text(encoding="utf-8")
        self.setup = (ROOT / "setup.sh").read_text(encoding="utf-8")

    def _identity_keys(self) -> list[str]:
        keys = [
            match.group(0).split("=", 1)[0]
            for line in self.example.splitlines()
            if (match := IDENTITY_PASSWORD_RE.match(line))
        ]
        self.assertGreaterEqual(len(keys), 5, "identidades de banco mudaram?")
        return sorted(set(keys))

    def test_setup_generates_every_identity_password(self) -> None:
        for key in self._identity_keys():
            with self.subTest(key=key):
                self.assertIsNotNone(
                    re.search(
                        rf"{key}=\$\(env_secret \S+ {key} generate_key_authorizer_password\)",
                        self.setup,
                    )
                )
                if key == 'CLIENT_CONFIGURATION_DB_PASSWORD':
                    self.assertIn("content = _set_env_value(content, key, os.environ[key])", self.setup)
                else:
                    self.assertIn(f'safe_sed "s|{key}=pass|{key}=${key}|g"', self.setup)

    def test_discovery_identity_is_added_to_existing_env_without_touching_other_secrets(self):
        marker = 'CLIENT_CONFIGURATION_DB_PASSWORD="$CLIENT_CONFIGURATION_DB_PASSWORD" python3 - <<\'PYEOF\'\n'
        code = self.setup.split(marker, 1)[1].split('\nPYEOF', 1)[0]
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary) / 'servidor'
            directory.mkdir()
            env_file = directory / '.env'
            values = {**os.environ, 'PYTHONPATH': str(ROOT), 'CLIENT_CONFIGURATION_DB_PASSWORD': 'a'*64}
            for original in ('OTHER_SECRET=preserved\n', 'OTHER_SECRET=preserved\nCLIENT_CONFIGURATION_DB_PASSWORD=pass\n'):
                env_file.write_text(original, encoding='utf-8')
                subprocess.run([sys.executable, '-c', code], cwd=temporary, env=values, check=True, capture_output=True)
                self.assertEqual(env_file.read_text(), 'OTHER_SECRET=preserved\nCLIENT_CONFIGURATION_DB_PASSWORD='+'a'*64+'\n')
            env_file.write_text('CLIENT_CONFIGURATION_DB_PASSWORD=pass\nCLIENT_CONFIGURATION_DB_PASSWORD=pass\n', encoding='utf-8')
            self.assertNotEqual(subprocess.run([sys.executable, '-c', code], cwd=temporary, env=values, capture_output=True).returncode, 0)

    def test_generated_values_match_the_format_validators(self) -> None:
        # generate_key_authorizer_password produz hex de 64 caracteres,
        # aceito pelos validadores [A-Za-z0-9_-]{32,128} de
        # control_plane_roles.py e install.sh.
        self.assertIn("generate_key_authorizer_password() {", self.setup)
        body = self.setup[
            self.setup.index("generate_key_authorizer_password() {"):
        ]
        self.assertRegex(body, r"openssl rand -hex 32\n")

    def test_secret_key_base_meets_minimum_length_and_delimiter_safety(self) -> None:
        self.assertIn(
            "SECRET_KEY_BASE=$(env_secret servidor/.env SECRET_KEY_BASE generate_secret_key_base)",
            self.setup,
        )
        self.assertIn(
            'safe_sed "s|SECRET_KEY_BASE=pass|SECRET_KEY_BASE=$SECRET_KEY_BASE|g" servidor/.env',
            self.setup,
        )
        match = re.search(
            r"(?ms)^generate_secret_key_base\(\)\s*\{.*?^\}",
            self.setup,
        )
        self.assertIsNotNone(match, "generate_secret_key_base() not found in setup.sh")
        assert match is not None
        script = f"{match.group(0)}\ngenerate_secret_key_base\n"
        generated: list[str] = []
        for _ in range(2):
            completed = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", script],
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            value = completed.stdout
            self.assertGreaterEqual(len(value), 64)
            self.assertNotIn("\n", value)
            self.assertNotIn("\r", value)
            self.assertFalse(any(ch in value for ch in "|&\\ \t"))
            self.assertRegex(value, r"^[A-Za-z0-9+/=]+$")
            generated.append(value)
        self.assertNotEqual(generated[0], generated[1])

    def test_setup_provisions_shared_service_hmacs_before_runtime(self) -> None:
        for key in ("STUDIO_GATEWAY_HMAC_SECRET", "PROJECTS_API_HMAC_SECRET"):
            self.assertIn(
                f"{key}=$(env_secret servidor/.env {key} generate_hmac_secret)",
                self.setup,
            )
            for env in ("servidor/.env", "studio/.env"):
                self.assertIn(
                    f'safe_sed "s|^{key}=.*|{key}=${key}|g" {env}', self.setup
                )

    def test_analytics_secret_is_required_only_in_studio(self) -> None:
        self.assertNotIn(
            "for required_key in STUDIO_GATEWAY_HMAC_SECRET PROJECTS_API_HMAC_SECRET STUDIO_ANALYTICS_HMAC_SECRET",
            self.setup,
        )
        self.assertIn("read_env_value studio/.env STUDIO_ANALYTICS_HMAC_SECRET", self.setup)

    def test_env_example_has_no_other_placeholder_db_password(self) -> None:
        leftovers = [
            line.split("=", 1)[0]
            for line in self.example.splitlines()
            if line.startswith(("DB_PASSWORD=", "PASSWORD=")) or
            ("_PASSWORD=pass" in line and not IDENTITY_PASSWORD_RE.match(line)
             and not line.startswith(("#", "POSTGRES_PASSWORD=", "SMTP_PASS",
                                      "DASHBOARD_PASSWORD=", "META_GUEST_PASSWORD=",
                                      "ACCESS_RATE_REDIS_PASSWORD=")))
        ]
        self.assertEqual(leftovers, [], f"senhas sem contrato de geracao: {leftovers}")

    def test_setup_summary_and_validators_cover_access_and_redis_secrets(self) -> None:
        verify = (ROOT / "servidor" / "verify_key_config.sh").read_text(encoding="utf-8")
        for key in (
            "ACCESS_ADMISSION_SECRET",
            "ACCESS_RATE_REDIS_PASSWORD",
            "ASSISTANT_EXECUTION_HMAC_SECRET",
            "EDGE_BUNDLER_HMAC_SECRET",
        ):
            with self.subTest(key=key):
                self.assertIn(key, self.setup)
                self.assertIn(key, verify)
        self.assertIn(
            "ASSISTANT_EXECUTION_HMAC_SECRET=$(env_secret servidor/.env ASSISTANT_EXECUTION_HMAC_SECRET generate_hmac_secret)",
            self.setup,
        )
        self.assertIn(
            'safe_sed "s|^ASSISTANT_EXECUTION_HMAC_SECRET=.*|ASSISTANT_EXECUTION_HMAC_SECRET=$ASSISTANT_EXECUTION_HMAC_SECRET|g" servidor/.env',
            self.setup,
        )
        self.assertNotIn(
            'safe_sed "s|^ASSISTANT_EXECUTION_HMAC_SECRET=.*|ASSISTANT_EXECUTION_HMAC_SECRET=$ASSISTANT_EXECUTION_HMAC_SECRET|g" studio/.env',
            self.setup,
        )
        self.assertNotIn(
            "ASSISTANT_EXECUTION_HMAC_SECRET",
            (ROOT / "studio" / ".env.example").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "EDGE_BUNDLER_HMAC_SECRET=$(env_secret servidor/.env EDGE_BUNDLER_HMAC_SECRET generate_hmac_secret)",
            self.setup,
        )
        self.assertIn(
            'safe_sed "s|^EDGE_BUNDLER_HMAC_SECRET=.*|EDGE_BUNDLER_HMAC_SECRET=$EDGE_BUNDLER_HMAC_SECRET|g" servidor/.env',
            self.setup,
        )
        self.assertNotIn(
            'safe_sed "s|^EDGE_BUNDLER_HMAC_SECRET=.*|EDGE_BUNDLER_HMAC_SECRET=$EDGE_BUNDLER_HMAC_SECRET|g" studio/.env',
            self.setup,
        )
        self.assertNotIn(
            "EDGE_BUNDLER_HMAC_SECRET",
            (ROOT / "studio" / ".env.example").read_text(encoding="utf-8"),
        )
        api_compose = (ROOT / "servidor" / "docker-compose-api.yml").read_text(encoding="utf-8")
        bundler_block = api_compose.split("\n  edge-bundler:", 1)[1].split("\n  projects-api:", 1)[0]
        api_block = api_compose.split("\n  projects-api:", 1)[1].split("\n  postgres-meta-global:", 1)[0]
        self.assertIn("EDGE_BUNDLER_HMAC_SECRET: ${EDGE_BUNDLER_HMAC_SECRET:?", bundler_block)
        self.assertIn("EDGE_BUNDLER_HMAC_SECRET: ${EDGE_BUNDLER_HMAC_SECRET:?", api_block)
        studio_compose = (ROOT / "studio" / "docker-compose.yml").read_text(encoding="utf-8")
        nginx_block = studio_compose.split("\n  nginx:", 1)[1].split("\n  studio-assistant:", 1)[0]
        assistant_block = studio_compose.split("\n  studio-assistant:", 1)[1].split("\n  studio:", 1)[0]
        self.assertNotIn("ASSISTANT_EXECUTION_HMAC_SECRET", nginx_block)
        self.assertIn("ASSISTANT_EXECUTION_HMAC_SECRET", assistant_block)
        self.assertIn("ACCESS_ADMIN_CIDRS", self.setup)
        self.assertIn("PROJECT_RESOURCE_PROFILE", self.setup)
        self.assertIn("PROJECT_RES_", self.setup)
        self.assertIn("DEPLOYMENT_PROFILE", self.setup)

    def _seed_valid_env_tree(self, root: pathlib.Path) -> None:
        server = root / "servidor"
        studio = root / "studio"
        server.mkdir(parents=True, exist_ok=True)
        studio.mkdir(parents=True, exist_ok=True)
        fernet_key = "A" * 43 + "="
        logflare_enc = "B" * 43 + "="
        key_hex = lambda ch: ch * 64
        overrides = {
            "servidor/.env": {
                "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": fernet_key,
                "PROJECT_SECRETS_MASTER_KEY": "C" * 43 + "=",
                "PG_META_CRYPTO_KEY": key_hex("1"),
                "NGINX_HMAC_SECRET": key_hex("2"),
                "INTERNAL_HMAC_SECRET": key_hex("3"),
                "HOST_AGENT_HMAC_SECRET": key_hex("4"),
                "STUDIO_GATEWAY_HMAC_SECRET": key_hex("5"),
                "PROJECTS_API_HMAC_SECRET": key_hex("6"),
                "ASSISTANT_EXECUTION_HMAC_SECRET": key_hex("0"),
                "EDGE_BUNDLER_HMAC_SECRET": key_hex("9"),
                "ACCESS_ADMISSION_SECRET": key_hex("7"),
                "ACCESS_RATE_REDIS_PASSWORD": key_hex("8"),
                "KEY_AUTHORIZER_DB_PASSWORD": key_hex("a"),
                "ACCESS_ADMIN_CIDRS": "192.0.2.10/32,172.50.0.0/16",
                "PROJECTS_API_ALLOWED_IP_RANGES": "192.0.2.10/32,172.50.0.0/16",
                "PUSH_API_URL": "https://192.0.2.10:9091/api/internal/push",
                "HOST_PROJECT_ROOT": '"/opt/supabase"',
            },
            "servidor/.analytics.env": {
                "LOGFLARE_PUBLIC_ACCESS_TOKEN": key_hex("b"),
                "LOGFLARE_PRIVATE_ACCESS_TOKEN": key_hex("c"),
                "LOGFLARE_DB_ENCRYPTION_KEY": logflare_enc,
            },
            "servidor/.storage.env": {
                "SERVER_ADMIN_API_KEYS": key_hex("d"),
                "AUTH_ENCRYPTION_KEY": key_hex("e"),
            },
            "studio/.env": {
                "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": fernet_key,
                "NGINX_HMAC_SECRET": key_hex("2"),
                "INTERNAL_HMAC_SECRET": key_hex("3"),
                "STUDIO_GATEWAY_HMAC_SECRET": key_hex("5"),
                "PROJECTS_API_HMAC_SECRET": key_hex("6"),
                "STUDIO_ANALYTICS_HMAC_SECRET": key_hex("f"),
                "SERVER_DOMAIN": "https://192.0.2.10",
                "SUPABASE_PUBLIC_URL": "https://192.0.2.10:9091",
            },
            "studio/.analytics.env": {
                "LOGFLARE_PRIVATE_ACCESS_TOKEN": key_hex("c"),
            },
        }
        for rel, values in overrides.items():
            example = ROOT / f"{rel}.example"
            shutil.copy2(example, root / f"{rel}.example")
            lines = []
            for raw in example.read_text(encoding="utf-8").splitlines():
                if "=" in raw and not raw.startswith("#"):
                    k, _, v = raw.partition("=")
                    if k in values:
                        raw = f"{k}={values[k]}"
                    elif v == "pass" and k != "TRAEFIK_ACME_EMAIL":
                        raw = f"{k}=synthetic_value_1234567890abcdef"
                lines.append(raw)
            (root / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.chmod(root / rel, 0o600)
        assistant_secrets = root / "studio" / "secrets" / "assistant"
        assistant_secrets.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("MASTER_KEY", "12" * 32),
            ("GATEWAY_KEY", "34" * 32),
            ("EXECUTION_HMAC_SECRET", key_hex("0")),
        ):
            target = assistant_secrets / name
            target.write_text(value + "\n", encoding="utf-8")
            os.chmod(target, 0o600)

    @staticmethod
    def _replace_env_key(path: pathlib.Path, key: str, value: str) -> None:
        lines = [
            f"{key}={value}" if line.startswith(f"{key}=") else line
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_verify_key_config_validates_admission_and_redis_secrets(self) -> None:
        bash = shutil.which("bash")
        assert bash is not None
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            self._seed_valid_env_tree(root)
            verify_target = root / "servidor" / "verify_key_config.sh"
            shutil.copy2(ROOT / "servidor" / "verify_key_config.sh", verify_target)

            ok_res = subprocess.run([bash, str(verify_target)], capture_output=True, text=True)
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)

            cases = [
                ("servidor/.env", "ACCESS_ADMISSION_SECRET", "bad", "ACCESS_ADMISSION_SECRET"),
                ("servidor/.env", "ACCESS_RATE_REDIS_PASSWORD", "A" * 64, "ACCESS_RATE_REDIS_PASSWORD"),
                ("servidor/.env", "ASSISTANT_EXECUTION_HMAC_SECRET", "A" * 64, "ASSISTANT_EXECUTION_HMAC_SECRET"),
                ("servidor/.env", "ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64, "STUDIO_GATEWAY_HMAC_SECRET"),
                ("studio/secrets/assistant/EXECUTION_HMAC_SECRET", None, "d" * 64, "diverge"),
                ("studio/.env", "ASSISTANT_EXECUTION_HMAC_SECRET", "0" * 64, "studio/.env"),
                ("servidor/.env", "EDGE_BUNDLER_HMAC_SECRET", "A" * 64, "EDGE_BUNDLER_HMAC_SECRET"),
                ("servidor/.env", "EDGE_BUNDLER_HMAC_SECRET", "0" * 64, "ASSISTANT_EXECUTION_HMAC_SECRET"),
                ("studio/.env", "EDGE_BUNDLER_HMAC_SECRET", "9" * 64, "studio/.env"),
            ]
            for rel, key, bad_val, expected_msg in cases:
                with self.subTest(key=key or rel, bad_val=bad_val[:8]):
                    self._seed_valid_env_tree(root)
                    if key is None:
                        (root / rel).write_text(bad_val + "\n", encoding="utf-8")
                    elif rel == "studio/.env" and key in {
                        "ASSISTANT_EXECUTION_HMAC_SECRET",
                        "EDGE_BUNDLER_HMAC_SECRET",
                    }:
                        with (root / rel).open("a", encoding="utf-8") as handle:
                            handle.write(f"{key}={bad_val}\n")
                    else:
                        self._replace_env_key(root / rel, key, bad_val)
                    res = subprocess.run([bash, str(verify_target)], capture_output=True, text=True)
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn(expected_msg, res.stderr)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_validate_env_contract_checks_keys_secrets_cidrs_and_obsolete_vars(self) -> None:
        bash = shutil.which("bash")
        assert bash is not None
        fn_start = self.setup.index("validate_env_contract() {")
        fn_body = self.setup[fn_start:self.setup.index("\n}\n", fn_start) + 2]
        read_start = self.setup.index("read_env_value() {")
        read_body = self.setup[read_start:self.setup.index("\n}\n", read_start) + 2]
        script = (
            "set -euo pipefail\n"
            "print_status() { :; }\n"
            "print_success() { :; }\n"
            'print_error() { echo "$*" >&2; }\n'
            + read_body
            + "\n"
            + fn_body
            + "\nvalidate_env_contract\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            self._seed_valid_env_tree(root)
            ok_res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "ACCESS_ADMISSION_SECRET", "short")
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ACCESS_ADMISSION_SECRET", res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "ACCESS_RATE_REDIS_PASSWORD", "A" * 64)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ACCESS_RATE_REDIS_PASSWORD", res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("ASSISTANT_EXECUTION_HMAC_SECRET", res.stderr)

            self._seed_valid_env_tree(root)
            with (root / "studio/.env").open("a", encoding="utf-8") as handle:
                handle.write(f"ASSISTANT_EXECUTION_HMAC_SECRET={'0' * 64}\n")
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("studio/.env", res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "EDGE_BUNDLER_HMAC_SECRET", "0" * 64)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("EDGE_BUNDLER_HMAC_SECRET", res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "EDGE_BUNDLER_HMAC_SECRET", "A" * 64)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("EDGE_BUNDLER_HMAC_SECRET", res.stderr)

            self._seed_valid_env_tree(root)
            with (root / "studio/.env").open("a", encoding="utf-8") as handle:
                handle.write(f"EDGE_BUNDLER_HMAC_SECRET={'9' * 64}\n")
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("studio/.env", res.stderr)

            self._seed_valid_env_tree(root)
            self._replace_env_key(root / "servidor/.env", "ACCESS_ADMIN_CIDRS", "0.0.0.0/0")
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Validação de contrato falhou", res.stderr)

            self._seed_valid_env_tree(root)
            with (root / "servidor/.env").open("a", encoding="utf-8") as handle:
                handle.write("PROJECT_RESOURCE_PROFILE=small\n")
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Validação de contrato falhou", res.stderr)

            self._seed_valid_env_tree(root)
            kept = [
                line for line in (root / "servidor/.env").read_text(encoding="utf-8").splitlines()
                if not line.startswith("POSTGRES_ARCHIVE_MODE=")
            ]
            (root / "servidor/.env").write_text("\n".join(kept) + "\n", encoding="utf-8")
            os.chmod(root / "servidor/.env", 0o600)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Validação de contrato falhou", res.stderr)

            self._seed_valid_env_tree(root)
            os.chmod(root / "servidor/.env", 0o644)
            res = subprocess.run([bash, "-c", script], cwd=root, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("permissao invalida", res.stdout)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_env_secret_regenerates_change_me_placeholders_and_preserves_valid_values(self) -> None:
        bash = shutil.which("bash")
        assert bash is not None
        read_start = self.setup.index("read_env_value() {")
        read_body = self.setup[read_start:self.setup.index("\n}\n", read_start) + 2]
        sec_start = self.setup.index("env_secret() {")
        sec_body = self.setup[sec_start:self.setup.index("\n}\n", sec_start) + 2]
        with tempfile.TemporaryDirectory() as temporary:
            env_file = pathlib.Path(temporary) / ".env"
            env_file.write_text(
                "EMPTY_KEY=\n"
                "PASS_KEY=pass\n"
                "GW_KEY=change_me_gateway_secret\n"
                "API_KEY=change_me_projects_secret\n"
                "ANALYTICS_KEY=change_me_analytics_secret\n"
                "VALID_KEY=keep_real_secret_value\n",
                encoding="utf-8",
            )
            script = (
                "set -euo pipefail\n"
                + read_body
                + "\n"
                + sec_body
                + "\n"
                + "gen() { printf 'generated_value'; }\n"
                + f'for k in EMPTY_KEY PASS_KEY GW_KEY API_KEY ANALYTICS_KEY VALID_KEY; do printf "%s=%s\\n" "$k" "$(env_secret "{env_file}" "$k" gen)"; done\n'
            )
            res = subprocess.run([bash, "-c", script], capture_output=True, text=True, check=True)
            parsed = dict(line.split("=", 1) for line in res.stdout.splitlines())
            self.assertEqual(parsed["EMPTY_KEY"], "generated_value")
            self.assertEqual(parsed["PASS_KEY"], "generated_value")
            self.assertEqual(parsed["GW_KEY"], "generated_value")
            self.assertEqual(parsed["API_KEY"], "generated_value")
            self.assertEqual(parsed["ANALYTICS_KEY"], "generated_value")
            self.assertEqual(parsed["VALID_KEY"], "keep_real_secret_value")

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_rollback_removes_newly_created_files_and_restores_modified_files(self) -> None:
        bash = shutil.which("bash")
        assert bash is not None
        extract = lambda name: self.setup[
            self.setup.index(f"{name}() {{"):self.setup.index("\n}\n", self.setup.index(f"{name}() {{")) + 2
        ]
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            server = root / "servidor"
            server.mkdir()
            (server / ".env.example").write_text("NEW_KEY=pass\n", encoding="utf-8")
            existing = server / "existing.env"
            existing.write_text("OLD_KEY=original\n", encoding="utf-8")
            os.chmod(existing, 0o600)
            tx = root / "tx"
            tx.mkdir()
            script = (
                "set -euo pipefail\n"
                f'TRANSACTION_DIR="{tx}"\n'
                "MODIFIED_FILES=()\n"
                "CREATED_FILES=()\n"
                'print_status() { :; }\n'
                'print_warning() { :; }\n'
                'print_error() { echo "$*" >&2; }\n'
                + "\n".join(extract(n) for n in ("backup_file", "sync_env_from_example", "safe_sed", "rollback_transaction"))
                + "\n"
                + f'sync_env_from_example "{server}/.env.example" "{server}/.env" true\n'
                + f'safe_sed "s|NEW_KEY=pass|NEW_KEY=temp|" "{server}/.env"\n'
                + f'safe_sed "s|OLD_KEY=original|OLD_KEY=mutated|" "{existing}"\n'
                + "rollback_transaction\n"
            )
            res = subprocess.run([bash, "-c", script], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse((server / ".env").exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "OLD_KEY=original\n")
            self.assertEqual(existing.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
