from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = REPO_ROOT / "servidor" / "api-internal"
LUA_ROOT = REPO_ROOT / "studio" / "nginx" / "lua"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "x" * 32)
try:
    from cryptography.fernet import Fernet

    _keys = [Fernet.generate_key().decode() for _ in range(3)]
except Exception:
    _keys = ["x" * 44, "y" * 44, "z" * 44]
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", _keys[0])
os.environ.setdefault("PG_META_CRYPTO_KEY", _keys[1])
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", _keys[2])
os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
os.environ.setdefault("INTERNAL_HMAC_REDIS_PASSWORD", "4" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "s" * 16)

from fastapi import HTTPException  # noqa: E402
from starlette.requests import Request  # noqa: E402

from app import internal_service_auth, runtime_config  # noqa: E402
from app.routers import assistant  # noqa: E402

REF = "abcdefghijklmnopqrst"
EXEC_SECRET = "5" * 64
GATEWAY_SECRET = "1" * 64
USER_TOKEN = "v1.synthetic-user-token." + ("z" * 40)


def _make_request(
    *,
    action: str,
    body: bytes = b'{"sql":"SELECT 1"}',
    headers: list[tuple[str, str]] | None = None,
    internal_service: str | None = "studio-nginx",
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": f"/api/projects/{REF}/assistant/{action}",
        "raw_path": f"/api/projects/{REF}/assistant/{action}".encode(),
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or [])],
    }

    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    request = Request(scope, receive=receive)
    request.state.internal_service = internal_service
    return request


def _signed_headers(
    *,
    action: str,
    ref: str = REF,
    user_token: str = USER_TOKEN,
    body: bytes = b'{"sql":"SELECT 1"}',
    secret: str = EXEC_SECRET,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> list[tuple[str, str]]:
    ts = str(int(time.time()) if timestamp is None else timestamp)
    nonce_val = secrets.token_hex(16) if nonce is None else nonce
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = (
        f"assistant-{action}-execution-v1\n"
        f"{ref}\n"
        f"{user_token}\n"
        f"{ts}\n"
        f"{nonce_val}\n"
        f"{body_hash}"
    )
    proof = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return [
        ("X-User-Token", user_token),
        ("X-Assistant-Execution-Timestamp", ts),
        ("X-Assistant-Execution-Nonce", nonce_val),
        ("X-Assistant-Execution-Proof", proof),
    ]


class AssistantExecutionProofTests(unittest.TestCase):
    def _run_check(
        self,
        request: Request,
        action: str = "sql",
        ref: str = REF,
        *,
        exec_secret: str = EXEC_SECRET,
        gateway_secret: str = GATEWAY_SECRET,
        claim_side_effect=None,
    ):
        claim_mock = mock.AsyncMock(
            return_value=True if claim_side_effect is None else None,
            side_effect=claim_side_effect,
        )
        with (
            mock.patch.object(runtime_config, "ASSISTANT_EXECUTION_HMAC_SECRET", exec_secret),
            mock.patch.object(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET", gateway_secret),
            mock.patch.object(internal_service_auth, "_claim_nonce", claim_mock),
        ):
            asyncio.run(assistant._require_execution_proof(request, action, ref))
        return claim_mock

    def test_valid_proof_succeeds_and_claims_dedicated_nonce(self) -> None:
        for action in ("sql", "privileges"):
            with self.subTest(action=action):
                nonce = secrets.token_hex(16)
                headers = _signed_headers(action=action, nonce=nonce)
                claim_mock = self._run_check(_make_request(action=action, headers=headers), action=action)
                claim_mock.assert_awaited_once()
                self.assertEqual(claim_mock.call_args.args[0], "assistant-execution")
                self.assertEqual(claim_mock.call_args.args[1], nonce)

    def test_gateway_secret_forgery_and_reused_secret_are_rejected(self) -> None:
        headers = _signed_headers(action="sql", secret=GATEWAY_SECRET)
        with self.assertRaises(HTTPException) as ctx:
            self._run_check(_make_request(action="sql", headers=headers))
        self.assertEqual(ctx.exception.status_code, 403)

        valid_headers = _signed_headers(action="sql", secret=EXEC_SECRET)
        with self.assertRaises(HTTPException) as ctx:
            self._run_check(
                _make_request(action="sql", headers=valid_headers),
                exec_secret=GATEWAY_SECRET,
                gateway_secret=GATEWAY_SECRET,
            )
        self.assertEqual(ctx.exception.status_code, 503)

        with self.assertRaises(HTTPException) as ctx:
            self._run_check(
                _make_request(action="sql", headers=valid_headers),
                exec_secret="",
            )
        self.assertEqual(ctx.exception.status_code, 503)

    def test_bindings_duplicates_caller_and_missing_headers_fail_closed(self) -> None:
        body = b'{"sql":"DELETE FROM public.items"}'
        cases = (
            ("non_gateway_caller", _make_request(action="sql", body=body, headers=_signed_headers(action="sql", body=body), internal_service="other"), "sql", REF, 403),
            ("missing_proof_headers", _make_request(action="sql", body=body, headers=[("X-User-Token", USER_TOKEN)]), "sql", REF, 403),
            ("wrong_action", _make_request(action="sql", body=body, headers=_signed_headers(action="privileges", body=body)), "sql", REF, 403),
            ("wrong_ref", _make_request(action="sql", body=body, headers=_signed_headers(action="sql", ref="z" * 20, body=body)), "sql", REF, 403),
            ("wrong_user_token", _make_request(action="sql", body=body, headers=[("X-User-Token", USER_TOKEN) if k == "X-User-Token" else (k, v) for k, v in _signed_headers(action="sql", user_token="v1.other." + "y" * 40, body=body)]), "sql", REF, 403),
            ("tampered_body", _make_request(action="sql", body=body + b" ", headers=_signed_headers(action="sql", body=body)), "sql", REF, 403),
            ("duplicate_proof", _make_request(action="sql", body=body, headers=_signed_headers(action="sql", body=body) + [("X-Assistant-Execution-Proof", "0" * 64)]), "sql", REF, 403),
            ("leading_zero_timestamp", _make_request(action="sql", body=body, headers=[(k, f"0{v}" if k == "X-Assistant-Execution-Timestamp" else v) for k, v in _signed_headers(action="sql", body=body)]), "sql", REF, 403),
            ("unsupported_action", _make_request(action="schema", body=body, headers=_signed_headers(action="schema", body=body)), "schema", REF, 403),
        )
        for label, req, action, ref, expected in cases:
            with self.subTest(case=label):
                with self.assertRaises(HTTPException) as ctx:
                    self._run_check(req, action=action, ref=ref)
                self.assertEqual(ctx.exception.status_code, expected)

    def test_skew_replay_and_redis_outage(self) -> None:
        now = int(time.time())
        expired_ts = now - runtime_config.INTERNAL_HMAC_MAX_SKEW_SECONDS - 5
        future_ts = now + runtime_config.INTERNAL_HMAC_MAX_SKEW_SECONDS + 5
        for label, ts in (("expired", expired_ts), ("future", future_ts)):
            with self.subTest(case=label):
                headers = _signed_headers(action="sql", timestamp=ts)
                with self.assertRaises(HTTPException) as ctx:
                    self._run_check(_make_request(action="sql", headers=headers))
                self.assertEqual(ctx.exception.status_code, 401)

        headers = _signed_headers(action="sql")
        claim_mock = mock.AsyncMock(return_value=False)
        with (
            mock.patch.object(runtime_config, "ASSISTANT_EXECUTION_HMAC_SECRET", EXEC_SECRET),
            mock.patch.object(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET", GATEWAY_SECRET),
            mock.patch.object(internal_service_auth, "_claim_nonce", claim_mock),
        ):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(assistant._require_execution_proof(_make_request(action="sql", headers=headers), "sql", REF))
            self.assertEqual(ctx.exception.status_code, 401)

        with self.assertRaises(HTTPException) as ctx:
            self._run_check(
                _make_request(action="sql", headers=_signed_headers(action="sql")),
                claim_side_effect=RuntimeError("redis down"),
            )
        self.assertEqual(ctx.exception.status_code, 503)

    def test_gateway_lua_forwards_only_verified_assistant_proofs_and_never_uses_gateway_secret(self) -> None:
        lua_source = (LUA_ROOT / "assistant" / "gateway.lua").read_text(encoding="utf-8")
        self.assertNotIn("ASSISTANT_EXECUTION_HMAC_SECRET", lua_source)
        self.assertNotIn("hmac_sha256", lua_source)

        runtime = shutil.which("lua") or shutil.which("luajit")
        self.assertIsNotNone(runtime, "lua or luajit runtime required")
        assert runtime is not None

        script = r"""
local gateway_path = arg[1]
local valid_proof = string.rep("a", 64)
local valid_nonce = string.rep("b", 32)
local valid_ts = "1700000000"
local user_token = "v1." .. string.rep("z", 64)

local function run_case(opts)
    local headers = {}
    for k, v in pairs(opts.headers or {}) do headers[k] = v end
    local cleared = {}
    local exited_status = nil
    local env_map = {
        ASSISTANT_GATEWAY_KEY_FILE = "dummy-key-file",
        STUDIO_GATEWAY_HMAC_SECRET = string.rep("1", 64),
    }

    local real_io_open = io.open
    io.open = function(path, mode)
        if path == "dummy-key-file" then
            return {
                read = function() return string.rep("9", 64) end,
                close = function() end,
            }
        end
        return real_io_open(path, mode)
    end
    local real_getenv = os.getenv
    os.getenv = function(k) return env_map[k] end

    local real_ngx = _G.ngx
    _G.ngx = {
        status = 200,
        header = {},
        var = { uri = opts.uri, args = "", assistant_api_target = "" },
        say = function() end,
        exit = function(code)
            exited_status = code
            error({ __ngx_exit = code })
        end,
        req = {
            get_method = function() return opts.method end,
            get_headers = function(_, raw)
                if raw then
                    local copy = {}
                    for k, v in pairs(headers) do copy[k] = v end
                    return copy
                end
                local mt = {
                    __index = function(t, key)
                        local lower = key:lower()
                        for k, v in pairs(t) do
                            if k:lower() == lower then return v end
                        end
                    end
                }
                local copy = {}
                for k, v in pairs(headers) do copy[k] = v end
                return setmetatable(copy, mt)
            end,
            set_header = function(k, v)
                local lower = k:lower()
                for existing in pairs(headers) do
                    if existing:lower() == lower then headers[existing] = nil end
                end
                headers[k] = v
            end,
            clear_header = function(k)
                local lower = k:lower()
                cleared[lower] = true
                for existing in pairs(headers) do
                    if existing:lower() == lower then headers[existing] = nil end
                end
            end,
        },
    }

    package.loaded["cjson.safe"] = { encode = function() return "{}" end }
    package.loaded["security.internal_hmac"] = {
        verify_current_request = function()
            if opts.auth_ok == false then return false, 401 end
            return true, 200
        end,
        apply_current_request = function()
            return true
        end,
    }
    package.loaded["project_context.project_ref_resolver"] = {
        valid_ref = function(ref) return type(ref) == "string" and #ref == 20 end,
    }

    local chunk, err = loadfile(gateway_path)
    assert(chunk, err)
    local ok, run_err = pcall(chunk)
    io.open = real_io_open
    os.getenv = real_getenv
    local target = _G.ngx.var.assistant_api_target
    _G.ngx = real_ngx
    if not ok then
        assert(type(run_err) == "table" and run_err.__ngx_exit, tostring(run_err))
    end
    return { status = exited_status, headers = headers, cleared = cleared, target = target }
end

local non_priv = run_case({
    uri = "/_internal/assistant/abcdefghijklmnopqrst/schema",
    method = "GET",
    headers = {
        ["X-Assistant-User-Token"] = user_token,
        ["X-Assistant-Execution-Proof"] = valid_proof,
        ["X-Assistant-Execution-Timestamp"] = valid_ts,
        ["X-Assistant-Execution-Nonce"] = valid_nonce,
        ["X-Assistant-Execution-Extra"] = "spoof",
    },
})
assert(non_priv.status == nil)
assert(non_priv.headers["X-Assistant-Execution-Proof"] == nil)
assert(non_priv.headers["X-Assistant-Execution-Timestamp"] == nil)
assert(non_priv.headers["X-Assistant-Execution-Nonce"] == nil)
assert(non_priv.headers["X-Assistant-Execution-Extra"] == nil)
assert(non_priv.target == "/api/projects/abcdefghijklmnopqrst/assistant/schema")

local missing = run_case({
    uri = "/_internal/assistant/abcdefghijklmnopqrst/sql",
    method = "POST",
    headers = { ["X-Assistant-User-Token"] = user_token },
})
assert(missing.status == 403)

local dup = run_case({
    uri = "/_internal/assistant/abcdefghijklmnopqrst/sql",
    method = "POST",
    headers = {
        ["X-Assistant-User-Token"] = user_token,
        ["X-Assistant-Execution-Proof"] = valid_proof,
        ["x-assistant-execution-proof"] = string.rep("c", 64),
        ["X-Assistant-Execution-Timestamp"] = valid_ts,
        ["X-Assistant-Execution-Nonce"] = valid_nonce,
    },
})
assert(dup.status == 403)

local bad_auth = run_case({
    uri = "/_internal/assistant/abcdefghijklmnopqrst/privileges",
    method = "POST",
    auth_ok = false,
    headers = {
        ["X-Assistant-User-Token"] = user_token,
        ["X-Assistant-Execution-Proof"] = valid_proof,
        ["X-Assistant-Execution-Timestamp"] = valid_ts,
        ["X-Assistant-Execution-Nonce"] = valid_nonce,
    },
})
assert(bad_auth.status == 401)
assert(bad_auth.target == "")

local ok_sql = run_case({
    uri = "/_internal/assistant/abcdefghijklmnopqrst/sql",
    method = "POST",
    headers = {
        ["X-Assistant-User-Token"] = user_token,
        ["X-Assistant-Execution-Proof"] = valid_proof,
        ["X-Assistant-Execution-Timestamp"] = valid_ts,
        ["X-Assistant-Execution-Nonce"] = valid_nonce,
        ["X-Assistant-Execution-Extra"] = "spoof",
    },
})
assert(ok_sql.status == nil)
assert(ok_sql.headers["X-Assistant-Execution-Proof"] == valid_proof)
assert(ok_sql.headers["X-Assistant-Execution-Timestamp"] == valid_ts)
assert(ok_sql.headers["X-Assistant-Execution-Nonce"] == valid_nonce)
assert(ok_sql.headers["X-Assistant-Execution-Extra"] == nil)
assert(ok_sql.target == "/api/projects/abcdefghijklmnopqrst/assistant/sql")
"""
        proc = subprocess.run(
            [runtime, "-", str(LUA_ROOT / "assistant" / "gateway.lua")],
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
