"""Hardening de _write_env_whitelisted e _normalize_setting_value (SEC-02)."""

from __future__ import annotations

import concurrent.futures
import os
import pathlib
import re
import sys
import tempfile
import unittest

from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import project_settings as ps  # noqa: E402


class ProjectSettingsHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = pathlib.Path(self.tmp.name)

    def test_write_env_whitelisted_enforces_0o600_and_atomic_preservation(self) -> None:
        env_path = self.base / ".env"
        env_path.write_text(
            "# header\nJWT_EXPIRY=3600\nJWT_SECRET_PROJETO=keep-secret\n",
            encoding="utf-8",
        )
        os.chmod(env_path, 0o644)

        ps._write_env_whitelisted(
            env_path,
            {"JWT_EXPIRY": "7200", "DISABLE_SIGNUP": "true"},
        )

        mode = env_path.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        content = env_path.read_text(encoding="utf-8")
        self.assertIn("# header\n", content)
        self.assertIn("JWT_EXPIRY=7200\n", content)
        self.assertIn("DISABLE_SIGNUP=true\n", content)
        self.assertIn("JWT_SECRET_PROJETO=keep-secret\n", content)
        self.assertEqual(list(self.base.glob(".*.tmp")), [])

    def test_write_env_whitelisted_rejects_newline_carriage_return_and_nul(self) -> None:
        env_path = self.base / ".env"
        original = "JWT_EXPIRY=3600\nJWT_SECRET_PROJETO=immutable\n"
        env_path.write_text(original, encoding="utf-8")

        for injected in (
            "3600\nJWT_SECRET_PROJETO=hack",
            "3600\rJWT_SECRET_PROJETO=hack",
            "3600\x00JWT_SECRET_PROJETO=hack",
            "true\n",
        ):
            with self.subTest(injected=injected):
                with self.assertRaises(ValueError):
                    ps._write_env_whitelisted(env_path, {"JWT_EXPIRY": injected})
                self.assertEqual(env_path.read_text(encoding="utf-8"), original)

    def test_write_env_whitelisted_rejects_invalid_keys(self) -> None:
        env_path = self.base / ".env"
        env_path.write_text("JWT_EXPIRY=3600\n", encoding="utf-8")

        for bad_key in ("jwt_expiry", "1BAD", "BAD-KEY", "BAD=KEY", "BAD\nKEY", ""):
            with self.subTest(bad_key=bad_key):
                with self.assertRaises(ValueError):
                    ps._write_env_whitelisted(env_path, {bad_key: "100"})

    def test_write_and_read_env_whitelisted_reject_symlinks(self) -> None:
        victim = self.base / "victim.env"
        victim.write_text("JWT_EXPIRY=3600\n", encoding="utf-8")

        file_link = self.base / "link.env"
        file_link.symlink_to(victim)
        with self.assertRaises(ValueError):
            ps._write_env_whitelisted(file_link, {"JWT_EXPIRY": "7200"})
        with self.assertRaises(ValueError):
            ps._read_env_whitelisted(file_link)
        self.assertEqual(victim.read_text(encoding="utf-8"), "JWT_EXPIRY=3600\n")

        real_dir = self.base / "real_project"
        real_dir.mkdir()
        real_env = real_dir / ".env"
        real_env.write_text("JWT_EXPIRY=3600\n", encoding="utf-8")
        dir_link = self.base / "linked_project"
        dir_link.symlink_to(real_dir)
        with self.assertRaises(ValueError):
            ps._write_env_whitelisted(dir_link / ".env", {"JWT_EXPIRY": "7200"})
        with self.assertRaises(ValueError):
            ps._read_env_whitelisted(dir_link / ".env")
        self.assertEqual(real_env.read_text(encoding="utf-8"), "JWT_EXPIRY=3600\n")

    def test_normalize_setting_value_rejects_trailing_newline_and_system_schemas(self) -> None:
        for raw in ("true\n", "\rtrue", "3600\x00"):
            with self.subTest(raw=raw), self.assertRaises(HTTPException):
                ps._normalize_setting_value("DISABLE_SIGNUP", raw)

        for forbidden in (
            "pg_catalog",
            "public,information_schema",
            "_supavisor",
            "_realtime",
            "_analytics",
            "pg_toast_temp_1",
        ):
            with self.subTest(forbidden=forbidden), self.assertRaises(HTTPException):
                ps._normalize_setting_value("PGRST_DB_SCHEMAS", forbidden)

        self.assertEqual(
            ps._normalize_setting_value(
                "PGRST_DB_SCHEMAS", "public, storage, graphql_public, extensions, app_v1"
            ),
            "public,storage,graphql_public,extensions,app_v1",
        )

    def test_write_env_whitelisted_serializes_concurrent_updates(self) -> None:
        env_path = self.base / ".env"
        keys = [
            "DISABLE_SIGNUP",
            "ENABLE_EMAIL_SIGNUP",
            "ENABLE_EMAIL_AUTOCONFIRM",
            "ENABLE_ANONYMOUS_USERS",
            "ENABLE_PHONE_SIGNUP",
            "ENABLE_PHONE_AUTOCONFIRM",
            "JWT_EXPIRY",
            "GOTRUE_MAILER_OTP_EXP",
            "GOTRUE_PASSWORD_MIN_LENGTH",
            "PGRST_DB_MAX_ROWS",
            "PGRST_DB_POOL",
            "PGRST_DB_POOL_TIMEOUT",
            "PGRST_DB_POOL_ACQUISITION_TIMEOUT",
            "FILE_SIZE_LIMIT",
            "ENABLE_IMAGE_TRANSFORMATION",
            "S3_PROTOCOL_ENABLED",
            "VECTOR_BUCKETS_ENABLED",
            "VECTOR_MAX_BUCKETS",
            "VECTOR_MAX_INDEXES",
        ]
        env_path.write_text("JWT_SECRET_PROJETO=keep-me\n", encoding="utf-8")

        def update_one(idx: int) -> None:
            key = keys[idx]
            val = "true" if key in ps.BOOLEAN_SETTINGS else str(1000 + idx)
            ps._write_env_whitelisted(env_path, {key: val})

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(keys)) as pool:
            futures = [pool.submit(update_one, idx) for idx in range(len(keys))]
            for future in futures:
                future.result()

        lines = dict(
            line.split("=", 1)
            for line in env_path.read_text(encoding="utf-8").splitlines()
            if "=" in line
        )
        self.assertEqual(lines["JWT_SECRET_PROJETO"], "keep-me")
        for idx, key in enumerate(keys):
            expected = "true" if key in ps.BOOLEAN_SETTINGS else str(1000 + idx)
            self.assertEqual(lines.get(key), expected)
        self.assertEqual(env_path.stat().st_mode & 0o777, 0o600)

    def test_project_env_lock_rejects_symlink_lock_file(self) -> None:
        env_path = self.base / ".env"
        env_path.write_text("JWT_EXPIRY=3600\n", encoding="utf-8")
        victim = self.base / "victim"
        victim.write_text("untouched\n", encoding="utf-8")
        (self.base / ".env.lock").symlink_to(victim)
        with self.assertRaises(ValueError):
            ps._write_env_whitelisted(env_path, {"JWT_EXPIRY": "7200"})
        self.assertEqual(victim.read_text(encoding="utf-8"), "untouched\n")

    def test_implicit_flow_removed_and_ui_metadata_matches_backend(self) -> None:
        removed_key = "GOTRUE_EXTERNAL_IMPLICIT_FLOW_ENABLED"
        self.assertNotIn(removed_key, ps.SETTINGS_WHITELIST)
        self.assertNotIn(removed_key, ps.BOOLEAN_SETTINGS)
        self.assertNotIn(removed_key, ps.SETTING_TO_SERVICES)

        with self.assertRaises(HTTPException) as ctx:
            ps._normalize_settings_updates({removed_key: "true"})
        self.assertEqual(ctx.exception.status_code, 400)

        self.assertTrue(ps.BOOLEAN_SETTINGS.issubset(ps.SETTINGS_WHITELIST))
        self.assertTrue(set(ps.INTEGER_SETTING_RANGES).issubset(ps.SETTINGS_WHITELIST))
        self.assertTrue(set(ps.SETTING_TO_SERVICES).issubset(ps.SETTINGS_WHITELIST))

        metadata_path = (
            ROOT
            / "studio"
            / "seletor_de_projetos"
            / "lib"
            / "widgets"
            / "project_settings"
            / "env_settings_metadata.dart"
        )
        source = metadata_path.read_text(encoding="utf-8")
        self.assertNotIn(removed_key, source)

        settings_match = re.search(
            r"const\s+kEnvSettings\s*=\s*\[(.*?)\];",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(settings_match)
        ui_keys_list = re.findall(r"key:\s*'([A-Z0-9_]+)'", settings_match.group(1))
        self.assertEqual(len(ui_keys_list), len(set(ui_keys_list)))
        self.assertEqual(set(ui_keys_list), ps.SETTINGS_WHITELIST)

        booleans_match = re.search(
            r"const\s+kEnvBooleanKeys\s*=\s*\{(.*?)\};",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(booleans_match)
        ui_boolean_keys = set(re.findall(r"'([A-Z0-9_]+)'", booleans_match.group(1)))
        self.assertEqual(ui_boolean_keys, ps.BOOLEAN_SETTINGS)

        ranges_match = re.search(
            r"const\s+kEnvIntegerRanges\s*=\s*\{(.*?)\};",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(ranges_match)
        ui_range_keys = set(re.findall(r"'([A-Z0-9_]+)'\s*:", ranges_match.group(1)))
        self.assertEqual(ui_range_keys, set(ps.INTEGER_SETTING_RANGES))

        self.assertEqual(
            ps._normalize_setting_value(
                "FUNCTIONS_ALLOWED_NETWORK_HOSTS",
                "API.OpenAI.COM:443, [2001:4860:4860::8888]:8443",
            ),
            "[2001:4860:4860::8888]:8443,api.openai.com:443",
        )


if __name__ == "__main__":
    unittest.main()
