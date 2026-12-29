"""Unit and behavior tests for local Zstd RFC 8878 internal HMAC replay protection."""

from __future__ import annotations

import asyncio
import io
import json
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import zstandard

ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "x" * 32)
from cryptography.fernet import Fernet  # noqa: E402

os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", Fernet.generate_key().decode())
os.environ.setdefault("PG_META_CRYPTO_KEY", Fernet.generate_key().decode())
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
os.environ.setdefault("EDGE_BUNDLER_HMAC_SECRET", "6" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "s" * 16)

from app import internal_service_auth as isa  # noqa: E402
from app import runtime_config  # noqa: E402
from app.internal_hmac import build_internal_hmac_headers  # noqa: E402


async def _call_middleware(
    middleware: isa.InternalServiceAuthenticationMiddleware,
    *,
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes = b"{}",
) -> tuple[int, dict]:
    raw_headers = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in headers.items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "headers": raw_headers,
    }
    delivered = False
    status_code = 0
    response_chunks: list[bytes] = []

    async def receive() -> dict:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            response_chunks.append(message.get("body", b""))

    await middleware(scope, receive, send)
    payload = json.loads(b"".join(response_chunks).decode("utf-8"))
    return status_code, payload


async def _ok_app(scope, receive, send) -> None:
    body = b'{"ok":true}'
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


def _signed_headers(nonce: str, *, path: str = "/projects", body: bytes = b"{}") -> dict[str, str]:
    return build_internal_hmac_headers(
        runtime_config.STUDIO_GATEWAY_HMAC_SECRET,
        "POST",
        f"http://projects-api:8000{path}",
        body,
        service="studio-nginx",
        nonce=nonce,
    )


class InternalHmacZstdNoncesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory(prefix="hmac-zstd-nonces-")
        self.store_path = pathlib.Path(self.tmpdir.name) / "hmac-nonces.zst"
        self.path_patcher = mock.patch.object(
            runtime_config, "INTERNAL_HMAC_NONCE_STORE_PATH", str(self.store_path)
        )
        self.path_patcher.start()
        await isa.close_internal_nonce_client()
        self.middleware = isa.InternalServiceAuthenticationMiddleware(_ok_app)

    async def asyncTearDown(self) -> None:
        await isa.close_internal_nonce_client()
        self.path_patcher.stop()
        self.tmpdir.cleanup()

    async def test_persists_rfc8878_zstd_magic_and_survives_restart(self) -> None:
        nonce = "AB" * 16
        headers = _signed_headers(nonce)
        first_status, first_body = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        self.assertEqual((first_status, first_body), (200, {"ok": True}))
        self.assertTrue(self.store_path.is_file())
        raw = self.store_path.read_bytes()
        self.assertEqual(raw[:4], b"\x28\xb5\x2f\xfd")
        decoded = zstandard.ZstdDecompressor().stream_reader(
            io.BytesIO(raw), read_across_frames=True
        ).read()
        entry = json.loads(decoded.decode("utf-8").strip())
        self.assertEqual(entry["k"], f"studio-nginx:{nonce.lower()}")
        self.assertGreater(entry["e"], time.time())

        await isa.close_internal_nonce_client()
        self.assertEqual(len(isa._nonce_expirations), 0)

        replay_status, replay_body = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        self.assertEqual(replay_status, 401)
        self.assertEqual(
            replay_body["detail"], "Unauthorized: Replayed internal HMAC signature"
        )

    async def test_same_worker_replay_short_circuits_in_memory_without_disk_lock(self) -> None:
        nonce = secrets.token_hex(16)
        headers = _signed_headers(nonce)
        first_status, _ = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        self.assertEqual(first_status, 200)
        with mock.patch.object(isa, "_exclusive_file_lock") as lock_mock:
            second_status, second_body = await _call_middleware(
                self.middleware, method="POST", path="/projects", headers=headers
            )
        lock_mock.assert_not_called()
        self.assertEqual(second_status, 401)
        self.assertEqual(
            second_body["detail"], "Unauthorized: Replayed internal HMAC signature"
        )

    async def test_cross_process_workers_share_nonce_store_and_tail_incrementally(self) -> None:
        nonce_a = secrets.token_hex(16)
        nonce_b = secrets.token_hex(16)
        nonce_c = secrets.token_hex(16)
        now = float(int(time.time()))
        self.assertTrue(await isa._claim_nonce("studio-nginx", nonce_a, now=now))
        first_stat = self.store_path.stat()

        self.assertTrue(await isa._claim_nonce("studio-nginx", nonce_b, now=now))
        second_stat = self.store_path.stat()
        self.assertEqual(second_stat.st_ino, first_stat.st_ino)
        self.assertGreater(second_stat.st_size, first_stat.st_size)

        raw = self.store_path.read_bytes()
        decoded = zstandard.ZstdDecompressor().stream_reader(
            io.BytesIO(raw), read_across_frames=True
        ).read()
        lines = [json.loads(line) for line in decoded.decode("utf-8").splitlines()]
        self.assertEqual(
            {item["k"] for item in lines},
            {f"studio-nginx:{nonce_a}", f"studio-nginx:{nonce_b}"},
        )

        worker_script = (
            "import asyncio, os, sys\n"
            f"sys.path.insert(0, {str(API_ROOT)!r})\n"
            "from app import internal_service_auth as isa\n"
            "async def run():\n"
            f"    r1 = await isa._claim_nonce('studio-nginx', {nonce_b!r}, now={now!r})\n"
            f"    r2 = await isa._claim_nonce('studio-nginx', {nonce_c!r}, now={now!r})\n"
            "    print(f'{int(r1)},{int(r2)}')\n"
            "asyncio.run(run())\n"
        )
        child_env = {
            **os.environ,
            "INTERNAL_HMAC_NONCE_STORE_PATH": str(self.store_path),
        }
        proc = subprocess.run(
            [sys.executable, "-c", worker_script],
            env=child_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "0,1")
        self.assertFalse(await isa._claim_nonce("studio-nginx", nonce_c, now=now))

    async def test_concurrent_same_nonce_allows_only_one_claim(self) -> None:
        nonce = secrets.token_hex(16)
        now = float(int(time.time()))
        results = await asyncio.gather(
            *[isa._claim_nonce("studio-nginx", nonce, now=now) for _ in range(8)]
        )
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 7)

    async def test_assistant_execution_nonce_shares_local_store(self) -> None:
        nonce = secrets.token_hex(16)
        now = float(int(time.time()))
        self.assertTrue(await isa._claim_nonce("assistant-execution", nonce, now=now))
        self.assertTrue(await isa._claim_nonce("studio-nginx", nonce, now=now))
        await isa.close_internal_nonce_client()
        self.assertFalse(await isa._claim_nonce("assistant-execution", nonce, now=now))
        self.assertFalse(await isa._claim_nonce("studio-nginx", nonce, now=now))

    async def test_expiry_compaction_reclaims_expired_records_atomically(self) -> None:
        base_now = float(int(time.time()))
        ttl = runtime_config.INTERNAL_HMAC_MAX_SKEW_SECONDS * 2 + 5
        old_nonce = secrets.token_hex(16)
        self.assertTrue(await isa._claim_nonce("studio-nginx", old_nonce, now=base_now))
        old_ino = self.store_path.stat().st_ino

        later_now = base_now + ttl + 10
        fresh_nonce = secrets.token_hex(16)
        self.assertTrue(await isa._claim_nonce("studio-nginx", fresh_nonce, now=later_now))
        new_stat = self.store_path.stat()
        self.assertNotEqual(new_stat.st_ino, old_ino)

        raw = self.store_path.read_bytes()
        self.assertEqual(raw[:4], b"\x28\xb5\x2f\xfd")
        decoded = zstandard.ZstdDecompressor().decompress(raw)
        entries = [json.loads(line) for line in decoded.decode("utf-8").splitlines()]
        self.assertEqual([item["k"] for item in entries], [f"studio-nginx:{fresh_nonce}"])

    async def test_corrupt_truncated_and_unwritable_store_fail_closed_503(self) -> None:
        nonce = secrets.token_hex(16)
        headers = _signed_headers(nonce)
        valid_frame = isa._compress_payload(
            isa._encode_record(f"studio-nginx:{secrets.token_hex(16)}", time.time() + 60)
        )
        corrupt_payloads = {
            "empty": b"",
            "non_zstd": b"not-a-zstd-frame",
            "truncated_checksum": valid_frame[:-2],
            "trailing_garbage": valid_frame + b"junk",
            "bad_json": isa._compress_payload(b"{broken\n"),
            "bad_schema": isa._compress_payload(b'{"foo":"bar"}\n'),
            "bool_expiry": isa._compress_payload(b'{"k":"studio-nginx:abcd","e":true}\n'),
            "nan_expiry": isa._compress_payload(b'{"k":"studio-nginx:abcd","e":NaN}\n'),
        }
        for label, payload in corrupt_payloads.items():
            with self.subTest(case=label):
                await isa.close_internal_nonce_client()
                self.store_path.write_bytes(payload)
                status, body = await _call_middleware(
                    self.middleware, method="POST", path="/projects", headers=headers
                )
                self.assertEqual(status, 503)
                self.assertEqual(
                    body["detail"], "Internal replay protection is unavailable"
                )
                self.assertNotIn(f"studio-nginx:{nonce}", isa._nonce_expirations)
                self.assertEqual(self.store_path.read_bytes(), payload)

        await isa.close_internal_nonce_client()
        blocker = pathlib.Path(self.tmpdir.name) / "not-a-dir"
        blocker.write_text("file", encoding="utf-8")
        unwritable_path = blocker / "hmac-nonces.zst"
        with mock.patch.object(
            runtime_config, "INTERNAL_HMAC_NONCE_STORE_PATH", str(unwritable_path)
        ):
            status, body = await _call_middleware(
                self.middleware, method="POST", path="/projects", headers=headers
            )
        self.assertEqual(status, 503)
        self.assertEqual(body["detail"], "Internal replay protection is unavailable")
        self.assertNotIn(f"studio-nginx:{nonce}", isa._nonce_expirations)

    def test_pruning_removes_expired_only_without_count_cap(self) -> None:
        self.assertFalse(hasattr(isa, "_MAX_TRACKED_NONCES"))
        now = float(int(time.time()))
        isa._nonce_expirations.clear()
        for idx in range(50):
            isa._nonce_expirations[f"studio-nginx:expired-{idx}"] = now - 1
        active_count = 20_005
        for idx in range(active_count):
            isa._nonce_expirations[f"studio-nginx:active-{idx}"] = now + 60
        isa._prune_expired_nonces_locked(now)
        self.assertEqual(len(isa._nonce_expirations), active_count)
        self.assertNotIn("studio-nginx:expired-0", isa._nonce_expirations)
        self.assertIn("studio-nginx:active-0", isa._nonce_expirations)
        self.assertIn(f"studio-nginx:active-{active_count - 1}", isa._nonce_expirations)

    def test_runtime_config_validation(self) -> None:
        base_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(API_ROOT),
            "DB_DSN": "postgresql://u:p@localhost:5432/db",
            "HOST_AGENT_HMAC_SECRET": "h" * 32,
            "PROJECT_SECRETS_MASTER_KEY": Fernet.generate_key().decode(),
            "PG_META_CRYPTO_KEY": Fernet.generate_key().decode(),
            "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "NGINX_HMAC_SECRET": "n" * 32,
            "STUDIO_GATEWAY_HMAC_SECRET": "g" * 32,
            "PROJECTS_API_HMAC_SECRET": "p" * 32,
            "ASSISTANT_EXECUTION_HMAC_SECRET": "5" * 64,
            "EDGE_BUNDLER_HMAC_SECRET": "6" * 64,
            "LOGFLARE_PRIVATE_ACCESS_TOKEN": "l" * 16,
        }

        ok_proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import app.runtime_config as cfg; "
                "assert cfg.INTERNAL_HMAC_NONCE_STORE_PATH == '/var/lib/projects-api/hmac-nonces.zst'; "
                "assert not hasattr(cfg, 'INTERNAL_HMAC_REDIS_PASSWORD'); "
                "assert not hasattr(cfg, 'INTERNAL_HMAC_REDIS_HOST')",
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)

        invalid_cases = (
            ("trailing_slash_store_path", {"INTERNAL_HMAC_NONCE_STORE_PATH": "/tmp/nonces/"}),
            ("missing_assistant_exec_secret", {"ASSISTANT_EXECUTION_HMAC_SECRET": None}),
            ("invalid_assistant_exec_secret", {"ASSISTANT_EXECUTION_HMAC_SECRET": "A" * 64}),
            (
                "assistant_exec_matches_gateway_hmac",
                {
                    "STUDIO_GATEWAY_HMAC_SECRET": "a" * 64,
                    "ASSISTANT_EXECUTION_HMAC_SECRET": "a" * 64,
                },
            ),
            ("missing_edge_bundler_secret", {"EDGE_BUNDLER_HMAC_SECRET": None}),
            ("invalid_edge_bundler_secret", {"EDGE_BUNDLER_HMAC_SECRET": "B" * 64}),
            (
                "edge_bundler_matches_assistant_hmac",
                {
                    "EDGE_BUNDLER_HMAC_SECRET": "5" * 64,
                },
            ),
        )
        for label, overrides in invalid_cases:
            with self.subTest(case=label):
                env = dict(base_env)
                for key, value in overrides.items():
                    if value is None:
                        env.pop(key, None)
                    else:
                        env[key] = value
                proc = subprocess.run(
                    [sys.executable, "-c", "import app.runtime_config"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"{label} unexpectedly succeeded")
                self.assertIn("RuntimeError", proc.stderr)


if __name__ == "__main__":
    unittest.main()
