"""Behavioral tests for encrypted config backups, safety retention, WAL archiving, and pg_hba generation."""

from __future__ import annotations

import base64
import gzip
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import yaml
from cryptography.fernet import Fernet

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = ROOT / "servidor"
GENERATE = SERVER / "generateProject"
LIB = GENERATE / "lib"
DB_DIR = SERVER / "volumes" / "db"


def _write_exec(path: pathlib.Path, content: str) -> pathlib.Path:
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path


def _make_fake_docker_for_capture(bin_dir: pathlib.Path) -> None:
    _write_exec(
        bin_dir / "docker",
        textwrap.dedent(
            """\
            #!/usr/bin/env bash
            set -euo pipefail
            if [[ "${1:-}" == "exec" ]]; then
              shift
              container="$1"; shift
              if [[ "${1:-}" == "pg_dump" ]]; then
                printf 'CREATE TABLE public.items (id int);\n'
                exit 0
              fi
              if [[ "${1:-}" == "psql" ]]; then
                case "$*" in
                  *"SHOW server_version"*) printf '17.12\n' ;;
                  *"pg_publication_tables"*) printf 'public.items\n' ;;
                  *) printf '\n' ;;
                esac
                exit 0
              fi
            fi
            exit 0
            """
        ),
    )


@unittest.skipIf(sys.platform == "win32", "requires POSIX bash")
class BackupConfigSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="backup-cfg-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        _make_fake_docker_for_capture(self.bin_dir)

        self.tenant_uuid = "11111111-2222-4333-8444-555555555555"
        self.project_ref = "demo_proj"
        self.secret_token = "super_secret_tenant_password_9f8e7d6c5b4a"
        self.master_key = Fernet.generate_key().decode("ascii")
        self.new_master_key = Fernet.generate_key().decode("ascii")

        self.fake_server = self.tmp / "servidor"
        proj_dir = self.fake_server / "projects" / self.project_ref
        (proj_dir / "nginx").mkdir(parents=True)
        (self.fake_server / "volumes/storage/objects" / self.tenant_uuid).mkdir(parents=True)
        (self.fake_server / "volumes/storage/objects" / self.tenant_uuid / "blob.txt").write_text(
            "tenant-object", encoding="utf-8"
        )
        shutil.copytree(LIB, self.fake_server / "generateProject/lib")
        (self.fake_server / ".env").write_text(
            textwrap.dedent(
                f"""\
                STORAGE_IMAGE=supabase/storage-api:v1.109.0
                STORAGE_DATA_PLANE_PROXY_IMAGE=nginx/nginx-unprivileged:1.31.11-alpine3.24-slim
                STORAGE_BACKEND=file
                STORAGE_FILE_BACKEND_PATH=/var/lib/storage
                STORAGE_INTERNAL_BUCKET=objects
                STORAGE_TENANT_DB_USER=supabase_storage_admin
                STORAGE_TENANT_HOST_REGEXP='^([0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}})[.]storage[.]internal$'
                STORAGE_RUN_AS_USER=1000:1000
                PROJECT_SECRETS_MASTER_KEY={self.master_key}
                """
            ),
            encoding="utf-8",
        )
        self.proj_dir = proj_dir
        (proj_dir / ".env").write_text(
            f"PROJECT_UUID={self.tenant_uuid}\nAUTH_DB_PASSWORD={self.secret_token}\n",
            encoding="utf-8",
        )
        (proj_dir / ".env").chmod(0o600)
        (proj_dir / "docker-compose.yml").write_text("services:\n  nginx: {}\n", encoding="utf-8")
        (proj_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        (proj_dir / "Dockerfile.extra").write_text("FROM scratch\n", encoding="utf-8")
        (proj_dir / "nginx" / f"nginx_{self.project_ref}.conf").write_text(
            "events {}\n", encoding="utf-8"
        )

    def _run_bash(self, script: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PATH"] = f"{self.bin_dir}:{env.get('PATH', '')}"
        env.pop("PROJECT_SECRETS_MASTER_KEY", None)
        env.pop("PROJECT_SECRETS_PREVIOUS_MASTER_KEYS", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, check=False)

    def _capture(self, dest_dir: pathlib.Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return self._run_bash(
            f'set -euo pipefail; '
            f'PROJECT_ROOT="{self.fake_server}"; '
            f'PROJECT_UUID="{self.tenant_uuid}"; '
            f'source "{self.fake_server / "generateProject/lib/storage_multitenant.sh"}"; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_capture "{self.project_ref}" "{dest_dir}"',
            extra_env=extra_env,
        )

    def test_capture_fails_without_master_key_when_project_config_exists(self) -> None:
        dest = self.tmp / "backup_no_key"
        res = self._capture(dest)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("PROJECT_SECRETS_MASTER_KEY", res.stderr)
        self.assertFalse(dest.exists())
        self.assertFalse(pathlib.Path(f"{dest}.tmp").exists())

        # Failing config capture (missing .env) must clean up partial tmp_dir.
        (self.proj_dir / ".env").unlink()
        dest_missing_env = self.tmp / "backup_missing_env"
        res_missing = self._capture(
            dest_missing_env, {"PROJECT_SECRETS_MASTER_KEY": self.master_key}
        )
        self.assertNotEqual(res_missing.returncode, 0)
        self.assertFalse(dest_missing_env.exists())
        self.assertFalse(pathlib.Path(f"{dest_missing_env}.tmp").exists())

    def test_decrypt_rejects_empty_and_whitespace_dest_dir(self) -> None:
        dest = self.tmp / "backup_empty_dest"
        res = self._capture(dest, {"PROJECT_SECRETS_MASTER_KEY": self.master_key})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        enc_path = dest / "config-snapshot.enc"
        cwd_dir = self.tmp / "safe_cwd"
        cwd_dir.mkdir(mode=0o755)
        for bad_dest in ("", "   "):
            with self.subTest(bad_dest=bad_dest):
                shell_res = subprocess.run(
                    [
                        "bash",
                        "-c",
                        f'set -euo pipefail; '
                        f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
                        f'backup_decrypt_config_snapshot "{enc_path}" "{bad_dest}" "{self.tenant_uuid}"',
                    ],
                    cwd=cwd_dir,
                    env={**os.environ, "PROJECT_SECRETS_MASTER_KEY": self.master_key},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(shell_res.returncode, 0)
                self.assertEqual(list(cwd_dir.iterdir()), [])
                self.assertEqual(stat.S_IMODE(cwd_dir.stat().st_mode), 0o755)

                py_res = subprocess.run(
                    [
                        sys.executable,
                        str(LIB / "backup_config_crypto.py"),
                        "decrypt",
                        "--archive",
                        str(enc_path),
                        "--dest",
                        bad_dest,
                        "--project-uuid",
                        self.tenant_uuid,
                    ],
                    cwd=cwd_dir,
                    env={**os.environ, "PROJECT_SECRETS_MASTER_KEY": self.master_key},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(py_res.returncode, 0)
                self.assertEqual(list(cwd_dir.iterdir()), [])
                self.assertEqual(stat.S_IMODE(cwd_dir.stat().st_mode), 0o755)

    def test_scripts_pin_master_key_without_exporting_saved_copy(self) -> None:
        for script_name in ("backup_project_impl.sh", "restore_project_impl.sh"):
            with self.subTest(script=script_name):
                source = (LIB / script_name).read_text(encoding="utf-8")
                self.assertIn(
                    "unset SERVER_PROJECT_SECRETS_MASTER_KEY SERVER_PROJECT_SECRETS_PREVIOUS_MASTER_KEYS",
                    source,
                )
                # Saved copies must be assigned after set +a, never while auto-export is active.
                before_save = source.split("SERVER_PROJECT_SECRETS_MASTER_KEY=", 1)[0]
                self.assertTrue(
                    before_save.rstrip().endswith("set +a"),
                    f"{script_name} saves SERVER_PROJECT_SECRETS_MASTER_KEY under set -a",
                )

    def test_capture_encrypts_configs_with_zero_plaintext_and_round_trips(self) -> None:
        dest = self.tmp / "backup_ok"
        res = self._capture(dest, {"PROJECT_SECRETS_MASTER_KEY": self.master_key})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        enc_path = dest / "config-snapshot.enc"
        self.assertTrue(enc_path.is_file())
        self.assertEqual(stat.S_IMODE(enc_path.stat().st_mode), 0o600)

        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["config_snapshot_included"])
        self.assertEqual(manifest["config_snapshot_file"], "config-snapshot.enc")
        self.assertEqual(manifest["kind"], "manual")
        self.assertFalse(manifest["is_safety_backup"])

        for item in dest.iterdir():
            if item.is_file():
                raw = item.read_bytes()
                self.assertNotIn(self.secret_token.encode("utf-8"), raw, item.name)
                if item.suffix == ".gz":
                    with gzip.open(item, "rb") as gz:
                        self.assertNotIn(self.secret_token.encode("utf-8"), gz.read(), item.name)

        verify_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{enc_path}" --verify-only "{self.tenant_uuid}"',
            {"PROJECT_SECRETS_MASTER_KEY": self.master_key},
        )
        self.assertEqual(verify_res.returncode, 0, verify_res.stderr)
        verified = json.loads(verify_res.stdout)
        self.assertTrue(verified["verified"])
        self.assertEqual(
            verified["files"],
            [
                ".env",
                "Dockerfile",
                "Dockerfile.extra",
                "docker-compose.yml",
                f"nginx/nginx_{self.project_ref}.conf",
            ],
        )

        restore_dir = self.tmp / "restored_cfg"
        dec_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{enc_path}" "{restore_dir}" "{self.tenant_uuid}"',
            {"PROJECT_SECRETS_MASTER_KEY": self.master_key},
        )
        self.assertEqual(dec_res.returncode, 0, dec_res.stderr)
        self.assertEqual((restore_dir / ".env").read_bytes(), (self.proj_dir / ".env").read_bytes())
        self.assertEqual(stat.S_IMODE((restore_dir / ".env").stat().st_mode), 0o600)
        self.assertEqual(
            (restore_dir / "docker-compose.yml").read_bytes(),
            (self.proj_dir / "docker-compose.yml").read_bytes(),
        )
        self.assertEqual(
            (restore_dir / "Dockerfile.extra").read_bytes(),
            (self.proj_dir / "Dockerfile.extra").read_bytes(),
        )
        self.assertEqual(
            (restore_dir / "nginx" / f"nginx_{self.project_ref}.conf").read_bytes(),
            (self.proj_dir / "nginx" / f"nginx_{self.project_ref}.conf").read_bytes(),
        )

        # Wrong key must fail without writing files.
        bad_dest = self.tmp / "restored_bad_key"
        wrong_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{enc_path}" "{bad_dest}" "{self.tenant_uuid}"',
            {"PROJECT_SECRETS_MASTER_KEY": self.new_master_key},
        )
        self.assertNotEqual(wrong_res.returncode, 0)
        self.assertFalse(bad_dest.exists())

        # Previous master key rotation must succeed.
        rot_dest = self.tmp / "restored_rotated"
        rot_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{enc_path}" "{rot_dest}" "{self.tenant_uuid}"',
            {
                "PROJECT_SECRETS_MASTER_KEY": self.new_master_key,
                "PROJECT_SECRETS_PREVIOUS_MASTER_KEYS": self.master_key,
            },
        )
        self.assertEqual(rot_res.returncode, 0, rot_res.stderr)
        self.assertEqual((rot_dest / ".env").read_bytes(), (self.proj_dir / ".env").read_bytes())

        # Mismatched UUID must fail.
        mismatch_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{enc_path}" --verify-only "99999999-9999-4999-8999-999999999999"',
            {"PROJECT_SECRETS_MASTER_KEY": self.master_key},
        )
        self.assertNotEqual(mismatch_res.returncode, 0)

        # Tampered ciphertext must fail authentication.
        envelope = json.loads(enc_path.read_text(encoding="utf-8"))
        ct = bytearray(base64.b64decode(envelope["ciphertext"]))
        ct[0] ^= 0xFF
        envelope["ciphertext"] = base64.b64encode(bytes(ct)).decode("ascii")
        tampered = self.tmp / "tampered.enc"
        tampered.write_text(json.dumps(envelope), encoding="utf-8")
        tampered_res = self._run_bash(
            f'set -euo pipefail; '
            f'source "{self.fake_server / "generateProject/lib/backup_core.sh"}"; '
            f'backup_decrypt_config_snapshot "{tampered}" --verify-only "{self.tenant_uuid}"',
            {"PROJECT_SECRETS_MASTER_KEY": self.master_key},
        )
        self.assertNotEqual(tampered_res.returncode, 0)


@unittest.skipIf(sys.platform == "win32", "requires POSIX bash")
class SafetyRetentionAndRestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="restore-safety-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.tenant_uuid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        self.project_ref = "demo_proj"
        self.master_key = Fernet.generate_key().decode("ascii")

    def _seed_snapshot(
        self,
        parent: pathlib.Path,
        snap_id: str,
        *,
        kind: str | None,
        created_at: int,
        project_uuid: str | None = None,
        is_safety_bool: bool | None = None,
    ) -> pathlib.Path:
        snap = parent / snap_id
        snap.mkdir(parents=True)
        manifest: dict[str, object] = {
            "format": 2,
            "project_uuid": project_uuid or self.tenant_uuid,
            "storage_tenant_id": project_uuid or self.tenant_uuid,
            "storage_layout": "tenant-namespace",
            "project_ref": self.project_ref,
            "pg_version": "17.12",
            "realtime_tables": "",
            "created_at": created_at,
        }
        if kind is not None:
            manifest["kind"] = kind
        if is_safety_bool is not None:
            manifest["is_safety_backup"] = is_safety_bool
        (snap / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return snap

    def test_prune_safety_snapshots_keeps_newest_and_never_touches_manual_or_incomplete(self) -> None:
        backups = self.tmp / "backups" / self.tenant_uuid
        now = int(time.time())
        ids = [
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
            "00000000-0000-4000-8000-000000000003",
            "00000000-0000-4000-8000-000000000004",
            "00000000-0000-4000-8000-000000000005",
        ]
        for idx, sid in enumerate(ids):
            self._seed_snapshot(backups, sid, kind="safety", created_at=now - (500 - idx * 100))

        manual_id = "10000000-0000-4000-8000-000000000001"
        legacy_id = "10000000-0000-4000-8000-000000000002"
        other_tenant_id = "10000000-0000-4000-8000-000000000003"
        incomplete_id = "10000000-0000-4000-8000-000000000004"
        self._seed_snapshot(backups, manual_id, kind="manual", created_at=now - 9000)
        self._seed_snapshot(backups, legacy_id, kind=None, created_at=now - 9000)
        self._seed_snapshot(
            backups,
            other_tenant_id,
            kind="safety",
            created_at=now - 9000,
            project_uuid="99999999-9999-4999-8999-999999999999",
        )
        self._seed_snapshot(backups, incomplete_id, kind="safety", created_at=now - 9000)
        (backups / f"{incomplete_id}.tmp").mkdir()

        res = subprocess.run(
            [
                "bash",
                "-c",
                f'set -euo pipefail; source "{LIB / "backup_core.sh"}"; '
                f'backup_prune_safety_snapshots "{backups}" "{ids[-1]}" "{self.tenant_uuid}"',
            ],
            env={**os.environ, "RESTORE_SAFETY_RETENTION_COUNT": "3"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((backups / ids[0]).exists())
        self.assertFalse((backups / ids[1]).exists())
        for kept in (ids[2], ids[3], ids[4], manual_id, legacy_id, other_tenant_id, incomplete_id):
            self.assertTrue((backups / kept).is_dir(), kept)
        self.assertIn(f"SAFETY_SNAPSHOT_PRUNED {ids[0]}", res.stderr)
        self.assertIn(f"SAFETY_SNAPSHOT_PRUNED {ids[1]}", res.stderr)

        # Retention days prunes aged safety snapshot while sparing current safety snapshot.
        old_id = "20000000-0000-4000-8000-000000000001"
        self._seed_snapshot(backups, old_id, kind=None, is_safety_bool=True, created_at=now - 10 * 86400)
        res_days = subprocess.run(
            [
                "bash",
                "-c",
                f'set -euo pipefail; source "{LIB / "backup_core.sh"}"; '
                f'backup_prune_safety_snapshots "{backups}" "{ids[-1]}" "{self.tenant_uuid}"',
            ],
            env={**os.environ, "RESTORE_SAFETY_RETENTION_COUNT": "0", "RESTORE_SAFETY_RETENTION_DAYS": "7"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_days.returncode, 0, res_days.stderr)
        self.assertFalse((backups / old_id).exists())
        for kept in (ids[2], ids[3], ids[4], manual_id):
            self.assertTrue((backups / kept).is_dir(), kept)

    def _build_restore_sandbox(self, *, fail_restore_psql: bool) -> tuple[pathlib.Path, pathlib.Path, str, str, list[str]]:
        sandbox = self.tmp / f"restore_sb_{'fail' if fail_restore_psql else 'ok'}"
        fake_server = sandbox / "servidor"
        proj_dir = fake_server / "projects" / self.project_ref
        (proj_dir / "nginx").mkdir(parents=True)
        (fake_server / "volumes/db").mkdir(parents=True)
        (fake_server / "volumes/db/graphql.sql").write_text("-- graphql\n", encoding="utf-8")
        (fake_server / "volumes/storage/objects" / self.tenant_uuid).mkdir(parents=True)
        (fake_server / "volumes/storage/objects" / self.tenant_uuid / "a.txt").write_text("ok", encoding="utf-8")
        shutil.copytree(LIB, fake_server / "generateProject/lib")

        # Replace external lifecycle helpers with minimal deterministic stubs while keeping
        # backup_core.sh and restore_project_impl.sh completely real.
        stub_lib = fake_server / "generateProject/lib"
        (stub_lib / "functions_config.sh").write_text(
            "functions_config_lock() { :; }\n"
            "functions_config_withdraw() { :; }\n"
            "functions_config_publish() { :; }\n",
            encoding="utf-8",
        )
        (stub_lib / "project_public_ref.sh").write_text(
            "project_public_ref_read() { echo abcdefghijklmnopqrst; }\n"
            "project_public_ref_assert() { return 0; }\n",
            encoding="utf-8",
        )
        (stub_lib / "tenant_reader_role.sh").write_text(
            "provision_platform_reader_role() { return 0; }\n"
            "grant_platform_reader_on_tenant() { return 0; }\n",
            encoding="utf-8",
        )
        (stub_lib / "tenant_meta_role.sh").write_text(
            "provision_tenant_meta_role() { return 0; }\n",
            encoding="utf-8",
        )
        (stub_lib / "tenant_service_roles.sh").write_text(
            f'tenant_auth_role_name() {{ echo "tenant_auth_{self.tenant_uuid.replace("-", "")}"; }}\n'
            f'tenant_rest_role_name() {{ echo "tenant_rest_{self.tenant_uuid.replace("-", "")}"; }}\n'
            "validate_tenant_service_password() { return 0; }\n"
            "provision_tenant_service_roles() { return 0; }\n"
            "reassign_tenant_auth_objects_to_auth_admin() { return 0; }\n",
            encoding="utf-8",
        )
        (stub_lib / "vector_lifecycle.sh").write_text(
            'source "$(dirname "${BASH_SOURCE[0]}")/storage_multitenant.sh"\n'
            "vector_validate_s3_credentials() { return 0; }\n"
            "vector_validate_database() { return 0; }\n"
            "vector_sync_project_wrappers() { return 0; }\n",
            encoding="utf-8",
        )
        (stub_lib / "storage_multitenant.sh").write_text(
            textwrap.dedent(
                f"""\
                storage_validate_bool() {{ return 0; }}
                storage_assert_project_identity() {{ return 0; }}
                storage_wait_global() {{ return 0; }}
                storage_validate_tenant() {{ return 0; }}
                storage_quiesce_tenant() {{ return 0; }}
                storage_patch_tenant_connection() {{ return 0; }}
                storage_assert_tenant_health() {{ return 0; }}
                storage_assert_project_gateway() {{ return 0; }}
                storage_run_and_assert_migrations() {{ return 0; }}
                storage_assert_namespace_target() {{ echo "{fake_server}/volumes/storage/objects/$1"; }}
                storage_validate_file_tree() {{ return 0; }}
                storage_validate_namespace_archive() {{ return 0; }}
                storage_remove_tenant_namespace() {{ rm -rf -- "{fake_server}/volumes/storage/objects/$1"; }}
                storage_extract_namespace_archive() {{
                  local tid="$1" arch="$2" target="{fake_server}/volumes/storage/objects/$1"
                  mkdir -p "$target"
                  tar -xzf "$arch" -C "$target"
                }}
                """
            ),
            encoding="utf-8",
        )

        (fake_server / ".env").write_text(
            textwrap.dedent(
                f"""\
                JWT_SECRET=test-jwt-secret-value-1234567890
                PROJECT_SECRETS_MASTER_KEY={self.master_key}
                RESTORE_SAFETY_RETENTION_COUNT=2
                """
            ),
            encoding="utf-8",
        )
        (proj_dir / ".env").write_text(
            textwrap.dedent(
                f"""\
                PROJECT_UUID={self.tenant_uuid}
                ANON_KEY_PROJETO=anon
                SERVICE_ROLE_KEY_PROJETO=service
                S3_PROTOCOL_CREDENTIAL_ID=cred
                S3_PROTOCOL_ACCESS_KEY_ID=access
                S3_PROTOCOL_ACCESS_KEY_SECRET=secret
                S3_PROTOCOL_ENABLED=true
                VECTOR_BUCKETS_ENABLED=false
                AUTH_DB_USER=tenant_auth_{self.tenant_uuid.replace("-", "")}
                POSTGREST_DB_USER=tenant_rest_{self.tenant_uuid.replace("-", "")}
                AUTH_DB_PASSWORD=auth_pass_distinct_12345678
                POSTGREST_DB_PASSWORD=rest_pass_distinct_87654321
                """
            ),
            encoding="utf-8",
        )
        (proj_dir / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

        bin_dir = sandbox / "bin"
        bin_dir.mkdir()
        _write_exec(
            bin_dir / "docker",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env bash
                set -euo pipefail
                cmd="${{1:-}}"
                if [[ "$cmd" == "inspect" ]]; then
                  if [[ "$*" == *"State.Running"* ]]; then echo "false"; fi
                  exit 0
                fi
                if [[ "$cmd" == "stop" || "$cmd" == "start" ]]; then
                  exit 0
                fi
                if [[ "$cmd" == "exec" ]]; then
                  shift
                  [[ "${{1:-}}" == "-i" ]] && shift
                  while [[ "${{1:-}}" == "-e" ]]; do shift 2; done
                  container="$1"; shift
                  if [[ "${{1:-}}" == "curl" ]]; then
                    printf '200'
                    exit 0
                  fi
                  if [[ "${{1:-}}" == "pg_dump" ]]; then
                    printf 'SELECT 1;\n'
                    exit 0
                  fi
                  if [[ "${{1:-}}" == "psql" ]]; then
                    query="$*"
                    if [[ "$query" == *"datname = '_supabase_{self.project_ref}'"* && "$query" == *"count(*)"* ]]; then
                      printf '1\n'
                    elif [[ "$query" == *"_prerestore"* && "$query" == *"count(*)"* ]]; then
                      printf '0\n'
                    elif [[ "$query" == *"pg_replication_slots"* && "$query" == *"count(*)"* ]]; then
                      printf '0\n'
                    elif [[ "$query" == *"SHOW server_version"* ]]; then
                      printf '17.12\n'
                    elif [[ "$query" == *"pg_publication_tables"* ]]; then
                      printf '\n'
                    elif [[ "{1 if fail_restore_psql else 0}" == "1" && "$query" == *"ON_ERROR_STOP=1"* && "$query" == *"-d _supabase_{self.project_ref}"* ]]; then
                      cat >/dev/null || true
                      echo "simulated psql restore failure" >&2
                      exit 1
                    else
                      cat >/dev/null || true
                    fi
                    exit 0
                  fi
                fi
                exit 0
                """
            ),
        )

        tenant_backups = fake_server / "backups" / self.tenant_uuid
        old_safety_ids = [
            "00000000-0000-4000-8000-000000000011",
            "00000000-0000-4000-8000-000000000012",
        ]
        now = int(time.time())
        self._seed_snapshot(tenant_backups, old_safety_ids[0], kind="safety", created_at=now - 2000)
        self._seed_snapshot(tenant_backups, old_safety_ids[1], kind="safety", created_at=now - 1000)

        source_id = "22222222-2222-4222-8222-222222222222"
        safety_id = "33333333-3333-4333-8333-333333333333"
        src = self._seed_snapshot(tenant_backups, source_id, kind="manual", created_at=now - 500)
        with gzip.open(src / "db.sql.gz", "wt", encoding="utf-8") as gz:
            gz.write("SELECT 1;\n")
        with gzip.open(src / "realtime-structure.sql.gz", "wt", encoding="utf-8") as gz:
            gz.write("SELECT 1;\n")
        with gzip.open(src / "realtime-migrations.sql.gz", "wt", encoding="utf-8") as gz:
            gz.write("SELECT 1;\n")
        import tarfile
        import io
        with tarfile.open(src / "storage.tar.gz", "w:gz") as tf:
            data = b"restored"
            info = tarfile.TarInfo("a.txt")
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))

        return fake_server, bin_dir, source_id, safety_id, old_safety_ids

    def test_restore_prunes_old_safety_snapshots_only_on_success(self) -> None:
        # Failure path must NOT prune any safety snapshots.
        fail_server, fail_bin, src_id, safety_id, old_ids = self._build_restore_sandbox(fail_restore_psql=True)
        fail_env = os.environ.copy()
        fail_env["PATH"] = f"{fail_bin}:{fail_env.get('PATH', '')}"
        fail_res = subprocess.run(
            ["bash", str(fail_server / "generateProject/lib/restore_project_impl.sh"), self.project_ref, src_id, safety_id],
            env=fail_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(fail_res.returncode, 0)
        self.assertIn(f"SAFETY_BACKUP_COMPLETE {safety_id}", fail_res.stderr, fail_res.stdout + fail_res.stderr)
        self.assertIn(f"ROLLBACK_COMPLETE {self.project_ref}={src_id}", fail_res.stderr, fail_res.stdout + fail_res.stderr)
        backups_fail = fail_server / "backups" / self.tenant_uuid
        for sid in (*old_ids, safety_id, src_id):
            self.assertTrue((backups_fail / sid).is_dir(), f"{sid}: {fail_res.stdout}\n{fail_res.stderr}")

        # Success path must prune oldest safety snapshot beyond count=2 while sparing manual backup.
        ok_server, ok_bin, src_id, safety_id, old_ids = self._build_restore_sandbox(fail_restore_psql=False)
        ok_env = os.environ.copy()
        ok_env["PATH"] = f"{ok_bin}:{ok_env.get('PATH', '')}"
        ok_res = subprocess.run(
            ["bash", str(ok_server / "generateProject/lib/restore_project_impl.sh"), self.project_ref, src_id, safety_id],
            env=ok_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
        self.assertIn("RESTORED ", ok_res.stdout)
        backups_ok = ok_server / "backups" / self.tenant_uuid
        self.assertFalse((backups_ok / old_ids[0]).exists())
        self.assertTrue((backups_ok / old_ids[1]).is_dir())
        self.assertTrue((backups_ok / safety_id).is_dir())
        self.assertTrue((backups_ok / src_id).is_dir())
        new_manifest = json.loads((backups_ok / safety_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(new_manifest["kind"], "safety")
        self.assertTrue(new_manifest["is_safety_backup"])
        self.assertTrue(new_manifest["config_snapshot_included"])


@unittest.skipIf(sys.platform == "win32", "requires POSIX bash")
class WalArchivingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="wal-archive-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.archive_dir = self.tmp / "wal-archive"
        self.src_dir = self.tmp / "pg_wal"
        self.src_dir.mkdir()
        self.script = DB_DIR / "archive-wal.sh"

    def _run_archive(self, *args: str, retention_hours: str = "168") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.script), *args],
            env={
                **os.environ,
                "POSTGRES_WAL_ARCHIVE_DIR": str(self.archive_dir),
                "POSTGRES_WAL_ARCHIVE_RETENTION_HOURS": retention_hours,
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_atomic_archive_idempotency_conflict_and_traversal_rejection(self) -> None:
        seg = "000000010000000000000001"
        src = self.src_dir / seg
        src.write_bytes(b"wal-bytes-v1")

        res = self._run_archive(str(src), seg)
        self.assertEqual(res.returncode, 0, res.stderr)
        archived = self.archive_dir / seg
        self.assertTrue(archived.is_file())
        self.assertEqual(archived.read_bytes(), b"wal-bytes-v1")
        self.assertEqual(stat.S_IMODE(archived.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.archive_dir.iterdir() if p.name.startswith(".")], [])

        # Idempotent retry succeeds.
        retry = self._run_archive(str(src), seg)
        self.assertEqual(retry.returncode, 0, retry.stderr)

        # Divergent retry refuses to overwrite.
        diff_src = self.src_dir / f"{seg}.alt"
        diff_src.write_bytes(b"wal-bytes-v2-divergent")
        conflict = self._run_archive(str(diff_src), seg)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertEqual(archived.read_bytes(), b"wal-bytes-v1")

        # Valid history and backup names succeed.
        hist_src = self.src_dir / "00000002.history"
        hist_src.write_bytes(b"1\t0/1000000\treason\n")
        self.assertEqual(self._run_archive(str(hist_src), "00000002.history").returncode, 0)
        bkp_name = "000000010000000000000001.00000028.backup"
        bkp_src = self.src_dir / bkp_name
        bkp_src.write_bytes(b"backup-label")
        self.assertEqual(self._run_archive(str(bkp_src), bkp_name).returncode, 0)

        # Path traversal, bad filenames, and symlink sources are rejected.
        for bad_name in (
            "../000000010000000000000002",
            "sub/000000010000000000000002",
            "000000010000000000000002/..",
            "evil.sh",
            ".hidden",
        ):
            with self.subTest(bad_name=bad_name):
                self.assertNotEqual(self._run_archive(str(src), bad_name).returncode, 0)

        link = self.src_dir / "000000010000000000000003"
        link.symlink_to(src)
        self.assertNotEqual(self._run_archive(str(link), "000000010000000000000003").returncode, 0)

    def test_retention_pruning_and_helper_env_flip(self) -> None:
        self.archive_dir.mkdir(parents=True)
        old_seg = self.archive_dir / "00000001000000000000000A"
        fresh_seg = self.archive_dir / "00000001000000000000000B"
        temp_file = self.archive_dir / ".00000001000000000000000C.tmp.1234"
        stray_file = self.archive_dir / "keep-me.txt"
        old_history = self.archive_dir / "00000002.history"
        old_backup = self.archive_dir / "000000010000000000000001.00000028.backup"
        for path in (old_seg, fresh_seg, temp_file, stray_file, old_history, old_backup):
            path.write_bytes(b"data")
        two_hours_ago = time.time() - 7200
        for aged in (old_seg, temp_file, stray_file, old_history, old_backup):
            os.utime(aged, (two_hours_ago, two_hours_ago))

        new_src = self.src_dir / "00000001000000000000000D"
        new_src.write_bytes(b"new-wal")
        res = self._run_archive(str(new_src), "00000001000000000000000D", retention_hours="1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(old_seg.exists())
        self.assertTrue(fresh_seg.exists())
        self.assertTrue(temp_file.exists())
        self.assertTrue(stray_file.exists())
        self.assertTrue(old_history.exists())
        self.assertTrue(old_backup.exists())

        env_file = self.tmp / "server.env"
        env_file.write_text("POSTGRES_ARCHIVE_MODE=off\nSECRET=keep\n", encoding="utf-8")
        env_file.chmod(0o600)
        helper_env = {**os.environ, "WAL_ENV_FILE": str(env_file), "POSTGRES_WAL_ARCHIVE_DIR": str(self.archive_dir)}
        enable = subprocess.run(
            ["bash", str(LIB / "wal_archiving.sh"), "enable", "72"],
            env=helper_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(enable.returncode, 0, enable.stderr)
        text = env_file.read_text(encoding="utf-8")
        self.assertIn("POSTGRES_ARCHIVE_MODE=on\n", text)
        self.assertIn("POSTGRES_WAL_ARCHIVE_RETENTION_HOURS=72\n", text)
        self.assertIn("SECRET=keep\n", text)
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)

        disable = subprocess.run(
            ["bash", str(LIB / "wal_archiving.sh"), "disable"],
            env=helper_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(disable.returncode, 0, disable.stderr)
        self.assertIn("POSTGRES_ARCHIVE_MODE=off\n", env_file.read_text(encoding="utf-8"))

        # Explicit local prune via wal_archiving.sh.
        old_seg.write_bytes(b"old-again")
        os.utime(old_seg, (two_hours_ago, two_hours_ago))
        prune_res = subprocess.run(
            ["bash", str(LIB / "wal_archiving.sh"), "prune", "1"],
            env={**helper_env, "WAL_PRUNE_LOCAL": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(prune_res.returncode, 0, prune_res.stderr)
        self.assertIn("WAL_PRUNED=1", prune_res.stdout)
        self.assertFalse(old_seg.exists())


@unittest.skipIf(sys.platform == "win32", "requires POSIX bash and mawk")
class ConfigurePgHbaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="pg-hba-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.script = DB_DIR / "configure-pg-hba.sh"

    def _mawk_path_bin(self) -> pathlib.Path:
        bin_dir = self.tmp / "mawk-bin"
        bin_dir.mkdir(exist_ok=True)
        mawk = shutil.which("mawk")
        self.assertIsNotNone(mawk, "mawk must be available to verify POSIX awk compatibility")
        assert mawk is not None
        awk_link = bin_dir / "awk"
        if not awk_link.exists():
            awk_link.symlink_to(mawk)
        return bin_dir

    def test_proc_net_route_fallback_works_with_mawk_without_strtonum(self) -> None:
        bin_dir = self._mawk_path_bin()
        route_file = self.tmp / "route"
        # Little-endian hex: 000032AC = 172.50.0.0/16, 000233AC = 172.51.2.0/28,
        # 0000007F = 127.0.0.0/8 (skip), 010032AC gateway (skip), default (skip).
        route_file.write_text(
            textwrap.dedent(
                """\
                Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT
                eth0\t00000000\t010032AC\t0003\t0\t0\t0\t00000000\t0\t0\t0
                lo\t0000007F\t00000000\t0001\t0\t0\t0\t000000FF\t0\t0\t0
                br0\t000032AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
                br1\t000233AC\t00000000\t0001\t0\t0\t0\tF0FFFFFF\t0\t0\t0
                eth0\t000010AC\t010032AC\t0003\t0\t0\t0\t0000FFFF\t0\t0\t0
                """
            ),
            encoding="utf-8",
        )
        out_path = self.tmp / "pg_hba.conf"
        res = subprocess.run(
            ["bash", str(self.script)],
            env={
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "PG_HBA_OUTPUT_PATH": str(out_path),
                "PG_HBA_PROC_ROUTE_PATH": str(route_file),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        rendered = out_path.read_text(encoding="utf-8")
        self.assertIn("172.50.0.0/16           scram-sha-256", rendered)
        self.assertIn("172.51.2.0/28           scram-sha-256", rendered)
        self.assertNotIn("127.0.0.0/8", rendered)
        self.assertNotIn("172.16.0.0/16", rendered)
        self.assertNotIn("0.0.0.0/0               scram-sha-256", rendered)

    def test_explicit_allowlist_excludes_unrelated_kernel_routes_and_enforces_deny(self) -> None:
        fake_bin = self.tmp / "ip-bin"
        fake_bin.mkdir()
        _write_exec(
            fake_bin / "ip",
            "#!/usr/bin/env bash\n"
            "printf '10.99.0.0/16 dev eth0 proto kernel scope link\\n'\n"
            "printf '192.168.42.0/24 dev wlan0 proto kernel scope link\\n'\n",
        )
        out_path = self.tmp / "pg_hba_explicit.conf"
        res = subprocess.run(
            ["bash", str(self.script)],
            env={
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "PG_HBA_OUTPUT_PATH": str(out_path),
                "SUPABASE_NETWORK_SUBNET": "172.50.0.0/16",
                "FUNCTIONS_DB_SUBNET": "172.51.2.0/28",
                "ANALYTICS_INTERNAL_SUBNET": "172.55.0.0/27",
                "STORAGE_CONTROL_SUBNET": "172.55.0.32/27",
                "CLIENT_CONFIGURATION_DATA_SUBNET": "172.55.0.64/27",
                "PG_HBA_ALLOWED_CIDRS": "172.54.0.0/23,10.0.0.0/08,192.0.2.0/33,2001:db8::/129",
                "PG_HBA_DENY_CIDRS": "172.54.0.0/23",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        rendered = out_path.read_text(encoding="utf-8")
        self.assertIn("172.54.0.0/23           reject", rendered)
        self.assertNotIn("172.54.0.0/23           scram-sha-256", rendered)
        for allowed in (
            "172.50.0.0/16",
            "172.51.2.0/28",
            "172.55.0.0/27",
            "172.55.0.32/27",
            "172.55.0.64/27",
            "10.0.0.0/08",
        ):
            self.assertIn(f"{allowed:<23} scram-sha-256", rendered)
        self.assertNotIn("192.0.2.0/33", rendered)
        self.assertNotIn("2001:db8::/129", rendered)
        self.assertNotIn("10.99.0.0/16", rendered)
        self.assertNotIn("192.168.42.0/24", rendered)
        self.assertLess(
            rendered.index("172.54.0.0/23           reject"),
            rendered.index("172.50.0.0/16           scram-sha-256"),
        )

    def test_empty_resolved_cidrs_fails_loud(self) -> None:
        empty_route = self.tmp / "empty_route"
        empty_route.write_text(
            "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n",
            encoding="utf-8",
        )
        out_path = self.tmp / "pg_hba_empty.conf"
        res_empty = subprocess.run(
            ["bash", str(self.script)],
            env={
                "PATH": f"{self._mawk_path_bin()}:/usr/bin:/bin",
                "PG_HBA_OUTPUT_PATH": str(out_path),
                "PG_HBA_PROC_ROUTE_PATH": str(empty_route),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_empty.returncode, 0)
        self.assertFalse(out_path.exists())

        res_catchall = subprocess.run(
            ["bash", str(self.script)],
            env={
                "PATH": f"{self._mawk_path_bin()}:/usr/bin:/bin",
                "PG_HBA_OUTPUT_PATH": str(out_path),
                "PG_HBA_ALLOWED_CIDRS": "0.0.0.0/0,::/0",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_catchall.returncode, 0)
        self.assertFalse(out_path.exists())

        res_all_denied = subprocess.run(
            ["bash", str(self.script)],
            env={
                "PATH": f"{self._mawk_path_bin()}:/usr/bin:/bin",
                "PG_HBA_OUTPUT_PATH": str(out_path),
                "SUPABASE_NETWORK_SUBNET": "172.50.0.0/16",
                "PG_HBA_DENY_CIDRS": "172.50.0.0/16",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_all_denied.returncode, 0)
        self.assertFalse(out_path.exists())


class ComposeAndEnvContractTests(unittest.TestCase):
    def test_wal_archive_hba_and_bounded_logging_in_compose_and_env_example(self) -> None:
        import ipaddress

        compose = yaml.safe_load((SERVER / "docker-compose.yml").read_text(encoding="utf-8"))
        db = compose["services"]["db"]
        cmd = [str(item) for item in db["command"]]
        self.assertIn("archive_mode=${POSTGRES_ARCHIVE_MODE:-off}", cmd)
        self.assertIn("archive_command=/usr/local/bin/archive-wal.sh %p %f", cmd)
        self.assertIn("./volumes/db/archive-wal.sh:/usr/local/bin/archive-wal.sh:ro", db["volumes"])
        self.assertIn("db-wal-archive:/var/lib/postgresql/wal-archive", db["volumes"])
        self.assertIn("db-wal-archive", compose["volumes"])

        db_env = db["environment"]
        expected_db_env = {
            "SUPABASE_NETWORK_SUBNET": "${SUPABASE_NETWORK_SUBNET}",
            "FUNCTIONS_DB_SUBNET": "${FUNCTIONS_DB_SUBNET:-172.51.2.0/28}",
            "ANALYTICS_INTERNAL_SUBNET": "${ANALYTICS_INTERNAL_SUBNET:-172.55.0.0/27}",
            "STORAGE_CONTROL_SUBNET": "${STORAGE_CONTROL_SUBNET:-172.55.0.32/27}",
            "CLIENT_CONFIGURATION_DATA_SUBNET": "${CLIENT_CONFIGURATION_DATA_SUBNET:-172.55.0.64/27}",
            "PG_HBA_ALLOWED_CIDRS": "${PG_HBA_ALLOWED_CIDRS:-}",
            "PG_HBA_DENY_CIDRS": "${PG_HBA_DENY_CIDRS:-}",
        }
        for key, value in expected_db_env.items():
            self.assertEqual(db_env[key], value)
        self.assertNotIn("PROJECT_GATEWAYS_SUBNET", str(db_env))

        # Every network attached to db must declare an explicit non-overlapping IPAM subnet.
        env_example = (SERVER / ".env.example").read_text(encoding="utf-8")
        env_map = {}
        for raw_line in env_example.splitlines():
            if "=" in raw_line and not raw_line.startswith("#"):
                k, _, v = raw_line.partition("=")
                env_map[k] = v

        db_net_names = set(db["networks"].keys())
        self.assertEqual(
            db_net_names,
            {
                "rede-supabase",
                "analytics-internal",
                "storage-control",
                "client-configuration-data",
                "functions-db",
            },
        )
        allocated: dict[str, ipaddress.IPv4Network] = {}
        for net_name, net_cfg in compose["networks"].items():
            ipam = (net_cfg or {}).get("ipam") or {}
            configs = ipam.get("config") or []
            if net_name in db_net_names:
                self.assertTrue(configs, f"network {net_name!r} attached to db lacks IPAM subnet")
            if not configs:
                continue
            subnet_expr = str(configs[0]["subnet"])
            if subnet_expr.startswith("${") and subnet_expr.endswith("}"):
                inner = subnet_expr[2:-1]
                var_name, _, default_val = inner.partition(":-")
                subnet_val = env_map.get(var_name) or default_val
            else:
                subnet_val = subnet_expr
            net_obj = ipaddress.ip_network(subnet_val, strict=True)
            assert isinstance(net_obj, ipaddress.IPv4Network)
            for other_name, other_net in allocated.items():
                self.assertFalse(
                    net_obj.overlaps(other_net),
                    f"network {net_name} ({net_obj}) overlaps {other_name} ({other_net})",
                )
            allocated[net_name] = net_obj

        for service_name in ("analytics", "vector"):
            with self.subTest(service=service_name):
                logging_cfg = compose["services"][service_name]["logging"]
                self.assertEqual(logging_cfg["driver"], "json-file")
                self.assertEqual(logging_cfg["options"]["max-size"], "50m")
                self.assertEqual(logging_cfg["options"]["max-file"], "5")

        for expected_line in (
            "POSTGRES_ARCHIVE_MODE=off",
            "POSTGRES_WAL_ARCHIVE_RETENTION_HOURS=168",
            "RESTORE_SAFETY_RETENTION_COUNT=3",
            "FUNCTIONS_DB_SUBNET=172.51.2.0/28",
            "ANALYTICS_INTERNAL_SUBNET=172.55.0.0/27",
            "STORAGE_CONTROL_SUBNET=172.55.0.32/27",
            "CLIENT_CONFIGURATION_DATA_SUBNET=172.55.0.64/27",
            "PG_HBA_ALLOWED_CIDRS=",
            "PG_HBA_DENY_CIDRS=",
        ):
            self.assertIn(f"\n{expected_line}\n", f"\n{env_example}\n")


if __name__ == "__main__":
    unittest.main()
