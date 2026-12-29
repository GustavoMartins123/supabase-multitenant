from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import http.client
import importlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import HTTPException
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
EDGE_BUNDLER_ROOT = ROOT / "servidor" / "edge-bundler"
KEY_AUTH_ROOT = ROOT / "servidor" / "key-authorizer"
HOST_AGENT_ROOT = ROOT / "servidor" / "host-agent"
LUA_ROOT = ROOT / "studio" / "nginx" / "lua"

for path_entry in (API_ROOT, EDGE_BUNDLER_ROOT, HOST_AGENT_ROOT):
    if str(path_entry) not in sys.path:
        sys.path.insert(0, str(path_entry))

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "h" * 64)
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", Fernet.generate_key().decode())
os.environ.setdefault("PG_META_CRYPTO_KEY", "m" * 48)
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("NGINX_HMAC_SECRET", "n" * 64)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "g" * 64)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "p" * 64)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "a" * 64)
os.environ.setdefault("EDGE_BUNDLER_HMAC_SECRET", "e" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "l" * 32)

from tools import configure_studio_runtime as runtime_tool  # noqa: E402
from app import internal_service_auth, pg_meta_crypto, runtime_config, security_tokens  # noqa: E402
from app.internal_hmac import build_internal_hmac_headers  # noqa: E402
from app.routers import assistant as assistant_router  # noqa: E402
from app.step_up_auth import STEP_UP_KEY_CONTEXT, resolve_step_up_grant  # noqa: E402
from hostagent import config as hostagent_config  # noqa: E402
from hostagent import host_agent_protocol  # noqa: E402
from hostagent import tls_renewal  # noqa: E402
import server as bundler_server  # noqa: E402


def _make_asgi_request(
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: list[tuple[str, str]] | None = None,
    internal_service: str | None = None,
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [(k.lower().encode("ascii"), v.encode("utf-8")) for k, v in (headers or [])],
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    req = Request(scope, receive=receive)
    if internal_service is not None:
        req.state.internal_service = internal_service
    return req


def _b64url_json(payload: dict) -> str:
    import base64

    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


def _load_key_authorizer_module(primary: str, previous: str):
    from app import access_policy, opaque_keys

    env_updates = {
        "DB_DSN": "postgresql://u:p@localhost:5432/db",
        "ACCESS_ADMISSION_SECRET": primary,
        "ACCESS_ADMISSION_SECRET_PREVIOUS": previous,
        "ACCESS_RATE_REDIS_PASSWORD": "r" * 32,
        "ACCESS_ADMIN_CIDRS": "127.0.0.1/32",
    }
    spec = importlib.util.spec_from_file_location(
        f"key_authorizer_dualkey_{secrets.token_hex(6)}",
        KEY_AUTH_ROOT / "app.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with (
        mock.patch.dict(os.environ, env_updates, clear=False),
        mock.patch.dict(sys.modules, {"opaque_keys": opaque_keys, "access_policy": access_policy}, clear=False),
    ):
        if str(KEY_AUTH_ROOT) not in sys.path:
            sys.path.insert(0, str(KEY_AUTH_ROOT))
        spec.loader.exec_module(module)
    return module


class TlsAutoRenewalAndDualKeyTests(unittest.TestCase):
    def test_configure_runtime_sequence_mode_and_backslash_env_value(self) -> None:
        updated = runtime_tool._set_env_value("FOO=old\nBAR=1\n", "FOO", r"a\1\n\\b")
        self.assertIn("FOO=a\\1\\n\\\\b\n", updated)
        self.assertIn("BAR=1\n", updated)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / "config"
            config_dir.mkdir()
            for name, _ in runtime_tool.AUTHELIA_RUNTIME_SEEDS:
                shutil.copyfile(
                    runtime_tool.CONFIG_TEMPLATE.parent / f"{name}.example",
                    config_dir / f"{name}.example",
                )
            server_env = root / "servidor.env"
            studio_env = root / "studio.env"
            server_env.write_text("STUDIO_GATEWAY_HMAC_SECRET=\nPROJECTS_API_HMAC_SECRET=\n", encoding="utf-8")
            studio_env.write_text(
                "STUDIO_GATEWAY_HMAC_SECRET=\nPROJECTS_API_HMAC_SECRET=\nSTUDIO_ANALYTICS_HMAC_SECRET=\n",
                encoding="utf-8",
            )
            server_env.chmod(0o600)
            studio_env.chmod(0o600)

            runtime_tool.configure_runtime(
                studio_origin="https://192.0.2.42:9091",
                target=config_dir / "configuration.runtime.yml",
                ssl_root=root / "ssl",
                secrets_root=root / "secrets",
                server_env=server_env,
                studio_env=studio_env,
                server_host="192.0.2.42",
                server_dns_host="backend.internal",
                server_tls_root=root / "traefik",
            )
            seq_mode = stat.S_IMODE((config_dir / ".studio-directory-sequence").stat().st_mode)
            self.assertEqual(seq_mode, 0o660)
            self.assertEqual(seq_mode & 0o002, 0)
            self.assertIn("STUDIO_ANALYTICS_HMAC_SECRET=", studio_env.read_text(encoding="utf-8"))
            self.assertNotIn("STUDIO_ANALYTICS_HMAC_SECRET=", server_env.read_text(encoding="utf-8"))

    def test_leaf_auto_renewal_reissues_only_expiring_cert_and_preserves_healthy_cert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ssl_root = root / "ssl"
            secrets_root = root / "secrets"
            traefik_root = root / "traefik"
            assistant_tls = root / "assistant" / "tls"
            server_ca = root / "servidor-certs" / "ca.pem"
            server_ca.parent.mkdir(parents=True)

            runtime_tool.generate_ca(ssl_root / "ca.pem", secrets_root / runtime_tool.CA_KEY_NAME, host="192.0.2.10", days=1825)
            shutil.copyfile(ssl_root / "ca.pem", server_ca)
            runtime_tool.issue_server_certificate(
                ssl_root, host="192.0.2.10", ca_certificate=ssl_root / "ca.pem",
                ca_key=secrets_root / runtime_tool.CA_KEY_NAME, days=5,
            )
            runtime_tool.issue_server_certificate(
                traefik_root, host="192.0.2.10", dns_host="api.internal",
                ca_certificate=ssl_root / "ca.pem", ca_key=secrets_root / runtime_tool.CA_KEY_NAME,
                days=825, cert_filename="tls.crt", key_filename="tls.key",
            )
            runtime_tool.issue_server_certificate(
                assistant_tls, host="studio-assistant",
                ca_certificate=ssl_root / "ca.pem", ca_key=secrets_root / runtime_tool.CA_KEY_NAME,
                only_host=True, days=825,
            )

            old_studio_cert = (ssl_root / "server.pem").read_bytes()
            healthy_traefik_cert = (traefik_root / "tls.crt").read_bytes()
            healthy_assistant_cert = (assistant_tls / "server.pem").read_bytes()

            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "tools" / "configure_studio_runtime.py"),
                    "--renew-if-needed",
                    "--leaf-renew-days", "30",
                    "--ca-renew-days", "180",
                    "--ssl-root", str(ssl_root),
                    "--secrets-root", str(secrets_root),
                    "--server-tls-root", str(traefik_root),
                    "--server-ca-target", str(server_ca),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertFalse(summary["renewed_ca"])
            self.assertEqual(summary["renewed_leaves"], ["studio"])
            self.assertNotEqual((ssl_root / "server.pem").read_bytes(), old_studio_cert)
            self.assertEqual((traefik_root / "tls.crt").read_bytes(), healthy_traefik_cert)
            self.assertEqual((assistant_tls / "server.pem").read_bytes(), healthy_assistant_cert)

            verify = subprocess.run(
                ["openssl", "verify", "-CAfile", str(ssl_root / "ca.pem"), "-verify_hostname", "nginx", str(ssl_root / "server.pem")],
                capture_output=True, text=True,
            )
            self.assertEqual(verify.returncode, 0, verify.stderr)
            self.assertEqual(stat.S_IMODE((ssl_root / "server.key").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((ssl_root / "server.pem").stat().st_mode), 0o644)

    def test_expiring_ca_creates_dual_ca_overlap_bundle_and_prunes_after_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ssl_root = root / "ssl"
            secrets_root = root / "secrets"
            traefik_root = root / "traefik"
            assistant_tls = root / "assistant" / "tls"
            server_ca = root / "servidor-certs" / "ca.pem"
            server_ca.parent.mkdir(parents=True)

            runtime_tool.generate_ca(ssl_root / "ca.pem", secrets_root / runtime_tool.CA_KEY_NAME, host="192.0.2.20", days=10)
            runtime_tool.issue_server_certificate(
                ssl_root, host="192.0.2.20", ca_certificate=ssl_root / "ca.pem",
                ca_key=secrets_root / runtime_tool.CA_KEY_NAME, days=10,
            )
            runtime_tool.issue_server_certificate(
                traefik_root, host="192.0.2.20", dns_host="backend.internal",
                ca_certificate=ssl_root / "ca.pem", ca_key=secrets_root / runtime_tool.CA_KEY_NAME,
                days=10, cert_filename="tls.crt", key_filename="tls.key",
            )
            runtime_tool.issue_server_certificate(
                assistant_tls, host="studio-assistant",
                ca_certificate=ssl_root / "ca.pem", ca_key=secrets_root / runtime_tool.CA_KEY_NAME,
                only_host=True, days=10,
            )

            old_leaf_backup = root / "old_studio_leaf.pem"
            shutil.copyfile(ssl_root / "server.pem", old_leaf_backup)

            result = runtime_tool.renew_private_tls_if_needed(
                ssl_root=ssl_root,
                secrets_root=secrets_root,
                server_tls_root=traefik_root,
                server_ca_target=server_ca,
                leaf_renew_days=30,
                ca_renew_days=180,
                leaf_days=825,
                ca_days=1825,
            )
            self.assertTrue(result["renewed_ca"])
            self.assertEqual(result["ca_cert_count"], 2)
            self.assertTrue(result["synced_server_ca"])
            self.assertEqual(set(result["renewed_leaves"]), {"studio", "traefik", "assistant"})
            self.assertEqual((ssl_root / "ca.pem").read_bytes(), server_ca.read_bytes())

            for candidate in (old_leaf_backup, ssl_root / "server.pem", traefik_root / "tls.crt", assistant_tls / "server.pem"):
                verify = subprocess.run(
                    ["openssl", "verify", "-CAfile", str(server_ca), str(candidate)],
                    capture_output=True, text=True,
                )
                self.assertEqual(verify.returncode, 0, f"{candidate}: {verify.stderr}")

            verify_dns = subprocess.run(
                ["openssl", "verify", "-CAfile", str(server_ca), "-verify_hostname", "backend.internal", str(traefik_root / "tls.crt")],
                capture_output=True, text=True,
            )
            self.assertEqual(verify_dns.returncode, 0, verify_dns.stderr)

            # Advance clock past the old CA expiry so renewal prunes the expired anchor cleanly.
            future = datetime.now(timezone.utc) + timedelta(days=15)
            pruned = runtime_tool.renew_private_tls_if_needed(
                ssl_root=ssl_root,
                secrets_root=secrets_root,
                server_tls_root=traefik_root,
                server_ca_target=server_ca,
                leaf_renew_days=30,
                ca_renew_days=180,
                now=future,
            )
            self.assertFalse(pruned["renewed_ca"])
            self.assertEqual(pruned["pruned_expired_cas"], 1)
            self.assertEqual(pruned["ca_cert_count"], 1)
            self.assertEqual(pruned["renewed_leaves"], [])
            self.assertEqual((ssl_root / "ca.pem").read_bytes(), server_ca.read_bytes())

    def test_host_agent_tls_renewal_skips_when_studio_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "servidor"
            root.mkdir()
            cfg = hostagent_config.AgentConfig(
                root=root,
                projects_root=root / "projects",
                scripts_dir=root / "generateProject",
                backups_root=root / "backups",
                dsn="postgresql://u:p@localhost:5432/db",
                hmac_secret="1" * 64,
                hmac_previous_secrets=("2" * 64,),
                tls_auto_renewal_interval=21600.0,
                worker_id="w1",
                poll_interval=2.0,
                heartbeat_interval=15.0,
                lease_seconds=60,
                state_refresh_interval=10.0,
                max_parallel_commands=1,
                shutdown_grace=10,
                schema_wait_timeout=10.0,
                db_command_timeout=10.0,
            )
            outcome = tls_renewal.run_tls_renewal_once(cfg, signal_reload=False)
            self.assertEqual(outcome["status"], "skipped")

    def test_pg_meta_crypto_decrypts_primary_and_previous_keys(self) -> None:
        primary = "primary-pg-meta-key-1234567890"
        previous = "previous-pg-meta-key-0987654321"
        uri = "postgresql://postgres:secret@db:5432/_supabase_demo"
        prev_ct = pg_meta_crypto.encrypt_postgres_meta_uri(uri, previous)
        prim_ct = pg_meta_crypto.encrypt_postgres_meta_uri(uri, primary)

        with mock.patch.dict(os.environ, {"PG_META_PREVIOUS_CRYPTO_KEYS": f" , {previous} , "}):
            self.assertEqual(pg_meta_crypto.decrypt_postgres_meta_uri(prim_ct, primary), uri)
            self.assertEqual(pg_meta_crypto.decrypt_postgres_meta_uri(prev_ct, primary), uri)
            self.assertTrue(
                pg_meta_crypto.verify_postgres_meta_authorization(
                    pg_meta_crypto.postgres_meta_authorization(previous),
                    primary,
                )
            )
            self.assertFalse(
                pg_meta_crypto.verify_postgres_meta_authorization(
                    pg_meta_crypto.postgres_meta_authorization("wrong-pg-meta-key-1234567890"),
                    primary,
                )
            )
            with self.assertRaises(ValueError):
                pg_meta_crypto.decrypt_postgres_meta_uri(
                    pg_meta_crypto.encrypt_postgres_meta_uri(uri, "wrong-pg-meta-key-1234567890"),
                    primary,
                )

    def test_runtime_config_service_key_transport_multifernet(self) -> None:
        old_key = Fernet.generate_key().decode()
        new_key = Fernet.generate_key().decode()
        old_token = Fernet(old_key.encode()).encrypt(b"service-role-secret")
        env = {
            "DB_DSN": "postgresql://u:p@localhost:5432/db",
            "HOST_AGENT_HMAC_SECRET": "h" * 64,
            "PROJECT_SECRETS_MASTER_KEY": Fernet.generate_key().decode(),
            "PG_META_CRYPTO_KEY": "m" * 48,
            "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": new_key,
            "STUDIO_SERVICE_KEY_PREVIOUS_ENCRYPTION_KEYS": old_key,
            "NGINX_HMAC_SECRET": "n" * 64,
            "STUDIO_GATEWAY_HMAC_SECRET": "g" * 64,
            "PROJECTS_API_HMAC_SECRET": "p" * 64,
            "ASSISTANT_EXECUTION_HMAC_SECRET": "a" * 64,
            "EDGE_BUNDLER_HMAC_SECRET": "e" * 64,
            "LOGFLARE_PRIVATE_ACCESS_TOKEN": "l" * 32,
        }
        with mock.patch.dict(os.environ, env, clear=False):
            reloaded = importlib.reload(runtime_config)
        try:
            self.assertIsInstance(reloaded.service_key_transport_fernet, MultiFernet)
            self.assertEqual(reloaded.service_key_transport_fernet.decrypt(old_token), b"service-role-secret")
            fresh_token = reloaded.service_key_transport_fernet.encrypt(b"fresh-secret")
            self.assertEqual(Fernet(new_key.encode()).decrypt(fresh_token), b"fresh-secret")
            with self.assertRaises(InvalidToken):
                Fernet(old_key.encode()).decrypt(fresh_token)
        finally:
            importlib.reload(runtime_config)

    def test_internal_service_auth_and_user_tokens_and_step_up_accept_previous_secret(self) -> None:
        primary_gw = "1" * 64
        prev_gw = "2" * 64
        wrong_gw = "3" * 64
        path = "/api/projects/health"

        with (
            mock.patch.object(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET", primary_gw),
            mock.patch.object(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET_PREVIOUS", (prev_gw,)),
            mock.patch.object(internal_service_auth, "_claim_nonce", mock.AsyncMock(return_value=True)),
        ):
            for secret, expected_ok in ((primary_gw, True), (prev_gw, True), (wrong_gw, False)):
                headers = build_internal_hmac_headers(secret, "GET", f"https://backend{path}", b"", service="studio-nginx")
                req = _make_asgi_request("GET", path, headers=list(headers.items()))
                result = asyncio.run(internal_service_auth.authenticate_internal_request(req))
                if expected_ok:
                    self.assertIsNone(result)
                else:
                    self.assertIsNotNone(result)
                    self.assertEqual(result.status_code, 403)

        primary_ng = "4" * 64
        prev_ng = "5" * 64
        now = int(time.time())
        sub = "11111111-1111-4111-8111-111111111111"
        encoded = _b64url_json({"sub": sub, "iat": now, "exp": now + 300, "aud": "projects-api"})
        for signing_secret, should_pass in ((primary_ng, True), (prev_ng, True), ("6" * 64, False)):
            sig = hmac.new(signing_secret.encode(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
            req = _make_asgi_request("GET", "/", headers=[("X-User-Token", f"v1.{encoded}.{sig}")])
            if should_pass:
                resolved = security_tokens.resolve_user_id_from_hmac_token(
                    req, secret=primary_ng, previous_secrets=(prev_ng,), max_clock_skew_seconds=30, now=now
                )
                self.assertEqual(str(resolved), sub)
            else:
                with self.assertRaises(HTTPException):
                    security_tokens.resolve_user_id_from_hmac_token(
                        req, secret=primary_ng, previous_secrets=(prev_ng,), max_clock_skew_seconds=30, now=now
                    )

        step_payload = _b64url_json({
            "sub": sub,
            "iat": now,
            "exp": now + 300,
            "login_session": "A" * 43,
            "action": "delete_project",
            "project": "abcdefghijklmnopqrst",
            "resource": "abcdefghijklmnopqrst",
            "jti": "B" * 22,
        })
        prev_step_key = hmac.new(prev_ng.encode(), STEP_UP_KEY_CONTEXT, hashlib.sha256).digest()
        prev_step_sig = hmac.new(prev_step_key, step_payload.encode("ascii"), hashlib.sha256).hexdigest()
        claims = resolve_step_up_grant(
            f"su1.{step_payload}.{prev_step_sig}",
            secret=primary_ng,
            previous_secrets=(prev_ng,),
            max_clock_skew_seconds=30,
            now=now,
        )
        self.assertEqual(claims["sub"], sub)

    def test_assistant_execution_proof_accepts_previous_and_rejects_wrong_secret(self) -> None:
        primary = "7" * 64
        previous = "8" * 64
        wrong = "9" * 64
        gateway_secret = "0" * 64
        ref = "abcdefghijklmnopqrst"
        user_token = "v1.token." + "z" * 32
        body = b'{"sql":"SELECT 1"}'
        body_hash = hashlib.sha256(body).hexdigest()

        with (
            mock.patch.object(runtime_config, "ASSISTANT_EXECUTION_HMAC_SECRET", primary),
            mock.patch.object(runtime_config, "ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS", (previous,)),
            mock.patch.object(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET", gateway_secret),
            mock.patch.object(internal_service_auth, "_claim_nonce", mock.AsyncMock(return_value=True)),
        ):
            for secret, should_pass in ((primary, True), (previous, True), (wrong, False)):
                ts = str(int(time.time()))
                nonce = secrets.token_hex(16)
                canonical = f"assistant-sql-execution-v1\n{ref}\n{user_token}\n{ts}\n{nonce}\n{body_hash}"
                proof = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
                req = _make_asgi_request(
                    "POST",
                    f"/api/projects/{ref}/assistant/sql",
                    body=body,
                    headers=[
                        ("X-User-Token", user_token),
                        ("X-Assistant-Execution-Timestamp", ts),
                        ("X-Assistant-Execution-Nonce", nonce),
                        ("X-Assistant-Execution-Proof", proof),
                    ],
                    internal_service="studio-nginx",
                )
                if should_pass:
                    asyncio.run(assistant_router._require_execution_proof(req, "sql", ref))
                else:
                    with self.assertRaises(HTTPException) as ctx:
                        asyncio.run(assistant_router._require_execution_proof(req, "sql", ref))
                    self.assertEqual(ctx.exception.status_code, 403)

    def test_edge_bundler_http_and_helper_accept_primary_and_previous_hmac(self) -> None:
        primary = "a" * 64
        previous = "b" * 64
        wrong = "c" * 64
        bundler_server._NONCE_STORE.clear()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), bundler_server.BundlerHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                "EDGE_BUNDLER_HMAC_SECRET": primary,
                "EDGE_BUNDLER_HMAC_SECRET_PREVIOUS": f" {previous} ",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                for secret, expected_status in ((primary, 422), (previous, 422), (wrong, 401)):
                    payload = b'{"files":"invalid"}'
                    ts = str(int(time.time()))
                    nonce = secrets.token_hex(32)
                    sig = hmac.new(secret.encode(), f"{ts}.{nonce}.".encode() + payload, hashlib.sha256).hexdigest()
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    conn.request(
                        "POST",
                        "/bundle",
                        body=payload,
                        headers={
                            "Content-Type": "application/json",
                            "Content-Length": str(len(payload)),
                            "X-Edge-Bundler-Timestamp": ts,
                            "X-Edge-Bundler-Nonce": nonce,
                            "X-Edge-Bundler-Signature": sig,
                        },
                    )
                    resp = conn.getresponse()
                    resp.read()
                    conn.close()
                    self.assertEqual(resp.status, expected_status)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_key_authorizer_accepts_primary_and_previous_admission_secrets(self) -> None:
        primary = "d" * 64
        previous = "e" * 64
        module = _load_key_authorizer_module(primary, previous)
        self.assertTrue(module._verify_admission_secret(primary))
        self.assertTrue(module._verify_admission_secret(previous))
        self.assertFalse(module._verify_admission_secret("f" * 64))
        with self.assertRaises(RuntimeError):
            _load_key_authorizer_module(primary, "not-hex")

    def test_host_agent_dual_hmac_signature_verification(self) -> None:
        primary = "1" * 64
        previous = "2" * 64
        issued_at = int(time.time())
        kwargs = {
            "command_id": "cmd-1",
            "command": "start_project",
            "project": "demo_app",
            "project_uuid": "11111111-1111-4111-8111-111111111111",
            "requested_by": None,
            "args": {},
            "issued_at": issued_at,
            "timeout_seconds": 60,
        }
        sig_prev = host_agent_protocol.command_signature(previous, **kwargs)
        self.assertTrue(
            any(
                host_agent_protocol.verify_command_signature(candidate, sig_prev, **kwargs)
                for candidate in (primary, previous)
            )
        )
        sig_wrong = host_agent_protocol.command_signature("3" * 64, **kwargs)
        self.assertFalse(
            any(
                host_agent_protocol.verify_command_signature(candidate, sig_wrong, **kwargs)
                for candidate in (primary, previous)
            )
        )

    def test_lua_hmac_modules_accept_primary_and_previous_secrets(self) -> None:
        runtime = shutil.which("luajit") or shutil.which("lua")
        self.assertIsNotNone(runtime, "luajit or lua required")
        assert runtime is not None

        script = r"""
package.path = "studio/nginx/lua/?.lua;studio/nginx/lua/?/init.lua;" .. package.path

local env_map = {}
local real_getenv = os.getenv
os.getenv = function(k) return env_map[k] end

local nonce_seen = {}
local req_headers = {}
local req_body = '{"ok":true}'
local req_uri = "/internal/users/directory"
local req_method = "GET"
local last_exit = nil

local function make_shared()
    return {
        safe_add = function(_, k)
            if nonce_seen[k] then return nil, "exists" end
            nonce_seen[k] = true
            return true
        end,
    }
end

local function make_ngx()
    return {
        HTTP_INTERNAL_SERVER_ERROR = 500,
        HTTP_UNAUTHORIZED = 401,
        HTTP_FORBIDDEN = 403,
        HTTP_BAD_REQUEST = 400,
        HTTP_REQUEST_ENTITY_TOO_LARGE = 413,
        HTTP_SERVICE_UNAVAILABLE = 503,
        HTTP_METHOD_NOT_ALLOWED = 405,
        ERR = 4,
        WARN = 5,
        var = { request_uri = req_uri, request_method = req_method, uri = req_uri, args = "" },
        header = {},
        log = function() end,
        say = function() end,
        time = function() return 1700000000 end,
        exit = function(code) last_exit = code; error({ __exit = code }) end,
        shared = {
            internal_hmac_nonces = make_shared(),
            push_worker_hmac_nonces = make_shared(),
        },
        req = {
            get_method = function() return req_method end,
            get_headers = function() return req_headers end,
            read_body = function() end,
            get_body_data = function() return req_body end,
            get_body_file = function() return nil end,
            clear_header = function(k) req_headers[k] = nil; req_headers[k:lower()] = nil end,
        },
    }
end

local function fake_digest(value)
    return "hash:" .. tostring(value)
end

package.loaded["resty.openssl.digest"] = {
    new = function()
        local buf = ""
        return {
            update = function(_, v) buf = buf .. v; return true end,
            final = function() return fake_digest(buf) end,
        }
    end,
}
package.loaded["resty.string"] = {
    to_hex = function(s) return s end,
}
package.loaded["resty.random"] = {
    bytes = function() return string.rep("0", 32) end,
}
package.loaded["security.secure_compare"] = {
    equals = function(a, b) return a == b end,
}
package.loaded["security.hmac_sha256"] = {
    hex = function(secret, payload)
        local acc = 0
        local combined = secret .. "|" .. payload
        for i = 1, #combined do
            acc = (acc * 131 + string.byte(combined, i)) % 0xffffffff
        end
        return string.format("%08x", acc):rep(8)
    end,
}

_G.ngx = make_ngx()
local internal_hmac = require("security.internal_hmac")
local hmac_sha256 = require("security.hmac_sha256")

local primary = string.rep("a", 64)
local previous = string.rep("b", 64)
local wrong = string.rep("c", 64)
env_map["PROJECTS_API_HMAC_SECRET_PREVIOUS"] = " " .. previous .. " "

local function signed_headers(secret, service, nonce)
    local body_hash = fake_digest(req_body)
    local canonical = internal_hmac.canonical(service, req_method, req_uri, 1700000000, nonce, body_hash)
    return {
        ["X-Internal-Version"] = "internal-hmac-v1",
        ["X-Internal-Service"] = service,
        ["X-Internal-Timestamp"] = "1700000000",
        ["X-Internal-Nonce"] = nonce,
        ["X-Internal-Signature"] = hmac_sha256.hex(secret, canonical),
    }
end

-- projects-api accepts primary and previous env secret and rejects wrong secret.
req_headers = signed_headers(primary, "projects-api", string.rep("1", 32))
assert(internal_hmac.verify_current_request(primary, "projects-api") == true)

req_headers = signed_headers(previous, "projects-api", string.rep("2", 32))
assert(internal_hmac.verify_current_request(primary, "projects-api") == true)

req_headers = signed_headers(wrong, "projects-api", string.rep("3", 32))
local ok, status = internal_hmac.verify_current_request(primary, "projects-api")
assert(ok == nil and status == 403)

-- logflare_internal_guard forwards STUDIO_ANALYTICS_HMAC_SECRET_PREVIOUS.
env_map["STUDIO_ANALYTICS_HMAC_SECRET"] = primary
env_map["STUDIO_ANALYTICS_HMAC_SECRET_PREVIOUS"] = previous
package.loaded["security.logflare_internal_guard"] = nil
local guard = require("security.logflare_internal_guard")
req_uri = "/_internal/logflare/api/sources"
ngx.var.uri = req_uri
ngx.var.request_uri = req_uri
req_method = "GET"
req_headers = signed_headers(previous, "studio-server", string.rep("4", 32))
assert(guard.check() == true)

req_headers = signed_headers(wrong, "studio-server", string.rep("5", 32))
local gok, gstatus = guard.check()
assert(gok == nil and gstatus == 403)

-- check_push_worker accepts INTERNAL_HMAC_SECRET_PREVIOUS and rejects wrong secret.
env_map["INTERNAL_HMAC_SECRET"] = primary
env_map["INTERNAL_HMAC_SECRET_PREVIOUS"] = previous
req_method = "POST"
req_uri = "/api/internal/push"
ngx.var.request_method = req_method
ngx.var.request_uri = req_uri

local function run_push(secret, nonce)
    local canonical = table.concat({ "push-v2", req_method, req_uri, "1700000000", nonce, fake_digest(req_body) }, "\n")
    req_headers = {
        ["X-Internal-Service"] = "push-worker",
        ["X-Internal-Timestamp"] = "1700000000",
        ["X-Internal-Nonce"] = nonce,
        ["X-Internal-Signature"] = hmac_sha256.hex(secret, canonical),
    }
    last_exit = nil
    local chunk, err = loadfile("studio/nginx/lua/security/check_push_worker.lua")
    assert(chunk, err)
    local pok, perr = pcall(chunk)
    if not pok then
        assert(type(perr) == "table" and perr.__exit, tostring(perr))
    end
    return last_exit
end

assert(run_push(primary, string.rep("6", 32)) == nil)
assert(run_push(previous, string.rep("7", 32)) == nil)
assert(run_push(wrong, string.rep("8", 32)) == 403)

os.getenv = real_getenv
print("lua dual-key ok")
"""
        proc = subprocess.run(
            [runtime, "-"],
            input=script,
            text=True,
            capture_output=True,
            check=False,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_entrypoint_exposes_previous_secrets_and_clears_exit_trap_on_signals(self) -> None:
        entrypoint = (ROOT / "studio" / "nginx" / "docker-entrypoint.sh").read_text(encoding="utf-8")
        for var in (
            "PROJECTS_API_HMAC_SECRET_PREVIOUS",
            "STUDIO_ANALYTICS_HMAC_SECRET_PREVIOUS",
            "INTERNAL_HMAC_SECRET_PREVIOUS",
        ):
            self.assertIn(f"env {var};", entrypoint)
        self.assertIn("trap 'trap - EXIT TERM INT; cleanup; exit 143' TERM", entrypoint)
        self.assertIn("trap 'trap - EXIT TERM INT; cleanup; exit 130' INT", entrypoint)
        self.assertIn("validate_ca_file", entrypoint)
        tls_renewal_src = (ROOT / "servidor" / "host-agent" / "hostagent" / "tls_renewal.py").read_text(encoding="utf-8")
        self.assertIn('.tmp.$$', tls_renewal_src)

    def test_mismatched_ca_key_fails_closed_and_missing_server_ca_is_synced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ssl_root = root / "ssl"
            secrets_root = root / "secrets"
            other_ssl = root / "other_ssl"
            other_secrets = root / "other_secrets"
            server_ca = root / "servidor-certs" / "ca.pem"
            server_ca.parent.mkdir(parents=True)

            runtime_tool.generate_ca(ssl_root / "ca.pem", secrets_root / runtime_tool.CA_KEY_NAME, host="192.0.2.30", days=1825)
            runtime_tool.generate_ca(other_ssl / "ca.pem", other_secrets / runtime_tool.CA_KEY_NAME, host="192.0.2.31", days=1825)

            # Missing server_ca_target is restored even when neither CA nor leaves need renewal.
            noop_sync = runtime_tool.renew_private_tls_if_needed(
                ssl_root=ssl_root,
                secrets_root=secrets_root,
                server_tls_root=root / "traefik",
                server_ca_target=server_ca,
                leaf_renew_days=30,
                ca_renew_days=180,
            )
            self.assertFalse(noop_sync["renewed_ca"])
            self.assertTrue(noop_sync["synced_server_ca"])
            self.assertEqual(server_ca.read_bytes(), (ssl_root / "ca.pem").read_bytes())

            # Mismatched ca.key must fail closed rather than defaulting to certificate index 0.
            shutil.copyfile(other_secrets / runtime_tool.CA_KEY_NAME, secrets_root / runtime_tool.CA_KEY_NAME)
            with self.assertRaises(runtime_tool.RuntimeConfigError):
                runtime_tool.inspect_tls_certificates(
                    ssl_root=ssl_root,
                    secrets_root=secrets_root,
                    server_tls_root=root / "traefik",
                )

    def test_host_agent_config_rejects_non_finite_or_negative_tls_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "servidor"
            (root / "projects").mkdir(parents=True)
            (root / "generateProject").mkdir(parents=True)
            (root / ".env").write_text(
                "\n".join(
                    (
                        f"HOST_AGENT_HMAC_SECRET={'1' * 64}",
                        "HOST_AGENT_DB_DSN=postgresql://u:p@localhost:5432/db",
                        "STUDIO_CACHE_INVALIDATION_URL=https://nginx:443",
                        f"PROJECTS_API_HMAC_SECRET={'2' * 64}",
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            for bad_value in ("nan", "inf", "-inf", "-1"):
                with self.subTest(value=bad_value):
                    with mock.patch.dict(os.environ, {"TLS_AUTO_RENEWAL_INTERVAL_SECONDS": bad_value}, clear=False):
                        with self.assertRaises(hostagent_config.ConfigError):
                            hostagent_config.load_config(root)


if __name__ == "__main__":
    unittest.main()
