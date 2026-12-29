from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

ROOT = Path(__file__).resolve().parents[2]
API_INTERNAL_ROOT = ROOT / "servidor" / "api-internal"
TOOLS_ROOT = ROOT / "tools"
LUA_ROOT = ROOT / "studio" / "nginx" / "lua"

for entry in (str(API_INTERNAL_ROOT), str(TOOLS_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_user_token(secret: str, sub: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    signature = hmac.new(
        secret.encode("utf-8"),
        payload.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"v1.{payload}.{signature}"


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


async def _invoke_asgi(app, *, method: str, path: str, headers=(), query_string=b"", state=None):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query_string,
        "headers": list(headers),
        "client": ("192.0.2.42", 54321),
        "server": ("projects-api", 18000),
        "state": dict(state or {}),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b'{"password":"body-secret-value"}', "more_body": False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    return sent


class AuditLogMiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = _load_module(
            "audit_log_middleware_test_mod",
            API_INTERNAL_ROOT / "app" / "audit_log_middleware.py",
        )
        self.handler = _CaptureHandler()
        self.logger = logging.getLogger(f"test.audit.{uuid.uuid4().hex}")
        self.logger.handlers.clear()
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        self.secret = "a" * 64

    def test_emits_structured_json_for_success_denied_error_without_secret_leakage(self) -> None:
        actor_uuid = str(uuid.uuid4())
        token = _make_user_token(self.secret, actor_uuid)
        ref = "abcdefghijklmnopqrst"

        async def downstream(scope, receive, send):
            await receive()
            code = int(scope["headers"][0][1].decode("ascii")) if scope["headers"][0][0] == b"x-test-status" else 200
            scope["state"]["internal_service"] = "studio-nginx"
            if code == 500:
                await send({"type": "http.response.start", "status": 500, "headers": []})
                await send({"type": "http.response.body", "body": b'{"error":"boom"}'})
                return
            await send({"type": "http.response.start", "status": code, "headers": []})
            await send({"type": "http.response.body", "body": b'{"ok":true}'})

        wrapped = self.module.AuditLogMiddleware(
            downstream,
            logger=self.logger,
            user_token_secret=self.secret,
        )

        sensitive_headers = [
            (b"authorization", b"Bearer super-secret-bearer"),
            (b"apikey", b"super-secret-apikey"),
            (b"cookie", b"session=super-secret-cookie"),
            (b"x-api-key", b"super-secret-x-api-key"),
            (b"x-user-token", token.encode("ascii")),
            (b"x-internal-signature", b"super-secret-hmac-sig"),
            (b"x-request-id", b"req-trace-123"),
        ]

        for status, expected_outcome in ((200, "success"), (403, "denied"), (500, "error")):
            self.handler.lines.clear()
            asyncio.run(
                _invoke_asgi(
                    wrapped,
                    method="POST",
                    path=f"/api/projects/{ref}/keys",
                    query_string=b"token=query-secret-value&apikey=query-apikey-value",
                    headers=[(b"x-test-status", str(status).encode("ascii")), *sensitive_headers],
                )
            )
            self.assertEqual(len(self.handler.lines), 1)
            raw_line = self.handler.lines[0]
            payload = json.loads(raw_line)
            self.assertEqual(payload["event"], "control_plane_access")
            self.assertEqual(payload["request_id"], "req-trace-123")
            self.assertEqual(payload["method"], "POST")
            self.assertEqual(payload["path"], f"/api/projects/{ref}/keys")
            self.assertEqual(payload["status"], status)
            self.assertEqual(payload["outcome"], expected_outcome)
            self.assertEqual(payload["internal_service"], "studio-nginx")
            self.assertEqual(payload["actor_id"], actor_uuid)
            self.assertEqual(payload["project_ref"], ref)
            self.assertEqual(payload["client_ip"], "192.0.2.42")
            self.assertIsInstance(payload["duration_ms"], (int, float))
            self.assertGreaterEqual(payload["duration_ms"], 0.0)
            for forbidden in (
                "super-secret-bearer",
                "super-secret-apikey",
                "super-secret-cookie",
                "super-secret-x-api-key",
                "super-secret-hmac-sig",
                "query-secret-value",
                "query-apikey-value",
                "body-secret-value",
                token,
            ):
                self.assertNotIn(forbidden, raw_line)

    def test_skips_healthy_healthz_but_logs_unhealthy_healthz_and_unauthenticated_actor(self) -> None:
        spoofed_actor = str(uuid.uuid4())
        spoofed_token = _make_user_token("b" * 64, spoofed_actor)

        async def healthy(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def unhealthy(scope, receive, send):
            await send({"type": "http.response.start", "status": 503, "headers": []})
            await send({"type": "http.response.body", "body": b"down"})

        asyncio.run(
            _invoke_asgi(
                self.module.AuditLogMiddleware(healthy, logger=self.logger),
                method="GET",
                path="/healthz",
            )
        )
        self.assertEqual(self.handler.lines, [])

        asyncio.run(
            _invoke_asgi(
                self.module.AuditLogMiddleware(unhealthy, logger=self.logger),
                method="GET",
                path="/healthz",
                headers=[(b"x-user-token", spoofed_token.encode("ascii"))],
            )
        )
        self.assertEqual(len(self.handler.lines), 1)
        payload = json.loads(self.handler.lines[0])
        self.assertEqual(payload["status"], 503)
        self.assertEqual(payload["outcome"], "error")
        self.assertIsNone(payload["actor_id"])

    def test_logs_unhandled_exception_as_500_error_and_reraises(self) -> None:
        async def exploding(scope, receive, send):
            raise RuntimeError("unhandled boom")

        with self.assertRaises(RuntimeError):
            asyncio.run(
                _invoke_asgi(
                    self.module.AuditLogMiddleware(exploding, logger=self.logger),
                    method="GET",
                    path="/api/projects/abcdefghijklmnopqrst/status",
                )
            )
        self.assertEqual(len(self.handler.lines), 1)
        payload = json.loads(self.handler.lines[0])
        self.assertEqual(payload["status"], 500)
        self.assertEqual(payload["outcome"], "error")
        self.assertEqual(payload["project_ref"], "abcdefghijklmnopqrst")

    def test_non_ascii_user_token_and_failing_logger_never_clobber_response(self) -> None:
        async def ok_app(scope, receive, send):
            scope["state"]["internal_service"] = "studio-nginx"
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        sent = asyncio.run(
            _invoke_asgi(
                self.module.AuditLogMiddleware(
                    ok_app,
                    logger=self.logger,
                    user_token_secret=self.secret,
                ),
                method="GET",
                path="/api/projects/abcdefghijklmnopqrst/keys",
                headers=[(b"x-user-token", b"v1.e30.\xe9")],
            )
        )
        self.assertEqual(sent[0]["status"], 200)
        self.assertEqual(len(self.handler.lines), 1)
        payload = json.loads(self.handler.lines[0])
        self.assertEqual(payload["status"], 200)
        self.assertEqual(payload["outcome"], "success")
        self.assertIsNone(payload["actor_id"])

        class _ExplodingHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                raise RuntimeError("logger sink down")

        bad_logger = logging.getLogger(f"test.audit.bad.{uuid.uuid4().hex}")
        bad_logger.handlers.clear()
        bad_logger.addHandler(_ExplodingHandler())
        bad_logger.setLevel(logging.INFO)
        bad_logger.propagate = False

        sent_with_bad_logger = asyncio.run(
            _invoke_asgi(
                self.module.AuditLogMiddleware(ok_app, logger=bad_logger),
                method="GET",
                path="/api/projects/abcdefghijklmnopqrst/status",
            )
        )
        self.assertEqual(sent_with_bad_logger[0]["status"], 200)

        async def exploding_app(scope, receive, send):
            raise ValueError("original app error")

        with self.assertRaisesRegex(ValueError, "original app error"):
            asyncio.run(
                _invoke_asgi(
                    self.module.AuditLogMiddleware(exploding_app, logger=bad_logger),
                    method="GET",
                    path="/api/projects/abcdefghijklmnopqrst/status",
                )
            )


class StudioNginxAuditLuaTests(unittest.TestCase):
    def test_audit_lua_bytecode_and_runtime_behavior_in_studio_nginx(self) -> None:
        docker_bin = shutil.which("docker")
        self.assertIsNotNone(docker_bin, "docker is required for live studio-nginx Lua verification")

        lua_dir = str(ROOT / "studio" / "nginx" / "lua")
        nginx_conf = str(ROOT / "studio" / "nginx" / "nginx.conf")
        script = r"""
local json = require("utils.json")
local chunk = assert(loadfile("/usr/local/openresty/lualib/security/audit_log.lua"))

local function run_case(vars, ctx, method)
    vars.studio_audit_json = ""
    vars.studio_audit_enabled = ""
    ngx.var = vars
    ngx.ctx = ctx or {}
    ngx.req = {
        get_method = function() return method end
    }
    chunk()
    return vars.studio_audit_enabled, vars.studio_audit_json
end

local ref = "abcdefghijklmnopqrst"
local actor = "11111111-2222-3333-4444-555555555555"

local ok_enabled, ok_raw = run_case({
    uri = "/api/projects/" .. ref .. "/keys",
    request_uri = "/api/projects/" .. ref .. "/keys?token=secret-query-token",
    status = "200",
    request_time = "0.012",
    http_x_request_id = "req-lua-200",
    auth_user_id = actor,
    remote_addr = "192.0.2.10",
    http_authorization = "Bearer secret-auth-token",
    http_cookie = "session=secret-cookie",
    http_apikey = "secret-apikey",
    http_x_user_token = "secret-user-token",
    http_x_internal_signature = "secret-internal-sig",
}, {
    canonical_groups = "admin",
    studio_request_project_ref = ref,
}, "GET")

assert(ok_enabled == "1", "expected studio_audit_enabled=1 for 200")
local ok_entry = assert(json.decode(ok_raw))
assert(ok_entry.event == "studio_access")
assert(ok_entry.status == 200)
assert(ok_entry.outcome == "success")
assert(ok_entry.actor_id == actor)
assert(ok_entry.role == "admin")
assert(ok_entry.project_ref == ref)
assert(ok_entry.request_id == "req-lua-200")
assert(ok_entry.uri == "/api/projects/" .. ref .. "/keys")
assert(ok_entry.client_ip == "192.0.2.10")
assert(ok_entry.request_time_ms == 12)
for _, secret in ipairs({
    "secret-query-token",
    "secret-auth-token",
    "secret-cookie",
    "secret-apikey",
    "secret-user-token",
    "secret-internal-sig",
}) do
    assert(not ok_raw:find(secret, 1, true), "secret leaked: " .. secret)
end

local denied_enabled, denied_raw = run_case({
    uri = "/api/admin/users",
    status = "403",
    request_time = "0.004",
    request_id = "builtin-req-id-403",
    auth_user_id = actor,
    remote_addr = "192.0.2.11",
    authelia_groups = "spoofed-admin",
}, {}, "POST")

assert(denied_enabled == "1", "expected studio_audit_enabled=1 for 403")
local denied_entry = assert(json.decode(denied_raw))
assert(denied_entry.event == "studio_access")
assert(denied_entry.status == 403)
assert(denied_entry.outcome == "denied")
assert(denied_entry.actor_id == actor)
assert(denied_entry.role == ngx.null or denied_entry.role == nil)
assert(denied_entry.project_ref == ngx.null or denied_entry.project_ref == nil)
assert(denied_entry.request_id == "builtin-req-id-403")
assert(not denied_raw:find("spoofed-admin", 1, true))

local auth_enabled = run_case({
    uri = "/auth/api/change-password",
    status = "200",
    request_time = "0.025",
    request_id = "auth-req-1",
    remote_addr = "192.0.2.12",
}, {}, "POST")
assert(auth_enabled == "1", "expected audit enabled for /auth/api/")

local storage_enabled, storage_raw = run_case({
    uri = "/storage/v1/" .. ref .. "/object/public/bucket/file.txt",
    status = "403",
    request_time = "0.003",
    request_id = "storage-req-1",
    remote_addr = "192.0.2.13",
}, {}, "GET")
assert(storage_enabled == "1", "expected audit enabled for /storage/v1/")
local storage_entry = assert(json.decode(storage_raw))
assert(storage_entry.project_ref == ref)
assert(storage_entry.outcome == "denied")

local static_enabled, static_raw = run_case({
    uri = "/_next/static/app.js",
    status = "200",
    request_time = "0.001",
}, {}, "GET")
assert(static_enabled == "" and static_raw == "", "expected static route to be skipped")

print("LUA_AUDIT_OK")
"""
        with tempfile.TemporaryDirectory() as tmp:
            test_lua = Path(tmp) / "verify_audit_log.lua"
            test_lua.write_text(script, encoding="utf-8", newline="\n")
            res = subprocess.run(
                [
                    docker_bin,
                    "run",
                    "--rm",
                    "--add-host",
                    "studio:127.0.0.1",
                    "--add-host",
                    "authelia:127.0.0.1",
                    "--add-host",
                    "studio-assistant:127.0.0.1",
                    "--entrypoint",
                    "/bin/sh",
                    "-v",
                    f"{lua_dir}:/tmp/repo-lua:ro",
                    "-v",
                    f"{nginx_conf}:/usr/local/openresty/nginx/conf/nginx.conf:ro",
                    "-v",
                    f"{test_lua}:/tmp/verify_audit_log.lua:ro",
                    "-e",
                    "STUDIO_SERVICE_KEY_ENCRYPTION_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                    "-e",
                    "NGINX_HMAC_SECRET=" + "a" * 64,
                    "-e",
                    "INTERNAL_HMAC_SECRET=" + "b" * 64,
                    "-e",
                    "STUDIO_GATEWAY_HMAC_SECRET=" + "c" * 64,
                    "-e",
                    "PROJECTS_API_HMAC_SECRET=" + "d" * 64,
                    "-e",
                    "STUDIO_ANALYTICS_HMAC_SECRET=" + "e" * 64,
                    "-e",
                    "SERVER_DOMAIN=https://example.test",
                    "studio-nginx:latest",
                    "-c",
                    "set -e; "
                    "cp -r /tmp/repo-lua/. /usr/local/openresty/lualib/; "
                    "luajit -b /usr/local/openresty/lualib/security/audit_log.lua /tmp/audit_log.luac; "
                    "rm -f /tmp/audit_log.luac; "
                    "mkdir -p /config/ssl /run/secrets /var/run; "
                    "touch /var/log/studio_access.log /var/log/studio_error.log; "
                    "openssl req -x509 -newkey rsa:2048 -nodes -keyout /config/ssl/server.key "
                    "-out /config/ssl/server.pem -days 1 -subj /CN=nginx >/dev/null 2>&1; "
                    "cp /config/ssl/server.pem /config/ssl/ca.pem; "
                    "cp /config/ssl/ca.pem /var/run/studio-ca-bundle.pem; "
                    "openresty -t; "
                    "/usr/local/openresty/bin/resty -I /usr/local/openresty/lualib /tmp/verify_audit_log.lua",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertIn("LUA_AUDIT_OK", res.stdout)

    def test_live_openresty_http_emits_pure_json_without_query_leak_and_vector_parses_it(self) -> None:
        docker_bin = shutil.which("docker")
        self.assertIsNotNone(docker_bin, "docker is required for live OpenResty HTTP verification")
        try:
            import yaml
        except ImportError as exc:
            self.fail(f"PyYAML is required to load vector.yml: {exc}")

        lua_dir = str(ROOT / "studio" / "nginx" / "lua")
        nginx_conf = str(ROOT / "studio" / "nginx" / "nginx.conf")
        container_script = (
            "set -e; "
            "cp -r /tmp/repo-lua/. /usr/local/openresty/lualib/; "
            "mkdir -p /config/ssl /run/secrets /var/run; "
            "printf 'https://127.0.0.1\\n' > /config/.studio-origin; "
            "touch /var/log/studio_access.log /var/log/studio_error.log; "
            "printf 'test-bootstrap-token' > /run/secrets/STUDIO_BOOTSTRAP_TOKEN; "
            "printf 'test-assistant-key' > /run/secrets/ASSISTANT_GATEWAY_KEY; "
            "printf 'test-jwt' > /run/secrets/JWT_SECRET; "
            "printf 'test-enc' > /run/secrets/STORAGE_ENCRYPTION_KEY; "
            "openssl req -x509 -newkey rsa:2048 -nodes -keyout /config/ssl/server.key "
            "-out /config/ssl/server.pem -days 1 -subj /CN=nginx >/dev/null 2>&1; "
            "cp /config/ssl/server.pem /config/ssl/ca.pem; "
            "cp /config/ssl/ca.pem /var/run/studio-ca-bundle.pem; "
            "openresty 2>/tmp/nginx_stderr.log; "
            "sleep 1; "
            "curl -sk --max-time 5 -H 'X-Request-Id: req-live-proj' "
            "'https://127.0.0.1/api/projects/abcdefghijklmnopqrst/keys?token=SUPER_SECRET_QUERY' -o /dev/null || true; "
            "curl -sk --max-time 5 -X POST -H 'X-Request-Id: req-live-push' "
            "'https://127.0.0.1/api/internal/push?secret=PUSH_SECRET_QUERY' -o /dev/null || true; "
            "curl -sk --max-time 5 -H 'X-Request-Id: req-live-static' "
            "'https://127.0.0.1/_next/static/app.js?token=STATIC_SECRET_QUERY' -o /dev/null || true; "
            "openresty -s quit; "
            "sleep 1; "
            "cat /tmp/nginx_stderr.log"
        )
        res = subprocess.run(
            [
                docker_bin,
                "run",
                "--rm",
                "--add-host",
                "studio:127.0.0.1",
                "--add-host",
                "authelia:127.0.0.1",
                "--add-host",
                "studio-assistant:127.0.0.1",
                "--entrypoint",
                "/bin/sh",
                "-v",
                f"{lua_dir}:/tmp/repo-lua:ro",
                "-v",
                f"{nginx_conf}:/usr/local/openresty/nginx/conf/nginx.conf:ro",
                "-e",
                "STUDIO_SERVICE_KEY_ENCRYPTION_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                "-e",
                "NGINX_HMAC_SECRET=" + "a" * 64,
                "-e",
                "INTERNAL_HMAC_SECRET=" + "b" * 64,
                "-e",
                "STUDIO_GATEWAY_HMAC_SECRET=" + "c" * 64,
                "-e",
                "PROJECTS_API_HMAC_SECRET=" + "d" * 64,
                "-e",
                "STUDIO_ANALYTICS_HMAC_SECRET=" + "e" * 64,
                "-e",
                "SERVER_DOMAIN=https://example.test",
                "-e",
                "STUDIO_BOOTSTRAP_TOKEN_FILE=/run/secrets/STUDIO_BOOTSTRAP_TOKEN",
                "-e",
                "ASSISTANT_GATEWAY_KEY_FILE=/run/secrets/ASSISTANT_GATEWAY_KEY",
                "-e",
                "AUTHELIA_IDENTITY_VALIDATION_RESET_PASSWORD_JWT_SECRET_FILE=/run/secrets/JWT_SECRET",
                "-e",
                "AUTHELIA_STORAGE_ENCRYPTION_KEY_FILE=/run/secrets/STORAGE_ENCRYPTION_KEY",
                "studio-nginx:latest",
                "-c",
                container_script,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        audit_lines = []
        for raw_line in res.stdout.splitlines():
            self.assertNotIn("SUPER_SECRET_QUERY", raw_line)
            self.assertNotIn("PUSH_SECRET_QUERY", raw_line)
            self.assertNotIn("STATIC_SECRET_QUERY", raw_line)
            if '"event":"studio_access"' in raw_line:
                self.assertNotIn("while logging request", raw_line)
                parsed = json.loads(raw_line)
                audit_lines.append((raw_line, parsed))

        by_req = {item["request_id"]: item for _, item in audit_lines}
        self.assertIn("req-live-proj", by_req, f"missing project audit line in stdout={res.stdout}")
        self.assertIn("req-live-push", by_req, f"missing push audit line in stdout={res.stdout}")
        self.assertNotIn("req-live-static", by_req)
        self.assertEqual(by_req["req-live-proj"]["project_ref"], "abcdefghijklmnopqrst")
        self.assertEqual(by_req["req-live-proj"]["uri"], "/api/projects/abcdefghijklmnopqrst/keys")
        self.assertEqual(by_req["req-live-push"]["uri"], "/api/internal/push")
        self.assertEqual(by_req["req-live-push"]["outcome"], "denied")

        cfg = yaml.safe_load((ROOT / "servidor" / "volumes" / "logs" / "vector.yml").read_text(encoding="utf-8"))
        harness = {
            "sources": {"in": {"type": "stdin", "decoding": {"codec": "json"}}},
            "transforms": {
                "proj": {**cfg["transforms"]["project_logs"], "inputs": ["in"]},
                "router": {**cfg["transforms"]["router"], "inputs": ["proj"]},
                "gw": {**cfg["transforms"]["gateway_logs"], "inputs": ["router.gateway"]},
            },
            "sinks": {"out": {"type": "console", "inputs": ["gw"], "encoding": {"codec": "json"}}},
        }
        vector_input = "\n".join(
            json.dumps({"container_name": "/nginx", "log": raw}) for raw, _ in audit_lines
        ) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            v_cfg = Path(tmp) / "v.yml"
            v_cfg.write_text(yaml.safe_dump(harness), encoding="utf-8")
            vec = subprocess.run(
                [
                    docker_bin,
                    "run",
                    "--rm",
                    "-i",
                    "-v",
                    f"{v_cfg}:/v.yml:ro",
                    "timberio/vector:0.53.0-alpine",
                    "--quiet",
                    "--config",
                    "/v.yml",
                ],
                input=vector_input,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(vec.returncode, 0, f"vector stderr={vec.stderr}")
        vec_events = [json.loads(line) for line in vec.stdout.splitlines() if line.strip()]
        vec_by_req = {ev["metadata"]["request_id"]: ev for ev in vec_events}
        self.assertEqual(vec_by_req["req-live-proj"]["metadata"]["event"], "studio_access")
        self.assertEqual(vec_by_req["req-live-proj"]["project"], "abcdefghijklmnopqrst")
        self.assertEqual(vec_by_req["req-live-push"]["metadata"]["event"], "studio_access")
        self.assertEqual(vec_by_req["req-live-push"]["metadata"]["outcome"], "denied")


class PlatformHealthCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.openssl = shutil.which("openssl")
        assert cls.openssl is not None, "openssl is required to generate test certificates"

    def _generate_cert(self, target_dir: Path, name: str, *, days: int, expired: bool = False) -> Path:
        key_path = target_dir / f"{name}.key"
        csr_path = target_dir / f"{name}.csr"
        crt_path = target_dir / f"{name}.pem"
        ca_key = target_dir / f"{name}-ca.key"
        ca_crt = target_dir / f"{name}-ca.pem"
        subprocess.run(
            [
                self.openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(ca_key),
                "-out",
                str(ca_crt),
                "-days",
                "365",
                "-subj",
                "/CN=test-ca",
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                self.openssl,
                "req",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key_path),
                "-out",
                str(csr_path),
                "-subj",
                f"/CN={name}",
            ],
            check=True,
            capture_output=True,
        )
        if expired:
            cmd = [
                self.openssl,
                "x509",
                "-req",
                "-in",
                str(csr_path),
                "-CA",
                str(ca_crt),
                "-CAkey",
                str(ca_key),
                "-CAcreateserial",
                "-out",
                str(crt_path),
                "-not_before",
                "20200101000000Z",
                "-not_after",
                "20200102000000Z",
            ]
        else:
            cmd = [
                self.openssl,
                "x509",
                "-req",
                "-in",
                str(csr_path),
                "-CA",
                str(ca_crt),
                "-CAkey",
                str(ca_key),
                "-CAcreateserial",
                "-out",
                str(crt_path),
                "-days",
                str(days),
            ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 and expired:
            # Older OpenSSL builds without -not_before/-not_after fall back to ca -startdate/-enddate.
            db = target_dir / "index.txt"
            serial = target_dir / "serial"
            db.write_text("", encoding="utf-8")
            serial.write_text("01\n", encoding="utf-8")
            cfg = target_dir / "ca.cnf"
            cfg.write_text(
                f"[ca]\ndefault_ca = test_ca\n[test_ca]\n"
                f"database = {db.as_posix()}\n"
                f"serial = {serial.as_posix()}\n"
                f"new_certs_dir = {target_dir.as_posix()}\n"
                f"default_md = sha256\n"
                f"policy = pol\n"
                f"[pol]\ncommonName = supplied\n",
                encoding="utf-8",
            )
            subprocess.run(
                [
                    self.openssl,
                    "ca",
                    "-batch",
                    "-config",
                    str(cfg),
                    "-cert",
                    str(ca_crt),
                    "-keyfile",
                    str(ca_key),
                    "-in",
                    str(csr_path),
                    "-out",
                    str(crt_path),
                    "-startdate",
                    "20200101000000Z",
                    "-enddate",
                    "20200102000000Z",
                ],
                check=True,
                capture_output=True,
            )
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return crt_path

    def _run_cli(self, *args: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(TOOLS_ROOT / "platform_health_check.py"), "--json", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_certificate_expiry_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            healthy = self._generate_cert(root, "healthy", days=90)
            warn_20 = self._generate_cert(root, "warn20", days=20)
            crit_5 = self._generate_cert(root, "crit5", days=5)
            expired = self._generate_cert(root, "expired", days=0, expired=True)

            code, report = self._run_cli("--root", str(root), "--cert", str(healthy), "--warn-disk-pct", "99", "--crit-disk-pct", "100")
            self.assertEqual(code, 0, report)
            self.assertEqual(report["status"], "ok")

            code, report = self._run_cli("--root", str(root), "--cert", str(warn_20), "--warn-disk-pct", "99", "--crit-disk-pct", "100")
            self.assertEqual(code, 1, report)
            self.assertEqual(report["status"], "warning")

            code, report = self._run_cli("--root", str(root), "--cert", str(crit_5), "--warn-disk-pct", "99", "--crit-disk-pct", "100")
            self.assertEqual(code, 2, report)
            self.assertEqual(report["status"], "critical")

            code, report = self._run_cli("--root", str(root), "--cert", str(expired), "--warn-disk-pct", "99", "--crit-disk-pct", "100")
            self.assertEqual(code, 2, report)
            self.assertEqual(report["status"], "critical")

    def test_disk_thresholds(self) -> None:
        health = _load_module("platform_health_check_test_mod", TOOLS_ROOT / "platform_health_check.py")
        fake_usage = shutil._ntuple_diskusage(1000, 850, 150)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(health.shutil, "disk_usage", return_value=fake_usage):
                warn_res = health.check_disks(root, [root], warn_pct=80.0, crit_pct=90.0)
                self.assertEqual(warn_res[0]["status"], "warning")
                crit_res = health.check_disks(root, [root], warn_pct=70.0, crit_pct=80.0)
                self.assertEqual(crit_res[0]["status"], "critical")
                ok_res = health.check_disks(root, [root], warn_pct=90.0, crit_pct=95.0)
                self.assertEqual(ok_res[0]["status"], "ok")

    def test_db_dsn_never_passes_password_in_psql_argv(self) -> None:
        health = _load_module("platform_health_check_dsn_mod", TOOLS_ROOT / "platform_health_check.py")
        captured: list[tuple[list[str], dict[str, str]]] = []

        def fake_run(cmd, env=None, capture_output=True, text=True, check=False):
            captured.append((list(cmd), dict(env or {})))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(health.shutil, "which", return_value="/usr/bin/psql"):
            with mock.patch.object(health.subprocess, "run", side_effect=fake_run):
                health.check_blocked_rotations(
                    "host=db.local port=5433 user=myuser password=PlainKeyValuePass dbname=mydb sslmode=require"
                )
                health.check_blocked_rotations(
                    "host=db.local user=myuser password='Quoted Pass\\'1' dbname=mydb"
                )
                health.check_blocked_rotations(
                    "postgresql://uriuser:UriSecretPass@db.local:5432/uridb?sslmode=verify-full"
                )
                bad = health.check_blocked_rotations(
                    "host=db.local password=SecretValue unsupported_param=oops"
                )

        self.assertEqual(len(captured), 3)
        kv_cmd, kv_env = captured[0]
        self.assertNotIn("PlainKeyValuePass", " ".join(kv_cmd))
        self.assertNotIn("--dbname", kv_cmd)
        self.assertEqual(kv_env["PGHOST"], "db.local")
        self.assertEqual(kv_env["PGPORT"], "5433")
        self.assertEqual(kv_env["PGUSER"], "myuser")
        self.assertEqual(kv_env["PGPASSWORD"], "PlainKeyValuePass")
        self.assertEqual(kv_env["PGDATABASE"], "mydb")
        self.assertEqual(kv_env["PGSSLMODE"], "require")

        q_cmd, q_env = captured[1]
        self.assertNotIn("Quoted", " ".join(q_cmd))
        self.assertEqual(q_env["PGPASSWORD"], "Quoted Pass'1")

        uri_cmd, uri_env = captured[2]
        self.assertNotIn("UriSecretPass", " ".join(uri_cmd))
        self.assertNotIn("--dbname", uri_cmd)
        self.assertEqual(uri_env["PGPASSWORD"], "UriSecretPass")
        self.assertEqual(uri_env["PGSSLMODE"], "verify-full")

        self.assertEqual(bad["status"], "critical")
        self.assertNotIn("SecretValue", json.dumps(bad))


class MigrateStudioContentTests(unittest.TestCase):
    def test_removesuffix_and_large_sql_accepted(self) -> None:
        migrator = _load_module("migrate_studio_content_test_mod", TOOLS_ROOT / "migrate_studio_content.py")
        owner = uuid.uuid4()
        project = uuid.uuid4()
        large_sql = "select 1;\n" * 600_000
        self.assertGreater(len(large_sql), 5_000_000)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ns = root / f"{owner}__{project}"
            ns.mkdir()
            (ns / "fix.sql.backup.sql").write_text(large_sql, encoding="utf-8")

            folders, snippets, _ = migrator.plan(root, users={owner}, projects={project})
            self.assertEqual(folders, [])
            self.assertEqual(len(snippets), 1)
            _, _, _, _, name, content_json, _ = snippets[0]
            self.assertEqual(name, "fix.sql.backup")
            self.assertEqual(json.loads(content_json)["sql"], large_sql)


class LogRotationAndVectorConfigTests(unittest.TestCase):
    def test_traefik_and_api_compose_bounded_logging_and_vector_config(self) -> None:
        traefik_yml = (ROOT / "servidor" / "traefik" / "traefik.yml").read_text(encoding="utf-8")
        self.assertNotIn("filePath:", traefik_yml)
        self.assertNotIn("statusCodes:", traefik_yml)
        self.assertNotIn("bufferingSize:", traefik_yml)
        for header in (
            "Authorization",
            "Apikey",
            "Cookie",
            "X-Api-Key",
            "X-User-Token",
            "X-Internal-Signature",
            "X-Project-Gateway-Token",
            "X-Edge-Gateway-Token",
        ):
            self.assertIn(f"{header}: drop", traefik_yml)

        traefik_compose = (ROOT / "servidor" / "traefik" / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("access.log:/var/log/traefik/access.log", traefik_compose)
        self.assertIn('max-size: "50m"', traefik_compose)
        self.assertIn('max-file: "5"', traefik_compose)

        api_compose = (ROOT / "servidor" / "docker-compose-api.yml").read_text(encoding="utf-8")
        template_block = api_compose.split("  template-service:", 1)[1].split("  edge-bundler:", 1)[0]
        self.assertIn("driver: json-file", template_block)
        self.assertIn('max-size: "50m"', template_block)
        self.assertIn('max-file: "5"', template_block)

        setup_sh = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.assertNotIn("touch servidor/traefik/access.log", setup_sh)

        vector_yml = (ROOT / "servidor" / "volumes" / "logs" / "vector.yml").read_text(encoding="utf-8")
        self.assertIn("type: internal_logs", vector_yml)
        self.assertIn("type: internal_metrics", vector_yml)
        self.assertIn("component_discarded_events_total", vector_yml)
        self.assertIn("control_plane_access", vector_yml)
        self.assertIn("studio_audit", vector_yml)
        self.assertIn("studio_access", vector_yml)


if __name__ == "__main__":
    unittest.main()
