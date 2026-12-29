"""Contract and SSRF-boundary tests for Edge Function dependency validation and bundling service."""
from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import http.client
import importlib.util
import ipaddress
import json
import os
import pathlib
import secrets
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import AsyncMock, patch

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "servidor/api-internal"))
BUNDLER_ROOT = ROOT / "servidor/edge-bundler"

from app import edge_bundler


def _load_bundler_modules():
    previous_policy = sys.modules.get("policy")
    policy_spec = importlib.util.spec_from_file_location(
        "edge_bundler_policy", BUNDLER_ROOT / "policy.py"
    )
    assert policy_spec is not None and policy_spec.loader is not None
    policy_mod = importlib.util.module_from_spec(policy_spec)
    server_spec = importlib.util.spec_from_file_location(
        "edge_bundler_server", BUNDLER_ROOT / "server.py"
    )
    assert server_spec is not None and server_spec.loader is not None
    server_mod = importlib.util.module_from_spec(server_spec)
    try:
        sys.modules["policy"] = policy_mod
        policy_spec.loader.exec_module(policy_mod)
        server_spec.loader.exec_module(server_mod)
    finally:
        if previous_policy is None:
            sys.modules.pop("policy", None)
        else:
            sys.modules["policy"] = previous_policy
    return policy_mod, server_mod


bundler_policy, bundler_server = _load_bundler_modules()


class EdgeBundlerSmokeTests(unittest.TestCase):
    TEST_HMAC_SECRET = "9" * 64

    def setUp(self) -> None:
        bundler_server._NONCE_STORE.clear()

    def _signed_headers(
        self,
        raw_body: bytes,
        *,
        secret: str | None = None,
        ts: int | None = None,
        nonce: str | None = None,
    ) -> dict[str, str]:
        active_secret = self.TEST_HMAC_SECRET if secret is None else secret
        timestamp = str(int(time.time()) if ts is None else ts)
        req_nonce = secrets.token_hex(32) if nonce is None else nonce
        sig = hmac.new(
            active_secret.encode("utf-8"),
            f"{timestamp}.{req_nonce}.".encode("ascii") + raw_body,
            hashlib.sha256,
        ).hexdigest()
        return {
            "Content-Type": "application/json",
            "X-Edge-Bundler-Timestamp": timestamp,
            "X-Edge-Bundler-Nonce": req_nonce,
            "X-Edge-Bundler-Signature": sig,
        }

    def test_dependency_policy_allows_npm_jsr_node_and_blocks_remote_or_escaping_uris(self) -> None:
        files = [
            {"name": "deno.json", "content": '{"imports":{"@std/fmt/bytes":"jsr:@std/fmt@1/bytes"}}'},
            {"name": "index.ts", "content": '// comment https://ignored.example\nimport ms from "npm:ms@2.1.3";\nimport { format } from "@std/fmt/bytes";\nimport { Buffer } from "node:buffer";\n'},
        ]
        summary = edge_bundler.inspect_dependencies(files)
        self.assertEqual(summary, bundler_policy.inspect_dependencies(files))
        self.assertEqual(summary["npm"], ["npm:ms@2.1.3"])
        self.assertEqual(summary["jsr"], ["jsr:@std/fmt@1/bytes"])
        self.assertTrue(summary["requires_bundle"])

        for spec in ("https://evil.example/x.ts", "http://127.0.0.1/x.ts", "file:///etc/passwd", "data:text/plain,x", "../escape.ts", "/abs/path.ts"):
            with self.assertRaises(edge_bundler.DependencyPolicyError, msg=spec):
                edge_bundler.inspect_dependencies([{"name": "index.ts", "content": f'import x from "{spec}";'}])
            with self.assertRaises(bundler_policy.DependencyPolicyError, msg=spec):
                bundler_policy.inspect_dependencies([{"name": "index.ts", "content": f'import x from "{spec}";'}])

    def test_connect_proxy_rejects_private_ips_disallowed_hosts_and_non_443(self) -> None:
        self.assertFalse(bundler_server._is_public_global_ip("127.0.0.1"))
        self.assertFalse(bundler_server._is_public_global_ip("10.0.0.1"))
        self.assertFalse(bundler_server._is_public_global_ip("172.16.0.1"))
        self.assertFalse(bundler_server._is_public_global_ip("192.168.1.1"))
        self.assertFalse(bundler_server._is_public_global_ip("169.254.169.254"))
        self.assertFalse(bundler_server._is_public_global_ip("::ffff:127.0.0.1"))
        self.assertTrue(bundler_server._is_public_global_ip("104.16.25.34"))

        orig_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "registry.npmjs.org":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
            return orig_getaddrinfo(host, port, *args, **kwargs)

        with bundler_server._RegistryConnectProxy(frozenset({"registry.npmjs.org"})) as proxy_url:
            port = int(proxy_url.rsplit(":", 1)[1])
            for target in ("localhost:443", "evil.example.com:443", "registry.npmjs.org:80"):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                    sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                    resp = sock.recv(1024).decode()
                    self.assertTrue(resp.startswith("HTTP/1.1 403"), (target, resp))
            with patch.object(bundler_server.socket, "getaddrinfo", side_effect=fake_getaddrinfo):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                    sock.sendall(b"CONNECT registry.npmjs.org:443 HTTP/1.1\r\nHost: registry.npmjs.org:443\r\n\r\n")
                    resp = sock.recv(1024).decode()
                    self.assertTrue(resp.startswith("HTTP/1.1 403"), resp)

    def test_bundler_http_server_enforces_hmac_and_rpc_client_validates_eszip(self) -> None:
        import asyncio

        srv = ThreadingHTTPServer(("127.0.0.1", 0), bundler_server.BundlerHandler)
        port = srv.server_port
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        fake_eszip = b"ESZIP2.3\x00\x00\x00\x04unit"
        try:
            with patch.dict(os.environ, {"EDGE_BUNDLER_HMAC_SECRET": self.TEST_HMAC_SECRET, "EDGE_BUNDLER_URL": f"http://127.0.0.1:{port}"}):
                # Missing HMAC signature is rejected with 401.
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/bundle", body=b'{"files":[{"name":"index.ts","content":"Deno.serve(() => new Response())"}]}', headers={"Content-Type": "application/json"})
                self.assertEqual(conn.getresponse().status, 401)
                conn.close()

                # Signed client RPC decodes valid ESZIP and rejects disallowed import locally before HTTP call.
                files = [{"name": "index.ts", "content": 'import ms from "npm:ms@2.1.3"; Deno.serve(() => new Response(String(ms("1m"))));'}]
                with patch.object(bundler_server, "compile_function_eszip", return_value=fake_eszip):
                    out = asyncio.run(edge_bundler.bundle_function_eszip(files))
                self.assertEqual(out, fake_eszip)

                with self.assertRaises(edge_bundler.DependencyPolicyError):
                    asyncio.run(edge_bundler.bundle_function_eszip([{"name": "index.ts", "content": 'import x from "https://evil.example/a.ts";'}]))
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_private_registry_validation_runtime_config_proxy_and_redaction(self) -> None:
        import asyncio
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "internal-ca")])
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        ca_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")

        # URL & token & CA validation contract matches between api-internal and edge-bundler policy.
        self.assertEqual(edge_bundler.validate_registry_name(" corp-npm_1 "), "corp-npm_1")
        with self.assertRaises(edge_bundler.DependencyPolicyError):
            edge_bundler.validate_registry_name("-bad-start")
        for mod in (edge_bundler, bundler_policy):
            with self.assertRaises(mod.DependencyPolicyError):
                mod.validate_registry_url("http://npm.example.com")
            with self.assertRaises(mod.DependencyPolicyError):
                mod.validate_registry_url("https://user:pass@npm.example.com")
            with self.assertRaises(mod.DependencyPolicyError):
                mod.validate_registry_url("https://10.0.0.5/npm", allow_private_network=False)
            with self.assertRaises(mod.DependencyPolicyError):
                mod.validate_registry_url("https://npm.corp.internal:8080/npm", allow_private_network=False)
            with self.assertRaises(mod.DependencyPolicyError):
                mod.validate_registry_url("https://npm.corp.internal:80/npm", allow_private_network=True)
            self.assertEqual(
                mod.validate_registry_url("https://npm.corp.internal:8443/pkg", allow_private_network=True),
                ("https://npm.corp.internal:8443/pkg/", "npm.corp.internal", 8443, "/pkg/"),
            )
            with self.assertRaises(mod.DependencyPolicyError):
                mod.normalize_ca_pem("not a pem certificate")
            self.assertTrue(mod.normalize_ca_pem(ca_pem).startswith("-----BEGIN CERTIFICATE-----"))

        regs = [
            {
                "kind": "npm",
                "scope": "@corp",
                "registry_url": "https://npm.corp.internal:8443/npm",
                "auth_type": "bearer",
                "token": "synthetic-npm-token",
                "allow_private_network": True,
                "ca_pem": ca_pem,
            },
            {
                "kind": "npm",
                "scope": "",
                "registry_url": "https://artifactory.example.com/npm",
                "auth_type": "basic",
                "token": "reader:pw_basic_456",
                "allow_private_network": False,
                "ca_pem": "",
            },
            {
                "kind": "jsr",
                "scope": "",
                "registry_url": "https://jsr.corp.internal:9443",
                "auth_type": "bearer",
                "token": "tok_secret_jsr_789",
                "allow_private_network": True,
                "ca_pem": ca_pem,
            },
        ]
        normalized = edge_bundler.validate_registries_payload(regs)
        self.assertEqual(len(normalized), 3)

        # Duplicate active slots or missing credentials must be rejected.
        with self.assertRaises(edge_bundler.DependencyPolicyError):
            edge_bundler.validate_registries_payload([regs[0], {**regs[0], "registry_url": "https://other.example.com"}])
        with self.assertRaises(edge_bundler.DependencyPolicyError):
            edge_bundler.validate_registries_payload([{**regs[1], "token": ""}])

        # _prepare_registry_runtime writes $HOME/.npmrc, JSR_URL, DENO_AUTH_TOKENS, combined SSL_CERT_FILE.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root_path = pathlib.Path(td)
            home_dir = root_path / "home"
            home_dir.mkdir()
            endpoints, env_extra, isolate_cache, secret_files = bundler_server._prepare_registry_runtime(root_path, home_dir, normalized)
            self.assertTrue(isolate_cache)
            self.assertEqual(len(secret_files), 2)
            if os.name != "nt":
                for secret_path in secret_files:
                    self.assertEqual(secret_path.stat().st_mode & 0o777, 0o600)
            self.assertTrue(endpoints[("npm.corp.internal", 8443)])
            self.assertFalse(endpoints[("artifactory.example.com", 443)])
            self.assertTrue(endpoints[("jsr.corp.internal", 9443)])
            npmrc = (home_dir / ".npmrc").read_text(encoding="utf-8")
            self.assertIn("@corp:registry=https://npm.corp.internal:8443/npm/", npmrc)
            self.assertIn("//npm.corp.internal:8443/npm/:_authToken=synthetic-npm-token", npmrc)
            self.assertIn("registry=https://artifactory.example.com/npm/", npmrc)
            basic_b64 = base64.b64encode(b"reader:pw_basic_456").decode("ascii")
            self.assertIn(f"//artifactory.example.com/npm/:_auth={basic_b64}", npmrc)
            self.assertEqual(env_extra["JSR_URL"], "https://jsr.corp.internal:9443")
            self.assertEqual(env_extra["DENO_AUTH_TOKENS"], "tok_secret_jsr_789@jsr.corp.internal:9443")
            self.assertEqual(env_extra["DENO_TLS_CA_STORE"], "system")
            ca_bundle = pathlib.Path(env_extra["SSL_CERT_FILE"]).read_text(encoding="utf-8")
            self.assertEqual(ca_bundle.count("-----BEGIN CERTIFICATE-----"), ca_bundle_count := ca_bundle.count("-----END CERTIFICATE-----"))
            self.assertGreaterEqual(ca_bundle_count, 1)

            # Credential redaction hides both bearer tokens and basic base64 credentials.
            leaked = f"auth failed: synthetic-npm-token {basic_b64} reader:pw_basic_456"
            redacted = bundler_server._redact_credentials(leaked, normalized)
            self.assertNotIn("synthetic-npm-token", redacted)
            self.assertNotIn(basic_b64, redacted)
            self.assertNotIn("pw_basic_456", redacted)

        # _is_allowed_ip & _RegistryConnectProxy per-endpoint allow_private enforcement.
        self.assertFalse(bundler_server._is_allowed_ip("10.0.0.1", allow_private=False))
        self.assertTrue(bundler_server._is_allowed_ip("10.0.0.1", allow_private=True))
        self.assertFalse(bundler_server._is_allowed_ip("169.254.169.254", allow_private=True))
        self.assertFalse(bundler_server._is_allowed_ip("127.0.0.1", allow_private=True))
        with patch.dict(os.environ, {"EDGE_BUNDLER_ALLOW_LOOPBACK_FOR_TESTS": "1"}):
            self.assertTrue(bundler_server._is_allowed_ip("127.0.0.1", allow_private=True))
            self.assertFalse(bundler_server._is_allowed_ip("127.0.0.1", allow_private=False))

        orig_getaddrinfo = socket.getaddrinfo

        def resolve_mock(host, port, *args, **kwargs):
            mapping = {
                "npm.corp.internal": "169.254.169.254",
                "artifactory.example.com": "10.0.0.5",
            }
            if host in mapping:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host], port))]
            return orig_getaddrinfo(host, port, *args, **kwargs)

        with bundler_server._RegistryConnectProxy({("npm.corp.internal", 8443): True, ("artifactory.example.com", 443): False}) as proxy_url:
            pport = int(proxy_url.rsplit(":", 1)[1])
            with patch.object(bundler_server.socket, "getaddrinfo", side_effect=resolve_mock):
                for target in ("npm.corp.internal:8443", "artifactory.example.com:443", "npm.corp.internal:443"):
                    with socket.create_connection(("127.0.0.1", pport), timeout=5) as sock:
                        sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                        resp = sock.recv(1024).decode()
                        self.assertTrue(resp.startswith("HTTP/1.1 403"), (target, resp))

        # Bundler HTTP RPC forwards registries and surfaces redacted error output.
        srv = ThreadingHTTPServer(("127.0.0.1", 0), bundler_server.BundlerHandler)
        bport = srv.server_port
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        fake_eszip = b"ESZIP2.3\x00\x00\x00\x04priv"
        seen: list[list[dict]] = []
        try:
            with patch.dict(os.environ, {"EDGE_BUNDLER_HMAC_SECRET": self.TEST_HMAC_SECRET, "EDGE_BUNDLER_URL": f"http://127.0.0.1:{bport}"}):
                files = [{"name": "index.ts", "content": 'import x from "npm:@corp/pkg@1.0.0"; Deno.serve(() => new Response(String(x)));'}]

                def fake_compile(f, registries=None):
                    seen.append(list(registries or []))
                    return fake_eszip

                with patch.object(bundler_server, "compile_function_eszip", side_effect=fake_compile):
                    out = asyncio.run(edge_bundler.bundle_function_eszip(files, registries=[regs[0]]))
                self.assertEqual(out, fake_eszip)
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0][0]["registry_url"], "https://npm.corp.internal:8443/npm/")
                self.assertEqual(seen[0][0]["token"], "synthetic-npm-token")
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_bundler_fails_closed_without_shared_secret(self) -> None:
        import asyncio

        srv = ThreadingHTTPServer(("127.0.0.1", 0), bundler_server.BundlerHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, {"EDGE_BUNDLER_HMAC_SECRET": "", "EDGE_BUNDLER_URL": f"http://127.0.0.1:{srv.server_port}"}):
                self.assertFalse(bundler_server._verify_hmac(b"{}", str(int(time.time())), secrets.token_hex(32), "0" * 64, ""))
                with patch.object(bundler_server, "compile_function_eszip", side_effect=AssertionError("unauthenticated bundle")):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    conn.request("POST", "/bundle", body=b'{"files":[{"name":"index.ts","content":"x"}]}', headers={"Content-Type": "application/json"})
                    self.assertEqual(conn.getresponse().status, 503)
                    conn.close()
                files = [{"name": "index.ts", "content": 'import ms from "npm:ms@2.1.3"; Deno.serve(() => new Response(""));'}]
                with patch.object(edge_bundler.httpx, "AsyncClient", side_effect=AssertionError("network used without secret")):
                    with self.assertRaisesRegex(edge_bundler.BundleBuildError, "EDGE_BUNDLER_HMAC_SECRET"):
                        asyncio.run(edge_bundler.bundle_function_eszip(files))
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_sec06_bundler_import_bypasses_isolated_tempdirs_eszip_and_bridge_ssrf(self) -> None:
        self.assertEqual(bundler_server.MAX_FILES, 128)
        self.assertEqual(bundler_policy.MAX_FILES, 128)
        self.assertEqual(edge_bundler.MAX_FILES, 128)

        bypass_samples = [
            'import/*c*/"../home/.npmrc";',
            'import"../home/.npmrc";',
            'import{x}from"../home/.npmrc";',
            'import*as x from"../home/.npmrc";',
            'export{x}from"../home/.npmrc";',
            'export*from"../home/.npmrc";',
            'export*as ns from"../home/.npmrc";',
            'import("../home/.npmrc");',
            'import(`../home/.npmrc`);',
            'import(`npm:ms@${ver}`);',
            'import(targetVar);',
            'import "../\\u0068ome/.npmrc";',
            '// comment\rimport "../home/.npmrc";',
            '// comment\u2028import "../home/.npmrc";',
            'const s = `hi ${`quote "`}`; import "../home/.npmrc";',
        ]
        for mod in (edge_bundler, bundler_policy):
            for sample in bypass_samples:
                with self.subTest(module=mod.__name__, sample=sample):
                    with self.assertRaises(mod.DependencyPolicyError):
                        mod.inspect_dependencies([{"name": "index.ts", "content": sample}])

            legit = (
                'const r = /import("https:\\/\\/evil.example")/g;\n'
                'const obj = { import(x: string) { return x; } };\n'
                'obj.import("../not-a-module");\n'
                'import ms from "npm:ms@2.1.3";\n'
            )
            res = mod.inspect_dependencies([{"name": "index.ts", "content": legit}])
            self.assertEqual(res["npm"], ["npm:ms@2.1.3"])

        observed: dict[str, object] = {}

        def fake_run(cmd, cwd=None, env=None, **kwargs):
            cwd_path = pathlib.Path(cwd or "")
            observed["cwd"] = str(cwd_path)
            observed["home"] = (env or {}).get("HOME", "")
            observed["npmrc_path"] = str(pathlib.Path(observed["home"]) / ".npmrc")
            observed["npmrc_existed_during_run"] = pathlib.Path(observed["npmrc_path"]).is_file()
            observed["src_root_entries"] = sorted(p.name for p in cwd_path.resolve().parent.iterdir())
            out_file = pathlib.Path(cmd[cmd.index("--output") + 1])
            observed["out_path"] = str(out_file)
            out_file.write_bytes(b"ESZIP2.3\x00\x00\x00\x04valid")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        reg = [{
            "kind": "npm",
            "scope": "@corp",
            "registry_url": "https://npm.corp.internal:8443/npm",
            "auth_type": "bearer",
            "token": "top-secret-npm-tok-123",
            "allow_private_network": True,
            "ca_pem": "",
        }]
        with patch.object(bundler_server, "find_bundler_bin", return_value="/usr/local/bin/edge-runtime"), \
             patch.object(bundler_server.subprocess, "run", side_effect=fake_run):
            eszip = bundler_server.compile_function_eszip(
                [{"name": "index.ts", "content": 'import x from "npm:@corp/pkg@1.0.0";'}],
                registries=reg,
            )
            self.assertTrue(eszip.startswith(b"ESZIP"))
            src_root = pathlib.Path(str(observed["cwd"])).resolve().parent
            home_dir = pathlib.Path(str(observed["home"])).resolve()
            self.assertNotEqual(src_root, home_dir.parent)
            self.assertEqual(observed["src_root_entries"], ["src"])
            self.assertTrue(observed["npmrc_existed_during_run"])
            self.assertFalse(pathlib.Path(str(observed["npmrc_path"])).exists())
            self.assertFalse(pathlib.Path(str(observed["out_path"])).exists())

        def fake_run_creds_err(cmd, env=None, **kwargs):
            creds_parent = pathlib.Path((env or {})["HOME"]).parent
            return subprocess.CompletedProcess(cmd, 1, b"", f"cannot read {creds_parent}/home/.npmrc".encode())

        with patch.object(bundler_server, "find_bundler_bin", return_value="/usr/local/bin/edge-runtime"), \
             patch.object(bundler_server.subprocess, "run", side_effect=fake_run_creds_err):
            with self.assertRaises(bundler_policy.BundleBuildError) as ctx:
                bundler_server.compile_function_eszip(
                    [{"name": "index.ts", "content": 'import x from "npm:@corp/pkg@1.0.0";'}],
                    registries=reg,
                )
            self.assertIn("[creds]/home/.npmrc", str(ctx.exception))
            self.assertNotIn("edge-bundle-creds-", str(ctx.exception))

        def fake_run_file_escape(cmd, **kwargs):
            out_file = pathlib.Path(cmd[cmd.index("--output") + 1])
            out_file.write_bytes(b"ESZIP2.3\x00file:///etc/passwd\x00")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with patch.object(bundler_server, "find_bundler_bin", return_value="/usr/local/bin/edge-runtime"), \
             patch.object(bundler_server.subprocess, "run", side_effect=fake_run_file_escape):
            with self.assertRaises(bundler_policy.DependencyPolicyError):
                bundler_server.compile_function_eszip([{"name": "index.ts", "content": 'import ms from "npm:ms@2.1.3";'}])

        def fake_run_token_leak(cmd, **kwargs):
            out_file = pathlib.Path(cmd[cmd.index("--output") + 1])
            out_file.write_bytes(b"ESZIP2.3\x00top-secret-npm-tok-123\x00")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with patch.object(bundler_server, "find_bundler_bin", return_value="/usr/local/bin/edge-runtime"), \
             patch.object(bundler_server.subprocess, "run", side_effect=fake_run_token_leak):
            with self.assertRaises(bundler_policy.DependencyPolicyError):
                bundler_server.compile_function_eszip(
                    [{"name": "index.ts", "content": 'import x from "npm:@corp/pkg@1.0.0";'}],
                    registries=reg,
                )

        with patch.object(bundler_server, "_blocked_local_interface_networks", return_value=[ipaddress.ip_network("172.50.0.0/16")]):
            self.assertFalse(bundler_server._is_allowed_ip("172.50.0.1", allow_private=True))
            self.assertFalse(bundler_server._is_allowed_ip("172.50.0.22", allow_private=True))
            self.assertTrue(bundler_server._is_allowed_ip("10.0.0.1", allow_private=True))
        with patch.dict(os.environ, {"EDGE_BUNDLER_BLOCKED_CIDRS": "10.200.0.0/16"}):
            self.assertFalse(bundler_server._is_allowed_ip("10.200.1.5", allow_private=True))

    def test_policy_and_client_module_parity(self) -> None:
        policy_path = ROOT / "servidor/edge-bundler/policy.py"
        client_path = ROOT / "servidor/api-internal/app/edge_bundler.py"
        server_path = ROOT / "servidor/edge-bundler/server.py"

        policy_tree = ast.parse(policy_path.read_text(encoding="utf-8"))
        client_tree = ast.parse(client_path.read_text(encoding="utf-8"))

        for dead_name in ("STATIC_IMPORT_RE", "DYNAMIC_IMPORT_RE", "_strip_js_comments"):
            self.assertFalse(hasattr(bundler_policy, dead_name), dead_name)
            self.assertFalse(hasattr(edge_bundler, dead_name), dead_name)

        def collect_defs(tree: ast.Module) -> dict[str, str]:
            defs: dict[str, str] = {}
            for node in tree.body:
                if isinstance(node, (ast.Import, ast.ImportFrom, ast.Expr)):
                    continue
                if isinstance(node, ast.Assign):
                    names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                    if len(names) == 1:
                        defs[names[0]] = ast.dump(node)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defs[node.name] = ast.dump(node)
            return defs

        policy_defs = collect_defs(policy_tree)
        client_defs = collect_defs(client_tree)
        self.assertIn("validate_registry_name", policy_defs)
        for name, dumped in policy_defs.items():
            with self.subTest(symbol=name):
                self.assertIn(name, client_defs)
                self.assertEqual(dumped, client_defs[name])

        server_src = server_path.read_text(encoding="utf-8")
        self.assertNotIn("REGISTRY_HOST_RE", server_src)
        self.assertNotIn("PRIVATE_REGISTRY_HOST_RE", server_src)
        self.assertIs(bundler_server.PUBLIC_HOSTNAME_RE, bundler_policy.PUBLIC_HOSTNAME_RE)
        self.assertIs(bundler_server.PRIVATE_HOSTNAME_RE, bundler_policy.PRIVATE_HOSTNAME_RE)

    def test_hmac_anti_replay_nonce_skew_headers_before_body_and_weak_secrets(self) -> None:
        server_script = ROOT / "servidor/edge-bundler/server.py"
        for bad_secret in ("", "test-secret", "A" * 64, "a" * 63, "a" * 64 + "\n"):
            with self.subTest(startup_secret=repr(bad_secret)):
                env = {**os.environ, "EDGE_BUNDLER_HMAC_SECRET": bad_secret}
                if not bad_secret:
                    env.pop("EDGE_BUNDLER_HMAC_SECRET", None)
                proc = subprocess.run(
                    [sys.executable, str(server_script)],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("EDGE_BUNDLER_HMAC_SECRET", proc.stderr)

            with self.subTest(client_secret=repr(bad_secret)):
                with patch.dict(os.environ, {"EDGE_BUNDLER_HMAC_SECRET": bad_secret}):
                    with self.assertRaisesRegex(edge_bundler.BundleBuildError, "EDGE_BUNDLER_HMAC_SECRET"):
                        edge_bundler._sign_bundler_request(b"{}")

        # Direct _verify_hmac checks: nonce required unconditionally, replay rejected, skew rejected.
        store = bundler_server._NonceStore()
        now = 1_700_000_000.0
        nonce = secrets.token_hex(32)
        body = b'{"files":[]}'
        sig = hmac.new(
            self.TEST_HMAC_SECRET.encode("utf-8"),
            f"{int(now)}.{nonce}.".encode("ascii") + body,
            hashlib.sha256,
        ).hexdigest()
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now)), "", sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now)), nonce.upper(), sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now)), "ab" * 10, sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now - 61)), nonce, sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now + 61)), nonce, sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        # Forged signature must not poison an unused nonce.
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now)), nonce, "0" * 64, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertTrue(bundler_server._verify_hmac(body, str(int(now)), nonce, sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))
        self.assertFalse(bundler_server._verify_hmac(body, str(int(now)), nonce, sig, self.TEST_HMAC_SECRET, now=now, nonce_store=store))

        # TTL pruning releases expired entries with zero arbitrary max-entry cap.
        for idx in range(5000):
            n = f"{idx:064x}"
            self.assertTrue(store.claim(n, now + 61.0, now))
        self.assertEqual(len(store._seen), 5001)
        self.assertFalse(store.contains(f"{4999:064x}", now + 61.0))
        self.assertEqual(len(store._seen), 0)
        self.assertEqual(len(store._expiry_heap), 0)

        # Handler checks auth headers BEFORE reading request body and streams HMAC across >64 KiB chunks.
        srv = ThreadingHTTPServer(("127.0.0.1", 0), bundler_server.BundlerHandler)
        port = srv.server_port
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        fake_eszip = b"ESZIP2.3\x00\x00\x00\x04big!"
        try:
            with patch.dict(os.environ, {"EDGE_BUNDLER_HMAC_SECRET": self.TEST_HMAC_SECRET}):
                # Send invalid headers while claiming a huge Content-Length and zero body bytes: must return 401 without waiting/reading body.
                with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                    sock.sendall(
                        b"POST /bundle HTTP/1.1\r\n"
                        b"Host: 127.0.0.1\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Content-Length: 9999999\r\n"
                        b"\r\n"
                    )
                    resp = sock.recv(4096).decode("ascii", errors="replace")
                    self.assertTrue(resp.startswith("HTTP/1.1 401"), resp)

                # Reject duplicate X-Edge-Bundler-Nonce header before reading body.
                sample_body = b'{"files":[{"name":"index.ts","content":"Deno.serve(() => new Response())"}]}'
                hdrs = self._signed_headers(sample_body)
                with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                    sock.sendall(
                        (
                            "POST /bundle HTTP/1.1\r\n"
                            "Host: 127.0.0.1\r\n"
                            "Content-Type: application/json\r\n"
                            f"X-Edge-Bundler-Timestamp: {hdrs['X-Edge-Bundler-Timestamp']}\r\n"
                            f"X-Edge-Bundler-Nonce: {hdrs['X-Edge-Bundler-Nonce']}\r\n"
                            f"X-Edge-Bundler-Nonce: {secrets.token_hex(32)}\r\n"
                            f"X-Edge-Bundler-Signature: {hdrs['X-Edge-Bundler-Signature']}\r\n"
                            "Content-Length: 9999999\r\n"
                            "\r\n"
                        ).encode("ascii")
                    )
                    resp = sock.recv(4096).decode("ascii", errors="replace")
                    self.assertTrue(resp.startswith("HTTP/1.1 401"), resp)

                # Reject Transfer-Encoding: chunked.
                with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                    sock.sendall(
                        b"POST /bundle HTTP/1.1\r\n"
                        b"Host: 127.0.0.1\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Transfer-Encoding: chunked\r\n"
                        b"\r\n"
                    )
                    resp = sock.recv(4096).decode("ascii", errors="replace")
                    self.assertTrue(resp.startswith("HTTP/1.1 400"), resp)

                # Large (>200 KiB) multi-chunk request succeeds once and replay returns 401.
                large_content = "export const pad = '" + ("x" * 210_000) + "';\n"
                large_body = json.dumps(
                    {"files": [{"name": "index.ts", "content": large_content}]},
                    separators=(",", ":"),
                ).encode("utf-8")
                large_hdrs = self._signed_headers(large_body)
                with patch.object(bundler_server, "compile_function_eszip", return_value=fake_eszip):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("POST", "/bundle", body=large_body, headers=large_hdrs)
                    self.assertEqual(conn.getresponse().status, 200)
                    conn.close()

                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("POST", "/bundle", body=large_body, headers=large_hdrs)
                    self.assertEqual(conn.getresponse().status, 401)
                    conn.close()

                # Missing nonce header fails closed with 401 (no legacy fallback).
                legacy_ts = str(int(time.time()))
                legacy_sig = hmac.new(
                    self.TEST_HMAC_SECRET.encode("utf-8"),
                    f"{legacy_ts}.".encode("ascii") + sample_body,
                    hashlib.sha256,
                ).hexdigest()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/bundle",
                    body=sample_body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Edge-Bundler-Timestamp": legacy_ts,
                        "X-Edge-Bundler-Signature": legacy_sig,
                    },
                )
                self.assertEqual(conn.getresponse().status, 401)
                conn.close()

                # Per-connection read timeout closes idle client sockets before headers arrive.
                with patch.object(bundler_server.BundlerHandler, "timeout", 0.25):
                    start_t = time.monotonic()
                    with socket.create_connection(("127.0.0.1", port), timeout=3) as idle_sock:
                        data = idle_sock.recv(1024)
                        elapsed = time.monotonic() - start_t
                        self.assertEqual(data, b"")
                        self.assertLess(elapsed, 2.0)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_connect_proxy_tcp_backpressure_and_no_502_injection(self) -> None:
        down_payload = bytes((i * 37 + 13) & 0xFF for i in range(1_500_000))
        up_payload = bytes((i * 53 + 7) & 0xFF for i in range(400_000))
        down_hash = hashlib.sha256(down_payload).hexdigest()
        up_hash = hashlib.sha256(up_payload).hexdigest()

        upstream_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        upstream_srv.bind(("127.0.0.1", 0))
        upstream_srv.listen(4)
        upstream_port = int(upstream_srv.getsockname()[1])
        upstream_result: dict[str, str] = {}
        upstream_errors: list[BaseException] = []

        def serve_echo_stream() -> None:
            try:
                conn, _ = upstream_srv.accept()
                with conn:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
                    conn.settimeout(15.0)
                    writer = threading.Thread(target=lambda: (conn.sendall(down_payload), conn.shutdown(socket.SHUT_WR)), daemon=True)
                    writer.start()
                    h = hashlib.sha256()
                    total = 0
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        h.update(chunk)
                        total += len(chunk)
                        if total % 32768 == 0:
                            time.sleep(0.005)
                    writer.join(timeout=15.0)
                    upstream_result["up_hash"] = h.hexdigest()
                    upstream_result["up_len"] = str(total)
            except BaseException as exc:
                upstream_errors.append(exc)

        upstream_thread = threading.Thread(target=serve_echo_stream, daemon=True)
        upstream_thread.start()

        orig_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "loopback.registry.internal":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
            return orig_getaddrinfo(host, port, *args, **kwargs)

        try:
            with patch.dict(os.environ, {"EDGE_BUNDLER_ALLOW_LOOPBACK_FOR_TESTS": "1"}), \
                 patch.object(bundler_server.socket, "getaddrinfo", side_effect=fake_getaddrinfo), \
                 bundler_server._RegistryConnectProxy(
                     {("loopback.registry.internal", upstream_port): True},
                     idle_timeout=5.0,
                 ) as proxy_url:
                proxy_port = int(proxy_url.rsplit(":", 1)[1])
                with socket.create_connection(("127.0.0.1", proxy_port), timeout=15.0) as client:
                    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                    client.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
                    client.sendall(
                        f"CONNECT loopback.registry.internal:{upstream_port} HTTP/1.1\r\n"
                        f"Host: loopback.registry.internal:{upstream_port}\r\n\r\n".encode("ascii")
                    )
                    header_buf = b""
                    while b"\r\n\r\n" not in header_buf:
                        header_buf += client.recv(1024)
                    head, remainder = header_buf.split(b"\r\n\r\n", 1)
                    self.assertTrue(head.startswith(b"HTTP/1.1 200 Connection Established"), head)

                    client_writer = threading.Thread(
                        target=lambda: (client.sendall(up_payload), client.shutdown(socket.SHUT_WR)),
                        daemon=True,
                    )
                    client_writer.start()

                    received = bytearray(remainder)
                    while True:
                        chunk = client.recv(4096)
                        if not chunk:
                            break
                        received.extend(chunk)
                        if len(received) % 65536 < 4096:
                            time.sleep(0.004)
                    client_writer.join(timeout=15.0)

                upstream_thread.join(timeout=15.0)
                self.assertEqual(upstream_errors, [])
                self.assertNotIn(b"HTTP/1.1 502 Bad Gateway", received)
                self.assertEqual(len(received), len(down_payload))
                self.assertEqual(hashlib.sha256(received).hexdigest(), down_hash)
                self.assertEqual(upstream_result.get("up_len"), str(len(up_payload)))
                self.assertEqual(upstream_result.get("up_hash"), up_hash)

            # Abrupt upstream reset right after tunnel establishment must never inject 502 bytes.
            def serve_immediate_close() -> None:
                conn, _ = upstream_srv.accept()
                conn.close()

            rst_thread = threading.Thread(target=serve_immediate_close, daemon=True)
            rst_thread.start()
            with patch.dict(os.environ, {"EDGE_BUNDLER_ALLOW_LOOPBACK_FOR_TESTS": "1"}), \
                 patch.object(bundler_server.socket, "getaddrinfo", side_effect=fake_getaddrinfo), \
                 bundler_server._RegistryConnectProxy(
                     {("loopback.registry.internal", upstream_port): True},
                     idle_timeout=5.0,
                 ) as proxy_url:
                proxy_port = int(proxy_url.rsplit(":", 1)[1])
                with socket.create_connection(("127.0.0.1", proxy_port), timeout=5.0) as client:
                    client.sendall(
                        f"CONNECT loopback.registry.internal:{upstream_port} HTTP/1.1\r\n"
                        f"Host: loopback.registry.internal:{upstream_port}\r\n\r\n".encode("ascii")
                    )
                    header_buf = b""
                    while b"\r\n\r\n" not in header_buf:
                        header_buf += client.recv(1024)
                    head, remainder = header_buf.split(b"\r\n\r\n", 1)
                    self.assertTrue(head.startswith(b"HTTP/1.1 200 Connection Established"), head)
                    tail = bytearray(remainder)
                    while True:
                        chunk = client.recv(1024)
                        if not chunk:
                            break
                        tail.extend(chunk)
                    self.assertNotIn(b"502", bytes(tail))
                    self.assertEqual(bytes(tail), b"")
            rst_thread.join(timeout=5.0)

            # Idle tunnel closes cleanly after idle_timeout without sending 502.
            idle_done = threading.Event()

            def serve_idle() -> None:
                conn, _ = upstream_srv.accept()
                with conn:
                    idle_done.wait(timeout=3.0)

            idle_thread = threading.Thread(target=serve_idle, daemon=True)
            idle_thread.start()
            try:
                with patch.dict(os.environ, {"EDGE_BUNDLER_ALLOW_LOOPBACK_FOR_TESTS": "1"}), \
                     patch.object(bundler_server.socket, "getaddrinfo", side_effect=fake_getaddrinfo), \
                     bundler_server._RegistryConnectProxy(
                         {("loopback.registry.internal", upstream_port): True},
                         idle_timeout=0.3,
                     ) as proxy_url:
                    proxy_port = int(proxy_url.rsplit(":", 1)[1])
                    with socket.create_connection(("127.0.0.1", proxy_port), timeout=3.0) as client:
                        client.sendall(
                            f"CONNECT loopback.registry.internal:{upstream_port} HTTP/1.1\r\n"
                            f"Host: loopback.registry.internal:{upstream_port}\r\n\r\n".encode("ascii")
                        )
                        header_buf = b""
                        while b"\r\n\r\n" not in header_buf:
                            header_buf += client.recv(1024)
                        head, remainder = header_buf.split(b"\r\n\r\n", 1)
                        self.assertTrue(head.startswith(b"HTTP/1.1 200 Connection Established"), head)
                        t0 = time.monotonic()
                        extra = client.recv(1024)
                        self.assertEqual(remainder + extra, b"")
                        self.assertLess(time.monotonic() - t0, 2.0)
            finally:
                idle_done.set()
                idle_thread.join(timeout=3.0)
        finally:
            upstream_srv.close()


if __name__ == "__main__":
    unittest.main()
