"""Contract and runtime tests: strip Studio cookies and identity headers on tenant data routes."""

from __future__ import annotations

import asyncio
import base64
import os
import pathlib
import shutil
import subprocess
import sys
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
LUA_ROOT = ROOT / "studio" / "nginx" / "lua"
NGINX_CONF = ROOT / "studio" / "nginx" / "nginx.conf"
PROJECT_NGINX_TEMPLATE = ROOT / "servidor" / "generateProject" / "nginxtemplate"


def read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8")


def lua_runtime() -> str | None:
    return shutil.which("lua5.1") or shutil.which("lua") or shutil.which("resty")


def extract_nginx_location(config: str, header_prefix: str) -> str:
    assert header_prefix.endswith("{"), f"header_prefix must end with '{{': {header_prefix!r}"
    start = config.index(header_prefix)
    brace_start = start + len(header_prefix) - 1
    depth = 0
    in_quotes = False
    for idx in range(brace_start, len(config)):
        char = config[idx]
        if char == '"' and (idx == 0 or config[idx - 1] != "\\"):
            in_quotes = not in_quotes
        elif not in_quotes:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return config[start : idx + 1]
    raise AssertionError(f"Unclosed nginx location block for {header_prefix!r}")


class StudioTenantHeaderNginxContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.nginx = read(NGINX_CONF)

    def test_direct_tenant_locations_strip_cookie_and_identity_headers(self) -> None:
        direct_locations = (
            'location ~ "^/api/platform/projects/[a-z]{20}/api/rest(.*)$" {',
            'location ~ "^/api/platform/projects/[a-z]{20}/api/graphql/?$" {',
            "location /api/platform/storage {",
            'location ~ "^/storage/v1/[a-z]{20}/object/(?:public|sign)/" {',
            "location /storage/v1 {",
        )
        required_clears = (
            'proxy_set_header Cookie "";',
            'proxy_set_header Proxy-Authorization "";',
            'proxy_set_header X-User-Token "";',
            'proxy_set_header X-User-Id "";',
            'proxy_set_header X-User-Groups "";',
            'proxy_set_header X-User-Username "";',
            'proxy_set_header X-User-Display-Name "";',
            'proxy_set_header X-Step-Up-Token "";',
            'proxy_set_header Remote-Groups "";',
            'proxy_set_header Remote-Email "";',
            'proxy_set_header Remote-User "";',
            'proxy_set_header Remote-Name "";',
            'proxy_set_header X-Internal-Version "";',
            'proxy_set_header X-Internal-Service "";',
            'proxy_set_header X-Internal-Timestamp "";',
            'proxy_set_header X-Internal-Nonce "";',
            'proxy_set_header X-Internal-Signature "";',
            'proxy_set_header X-Studio-Project-Ref "";',
            'proxy_set_header X-Project-Ref "";',
        )
        for header in direct_locations:
            block = extract_nginx_location(self.nginx, header)
            for directive in required_clears:
                with self.subTest(location=header, directive=directive):
                    self.assertIn(directive, block)

    def test_platform_auth_location_strips_cookie_but_keeps_control_plane_auth(self) -> None:
        block = extract_nginx_location(self.nginx, "location /api/platform/auth {")
        for directive in (
            'proxy_set_header Cookie "";',
            'proxy_set_header Proxy-Authorization "";',
            'proxy_set_header X-Step-Up-Token "";',
            'proxy_set_header X-User-Id "";',
            'proxy_set_header X-User-Groups "";',
            'proxy_set_header X-User-Username "";',
            'proxy_set_header X-User-Display-Name "";',
            'proxy_set_header Remote-Groups "";',
            'proxy_set_header Remote-Email "";',
            'proxy_set_header Remote-User "";',
            'proxy_set_header Remote-Name "";',
            'proxy_set_header X-Studio-Project-Ref "";',
            'proxy_set_header X-Project-Ref "";',
        ):
            with self.subTest(directive=directive):
                self.assertIn(directive, block)

        for must_not_clear in (
            'proxy_set_header X-User-Token "";',
            'proxy_set_header X-Internal-Version "";',
            'proxy_set_header X-Internal-Service "";',
            'proxy_set_header X-Internal-Timestamp "";',
            'proxy_set_header X-Internal-Nonce "";',
            'proxy_set_header X-Internal-Signature "";',
        ):
            with self.subTest(must_not_clear=must_not_clear):
                self.assertNotIn(must_not_clear, block)

    def test_studio_nextjs_pg_meta_and_authelia_preserve_cookies(self) -> None:
        preserved_locations = (
            "location /authelia {",
            "location ~ ^/api/v1/projects/ {",
            "location ~* ^/api/platform/projects/ {",
            'location ~ "^/project/[a-z]{20}(?:/.*)?$" {',
            'location ~ "^/api/platform/pg-meta/([a-z]{20})(/.*)?$" {',
        )
        for header in preserved_locations:
            block = extract_nginx_location(self.nginx, header)
            with self.subTest(location=header):
                self.assertNotIn('proxy_set_header Cookie "";', block)

        authelia_block = extract_nginx_location(self.nginx, "location /authelia {")
        self.assertIn("proxy_set_header Cookie $http_cookie;", authelia_block)

        pg_meta_block = extract_nginx_location(
            self.nginx,
            'location ~ "^/api/platform/pg-meta/([a-z]{20})(/.*)?$" {',
        )
        self.assertIn("proxy_set_header      X-User-Token $auth_user_token;", pg_meta_block)

    def test_project_gateway_template_does_not_strip_external_app_cookies(self) -> None:
        template = read(PROJECT_NGINX_TEMPLATE)
        self.assertNotIn('proxy_set_header Cookie "";', template)


class StudioTenantHeaderLuaContractAndRuntimeTest(unittest.TestCase):
    def test_lua_syntax_for_all_studio_scripts(self) -> None:
        compiler = shutil.which("luac5.1") or shutil.which("luac")
        if compiler is None:
            self.skipTest("luac is not installed")
        lua_files = sorted(LUA_ROOT.rglob("*.lua"))
        self.assertTrue(lua_files)
        for path in lua_files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                subprocess.run([compiler, "-p", str(path)], check=True)

    def test_clear_tenant_headers_runs_after_access_gate_and_key_injection(self) -> None:
        direct_scripts = (
            (LUA_ROOT / "security/inject_service_key.lua", "enforce_studio()"),
            (LUA_ROOT / "security/inject_service_key_graphql.lua", "enforce_studio()"),
            (LUA_ROOT / "security/inject_service_key_storage.lua", "enforce_storage()"),
        )
        for path, gate in direct_scripts:
            source = read(path)
            with self.subTest(script=path.name):
                gate_idx = source.index(gate)
                key_idx = source.index('ngx.req.set_header("apikey", key)')
                clear_idx = source.index('require("security.clear_tenant_headers").clear()')
                self.assertLess(gate_idx, key_idx)
                self.assertLess(key_idx, clear_idx)

        storage_source = read(LUA_ROOT / "security/inject_service_key_storage.lua")
        self.assertLess(
            storage_source.index('require("security.clear_tenant_headers").clear()'),
            storage_source.index('require("proxy_rewrites.storage_vector_platform").handle()'),
        )

        auth_source = read(LUA_ROOT / "proxy_rewrites/auth.lua")
        self.assertLess(
            auth_source.index('require("security.project_access").enforce()'),
            auth_source.index("internal_hmac.apply_current_request"),
        )
        self.assertLess(
            auth_source.index("internal_hmac.apply_current_request"),
            auth_source.index(
                'require("security.clear_tenant_headers").clear({ preserve_control_plane_auth = true })'
            ),
        )

    @unittest.skipIf(sys.platform == "win32", "requires a Linux Lua runtime")
    def test_clear_tenant_headers_helper_runtime_contract(self) -> None:
        runtime = lua_runtime()
        if runtime is None:
            self.skipTest("Lua runtime is not installed")

        script = r"""
local lua_root = arg[1]
package.path = lua_root .. "/?.lua;" .. lua_root .. "/?/init.lua;" .. package.path

local function make_ngx(initial)
    local headers = {}
    for k, v in pairs(initial) do
        headers[k] = v
    end
    local function delete_ci(target)
        local low = target:lower()
        for k in pairs(headers) do
            if k:lower() == low then
                headers[k] = nil
            end
        end
    end
    _G.ngx = {
        req = {
            get_headers = function(_, raw)
                local copy = {}
                for k, v in pairs(headers) do
                    copy[raw and k or k:lower()] = v
                end
                return copy
            end,
            set_header = function(name, value)
                delete_ci(name)
                if value ~= nil then
                    headers[name] = value
                end
            end,
            clear_header = function(name)
                delete_ci(name)
            end,
        },
    }
    return headers
end

local clearer = require("security.clear_tenant_headers")

-- 1) Direct tenant data-plane mode: strips all Studio cookies, identity, and internal headers.
local direct = make_ngx({
    ["cOoKiE"] = "authelia_session=secret-session-cookie",
    ["Proxy-Authorization"] = "Basic dXNlcjpwYXNz",
    ["X-User-Token"] = "v1.payload.sig",
    ["X-User-Id"] = "user-uuid",
    ["X-User-Groups"] = "active,admin",
    ["X-User-Username"] = "admin",
    ["X-User-Display-Name"] = "Admin User",
    ["X-User-Custom"] = "leaked",
    ["X-Step-Up-Token"] = "step-up-secret",
    ["Remote-Groups"] = "active,admin",
    ["Remote-Email"] = "admin@example.test",
    ["Remote-User"] = "admin",
    ["Remote-Name"] = "Admin",
    ["Remote-Custom"] = "forged",
    ["X-Internal-Version"] = "internal-hmac-v1",
    ["X-Internal-Service"] = "studio-nginx",
    ["X-Internal-Timestamp"] = "1700000000",
    ["X-Internal-Nonce"] = "abcdef0123456789abcdef0123456789",
    ["X-Internal-Signature"] = "deadbeef",
    ["X-Internal-Extra"] = "extra",
    ["X-Studio-Project-Ref"] = "abcdefghijklmnopqrst",
    ["X-Studio-Identity"] = "signed-identity",
    ["X-Assistant-Execution-Proof"] = "proof",
    ["X-Identity-Proxy-Key"] = "proxy-key",
    ["X-Shared-Token"] = "shared-secret",
    ["X-Project-Ref"] = "abcdefghijklmnopqrst",
    ["Authorization"] = "Bearer sb_secret_admin",
    ["apikey"] = "sb_secret_admin",
    ["Prefer"] = "return=representation",
    ["Range"] = "0-9",
    ["Content-Profile"] = "public",
    ["Accept-Profile"] = "public",
    ["Tus-Resumable"] = "1.0.0",
    ["Upload-Length"] = "1024",
    ["Upload-Metadata"] = "bucketName ZGVtbw==",
    ["Upload-Offset"] = "0",
    ["x-upsert"] = "true",
    ["x-source"] = "supabase-dashboard",
    ["Content-Type"] = "application/json",
})
clearer.clear()

for _, forbidden in ipairs({
    "cOoKiE", "Cookie", "Proxy-Authorization",
    "X-User-Token", "X-User-Id", "X-User-Groups", "X-User-Username", "X-User-Display-Name", "X-User-Custom",
    "X-Step-Up-Token",
    "Remote-Groups", "Remote-Email", "Remote-User", "Remote-Name", "Remote-Custom",
    "X-Internal-Version", "X-Internal-Service", "X-Internal-Timestamp", "X-Internal-Nonce", "X-Internal-Signature", "X-Internal-Extra",
    "X-Studio-Project-Ref", "X-Studio-Identity", "X-Assistant-Execution-Proof", "X-Identity-Proxy-Key",
    "X-Shared-Token", "X-Project-Ref",
}) do
    assert(direct[forbidden] == nil, "direct mode failed to clear " .. forbidden)
end

assert(direct["Authorization"] == "Bearer sb_secret_admin")
assert(direct["apikey"] == "sb_secret_admin")
assert(direct["Prefer"] == "return=representation")
assert(direct["Range"] == "0-9")
assert(direct["Content-Profile"] == "public")
assert(direct["Accept-Profile"] == "public")
assert(direct["Tus-Resumable"] == "1.0.0")
assert(direct["Upload-Length"] == "1024")
assert(direct["Upload-Metadata"] == "bucketName ZGVtbw==")
assert(direct["Upload-Offset"] == "0")
assert(direct["x-upsert"] == "true")
assert(direct["x-source"] == "supabase-dashboard")
assert(direct["Content-Type"] == "application/json")

-- 2) Control-plane proxy mode (/api/platform/auth -> projects-api):
-- strips Cookie, X-Step-Up-Token, Remote-*, non-token X-User-*, X-Studio-*, forged X-Internal-*,
-- while preserving X-User-Token and the 5 canonical X-Internal-* HMAC headers.
local cp = make_ngx({
    ["Cookie"] = "authelia_session=secret-session-cookie",
    ["Proxy-Authorization"] = "Basic secret",
    ["X-Step-Up-Token"] = "step-up-secret",
    ["X-User-Token"] = "v1.payload.sig",
    ["X-User-Id"] = "user-uuid",
    ["X-User-Groups"] = "active,admin",
    ["X-User-Username"] = "admin",
    ["X-User-Display-Name"] = "Admin User",
    ["X-User-Extra"] = "strip-me",
    ["Remote-Groups"] = "active,admin",
    ["Remote-Email"] = "admin@example.test",
    ["Remote-User"] = "admin",
    ["Remote-Name"] = "Admin",
    ["X-Internal-Version"] = "internal-hmac-v1",
    ["X-Internal-Service"] = "studio-nginx",
    ["X-Internal-Timestamp"] = "1700000000",
    ["X-Internal-Nonce"] = "abcdef0123456789abcdef0123456789",
    ["X-Internal-Signature"] = "deadbeef",
    ["X-Internal-Spoof"] = "must-clear",
    ["X-Studio-Project-Ref"] = "abcdefghijklmnopqrst",
    ["X-Project-Ref"] = "abcdefghijklmnopqrst",
    ["Authorization"] = "Bearer service_jwt",
    ["apikey"] = "service_jwt",
    ["Content-Type"] = "application/json",
})
clearer.clear({ preserve_control_plane_auth = true })

for _, forbidden in ipairs({
    "Cookie", "Proxy-Authorization", "X-Step-Up-Token",
    "X-User-Id", "X-User-Groups", "X-User-Username", "X-User-Display-Name", "X-User-Extra",
    "Remote-Groups", "Remote-Email", "Remote-User", "Remote-Name",
    "X-Internal-Spoof", "X-Studio-Project-Ref", "X-Project-Ref",
}) do
    assert(cp[forbidden] == nil, "control-plane mode failed to clear " .. forbidden)
end

assert(cp["X-User-Token"] == "v1.payload.sig")
assert(cp["X-Internal-Version"] == "internal-hmac-v1")
assert(cp["X-Internal-Service"] == "studio-nginx")
assert(cp["X-Internal-Timestamp"] == "1700000000")
assert(cp["X-Internal-Nonce"] == "abcdef0123456789abcdef0123456789")
assert(cp["X-Internal-Signature"] == "deadbeef")
assert(cp["Authorization"] == "Bearer service_jwt")
assert(cp["apikey"] == "service_jwt")
assert(cp["Content-Type"] == "application/json")
"""
        subprocess.run([runtime, "-", str(LUA_ROOT)], input=script, text=True, check=True)

    @unittest.skipIf(sys.platform == "win32", "requires a Linux Lua runtime")
    def test_all_four_proxy_scripts_enforce_then_strip_for_admin_and_member(self) -> None:
        runtime = lua_runtime()
        if runtime is None:
            self.skipTest("Lua runtime is not installed")

        script = r"""
local lua_root = arg[1]
package.path = lua_root .. "/?.lua;" .. lua_root .. "/?/init.lua;" .. package.path

local function run_script(rel_path, opts)
    local headers = {}
    for k, v in pairs(opts.headers) do
        headers[k] = v
    end
    local function delete_ci(target)
        local low = target:lower()
        for k in pairs(headers) do
            if k:lower() == low then
                headers[k] = nil
            end
        end
    end
    local function get_ci(target)
        local low = target:lower()
        for k, v in pairs(headers) do
            if k:lower() == low then
                return v
            end
        end
        return nil
    end

    local saw_cookie_during_enforce = false
    local enforce_called = false

    _G.ngx = {
        HTTP_SERVICE_UNAVAILABLE = 503,
        HTTP_INTERNAL_SERVER_ERROR = 500,
        HTTP_NOT_IMPLEMENTED = 501,
        HTTP_PUT = "PUT",
        ctx = {},
        header = {},
        var = {
            uri = opts.uri,
            request_method = opts.method or "GET",
            is_args = "",
            args = "",
            cookie_authelia_session = "authelia-cookie-value",
            server_path = "https://backend.example/" .. opts.ref,
        },
        req = {
            get_method = function() return _G.ngx.var.request_method end,
            set_method = function(m) _G.ngx.var.request_method = m end,
            set_uri = function(u) _G.ngx.var.uri = u end,
            get_headers = function(_, raw)
                local copy = {}
                for k, v in pairs(headers) do
                    copy[raw and k or k:lower()] = v
                end
                return copy
            end,
            set_header = function(name, value)
                delete_ci(name)
                if value ~= nil then
                    headers[name] = value
                end
            end,
            clear_header = function(name)
                delete_ci(name)
            end,
        },
        say = function() end,
        exit = function(code) error("unexpected ngx.exit: " .. tostring(code)) end,
    }

    local function fake_enforce()
        enforce_called = true
        -- Verify session cookie is still readable when login_session.fingerprint() runs.
        saw_cookie_during_enforce = (_G.ngx.var.cookie_authelia_session == "authelia-cookie-value")
            and (get_ci("Cookie") ~= nil)
        -- Simulate user_context_headers.apply() + request_context.capture().
        _G.ngx.req.set_header("Remote-Groups", opts.role == "admin" and "active,admin" or "active")
        _G.ngx.req.set_header("X-User-Groups", opts.role == "admin" and "active,admin" or "active")
        _G.ngx.req.set_header("X-User-Username", opts.role)
        _G.ngx.req.set_header("X-User-Display-Name", "User " .. opts.role)
        _G.ngx.req.set_header("X-User-Token", "v1.signed." .. opts.role)
        _G.ngx.req.set_header("X-Project-Ref", opts.ref)
        _G.ngx.req.clear_header("X-Studio-Project-Ref")
        return { ref = opts.ref, role = opts.role, enc_admin_key = "enc-key" }
    end

    package.loaded["security.project_access"] = {
        enforce = fake_enforce,
        enforce_studio = fake_enforce,
        enforce_storage = fake_enforce,
    }
    package.loaded["security.storage_upload_limit"] = { enforce = function() end }
    package.loaded["security.studio_administrative_key"] = {
        load = function() return "sb_secret_tenant_admin_key" end,
    }
    package.loaded["security.get_service_key"] = function() return "jwt_service_role_key" end
    package.loaded["utils.proxy_uri"] = { escape_path = function(u) return u end }
    package.loaded["proxy_rewrites.storage"] = { rewrite = function() end }
    package.loaded["proxy_rewrites.storage_public_url"] = { handle = function() end }
    package.loaded["proxy_rewrites.storage_vector_platform"] = { handle = function() return false end }
    package.loaded["security.internal_hmac"] = {
        apply_current_request = function()
            _G.ngx.req.set_header("X-Internal-Version", "internal-hmac-v1")
            _G.ngx.req.set_header("X-Internal-Service", "studio-nginx")
            _G.ngx.req.set_header("X-Internal-Timestamp", "1700000000")
            _G.ngx.req.set_header("X-Internal-Nonce", "0123456789abcdef0123456789abcdef")
            _G.ngx.req.set_header("X-Internal-Signature", "a1b2c3")
            return true
        end,
    }
    package.loaded["security.clear_tenant_headers"] = nil

    dofile(lua_root .. "/" .. rel_path)
    assert(enforce_called, rel_path .. " did not call project_access.enforce*")
    assert(saw_cookie_during_enforce, rel_path .. " cleared Cookie before enforce*")
    return headers
end

local ref = "abcdefghijklmnopqrst"
local base_headers = {
    ["Cookie"] = "authelia_session=authelia-cookie-value",
    ["X-Step-Up-Token"] = "step-up-secret",
    ["Proxy-Authorization"] = "Basic secret",
    ["X-Studio-Project-Ref"] = ref,
    ["X-Internal-Spoof"] = "forged",
    ["Prefer"] = "return=representation",
    ["Range"] = "0-10",
    ["Tus-Resumable"] = "1.0.0",
    ["Upload-Length"] = "42",
    ["Content-Type"] = "application/json",
}

for _, role in ipairs({ "member", "admin" }) do
    -- 1) inject_service_key.lua (REST & /storage/v1)
    local h_rest = run_script("security/inject_service_key.lua", {
        ref = ref, role = role, uri = "/rest/v1/items", headers = base_headers,
    })
    assert(h_rest["Authorization"] == "Bearer sb_secret_tenant_admin_key")
    assert(h_rest["apikey"] == "sb_secret_tenant_admin_key")
    assert(h_rest["Prefer"] == "return=representation")
    assert(h_rest["Range"] == "0-10")
    assert(h_rest["Tus-Resumable"] == "1.0.0")
    assert(h_rest["Upload-Length"] == "42")
    for _, k in ipairs({ "Cookie", "X-User-Token", "X-User-Groups", "X-User-Username", "X-User-Display-Name", "Remote-Groups", "X-Step-Up-Token", "Proxy-Authorization", "X-Project-Ref", "X-Internal-Spoof" }) do
        assert(h_rest[k] == nil, "inject_service_key leaked " .. k .. " for " .. role)
    end

    -- 2) inject_service_key_graphql.lua (GraphQL)
    local gql_headers = {}
    for k, v in pairs(base_headers) do gql_headers[k] = v end
    gql_headers["X-GraphQL-Authorization"] = "Bearer end_user_jwt"
    local h_gql = run_script("security/inject_service_key_graphql.lua", {
        ref = ref, role = role, uri = "/graphql/v1", method = "POST", headers = gql_headers,
    })
    assert(h_gql["Authorization"] == "Bearer end_user_jwt")
    assert(h_gql["apikey"] == "sb_secret_tenant_admin_key")
    for _, k in ipairs({ "Cookie", "X-User-Token", "X-User-Groups", "Remote-Groups", "X-Step-Up-Token", "Proxy-Authorization", "X-Project-Ref", "X-Internal-Spoof" }) do
        assert(h_gql[k] == nil, "inject_service_key_graphql leaked " .. k .. " for " .. role)
    end

    -- 3) inject_service_key_storage.lua (/api/platform/storage)
    local h_storage = run_script("security/inject_service_key_storage.lua", {
        ref = ref, role = role, uri = "/storage/v1/bucket", headers = base_headers,
    })
    assert(h_storage["Authorization"] == "Bearer sb_secret_tenant_admin_key")
    assert(h_storage["apikey"] == "sb_secret_tenant_admin_key")
    for _, k in ipairs({ "Cookie", "X-User-Token", "X-User-Groups", "Remote-Groups", "X-Step-Up-Token", "Proxy-Authorization", "X-Project-Ref", "X-Internal-Spoof" }) do
        assert(h_storage[k] == nil, "inject_service_key_storage leaked " .. k .. " for " .. role)
    end

    -- 4) proxy_rewrites/auth.lua (/api/platform/auth -> projects-api)
    local h_auth = run_script("proxy_rewrites/auth.lua", {
        ref = ref, role = role, uri = "/api/platform/auth/" .. ref .. "/users", method = "GET", headers = base_headers,
    })
    assert(h_auth["Authorization"] == "Bearer jwt_service_role_key")
    assert(h_auth["apikey"] == "jwt_service_role_key")
    assert(h_auth["X-User-Token"] == "v1.signed." .. role)
    assert(h_auth["X-Internal-Version"] == "internal-hmac-v1")
    assert(h_auth["X-Internal-Service"] == "studio-nginx")
    assert(h_auth["X-Internal-Signature"] == "a1b2c3")
    for _, k in ipairs({ "Cookie", "X-Step-Up-Token", "Proxy-Authorization", "X-User-Groups", "X-User-Username", "X-User-Display-Name", "Remote-Groups", "X-Project-Ref", "X-Internal-Spoof" }) do
        assert(h_auth[k] == nil, "proxy_rewrites/auth leaked " .. k .. " for " .. role)
    end
end
"""
        env = {
            **dict(os.environ),
            "SERVER_DOMAIN": "https://backend.example",
            "STUDIO_GATEWAY_HMAC_SECRET": "a" * 64,
        }
        subprocess.run([runtime, "-", str(LUA_ROOT)], input=script, text=True, check=True, env=env)


class StudioTenantHeaderPlatformAuthProxyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if str(API_ROOT) not in sys.path:
            sys.path.insert(0, str(API_ROOT))
        env_defaults = {
            "DB_DSN": "postgresql://placeholder:placeholder@localhost:5432/placeholder",
            "PROJECT_SECRETS_MASTER_KEY": base64.urlsafe_b64encode(b"0" * 32).decode(),
            "PG_META_CRYPTO_KEY": base64.urlsafe_b64encode(b"1" * 32).decode(),
            "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"2" * 32).decode(),
            "NGINX_HMAC_SECRET": "n" * 48,
            "NGINX_SHARED_TOKEN": "t" * 32,
            "STUDIO_GATEWAY_HMAC_SECRET": "1" * 64,
            "PROJECTS_API_HMAC_SECRET": "2" * 64,
            "ASSISTANT_EXECUTION_HMAC_SECRET": "5" * 64,
            "INTERNAL_HMAC_REDIS_PASSWORD": "4" * 64,
            "STUDIO_ANALYTICS_HMAC_SECRET": "3" * 64,
            "LOGFLARE_PRIVATE_ACCESS_TOKEN": "logflare-test",
            "HOST_AGENT_HMAC_SECRET": "host-agent-test",
        }
        missing_env = {k: v for k, v in env_defaults.items() if k not in os.environ}
        with mock.patch.dict(os.environ, missing_env, clear=False):
            from app.routers import platform_auth

        cls.platform_auth = platform_auth

    def test_stripped_headers_include_cookie_and_identity_headers(self) -> None:
        required = {
            "cookie",
            "proxy-authorization",
            "x-step-up-token",
            "x-user-token",
            "x-user-id",
            "x-user-groups",
            "x-user-username",
            "x-user-display-name",
            "x-project-ref",
            "remote-groups",
            "remote-email",
            "remote-user",
            "remote-name",
            "x-internal-version",
            "x-internal-service",
            "x-internal-timestamp",
            "x-internal-nonce",
            "x-internal-signature",
        }
        missing = required - set(self.platform_auth.STRIPPED_REQUEST_HEADERS)
        self.assertEqual(missing, set())

        for header in (
            "Cookie",
            "COOKIE",
            "X-Step-Up-Token",
            "Remote-User",
            "Remote-Name",
            "X-User-Id",
            "X-Project-Ref",
            "Proxy-Authorization",
            "X-Studio-Custom",
            "X-Internal-Extra",
            "X-Assistant-Secret",
        ):
            with self.subTest(header=header):
                self.assertTrue(self.platform_auth._is_stripped_request_header(header))

        for preserved in ("Accept", "Content-Type", "X-Supabase-Api-Version", "X-Forwarded-Proto"):
            with self.subTest(preserved=preserved):
                self.assertFalse(self.platform_auth._is_stripped_request_header(preserved))

    def test_proxy_project_auth_admin_strips_cookies_and_identity_before_gotrue(self) -> None:
        platform_auth = self.platform_auth

        class _Acquire:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class _Pool:
            def acquire(self):
                return _Acquire()

        class _QueryParams:
            def multi_items(self):
                return [("page", "1")]

        class _State:
            internal_service = "studio-nginx"

        class _Request:
            method = "GET"
            state = _State()
            query_params = _QueryParams()
            headers = {
                "Host": "backend.example",
                "Cookie": "authelia_session=secret-admin-cookie",
                "Proxy-Authorization": "Basic secret",
                "X-Step-Up-Token": "step-up-secret",
                "X-User-Token": "v1.payload.sig",
                "X-User-Id": "00000000-0000-0000-0000-000000000001",
                "X-User-Groups": "active,admin",
                "X-User-Username": "admin",
                "X-User-Display-Name": "Admin",
                "X-Project-Ref": "abcdefghijklmnopqrst",
                "X-Studio-Identity": "signed-studio-id",
                "X-Internal-Version": "internal-hmac-v1",
                "X-Internal-Service": "studio-nginx",
                "X-Internal-Timestamp": "1700000000",
                "X-Internal-Nonce": "0123456789abcdef0123456789abcdef",
                "X-Internal-Signature": "deadbeef",
                "Remote-Groups": "active,admin",
                "Remote-Email": "admin@example.test",
                "Remote-User": "admin",
                "Remote-Name": "Admin",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-Supabase-Api-Version": "2024-01-01",
            }

            async def body(self) -> bytes:
                return b""

        captured: dict[str, object] = {}

        class _UpstreamResponse:
            content = b'{"users":[]}'
            status_code = 200
            headers = {"content-type": "application/json"}

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def request(self, method, url, *, params=None, headers=None, content=None):
                captured["method"] = method
                captured["url"] = url
                captured["headers"] = dict(headers or {})
                return _UpstreamResponse()

        for role, is_admin in (("member", False), ("admin", True)):
            captured.clear()
            with (
                self.subTest(role=role),
                mock.patch.object(
                    platform_auth,
                    "resolve_authenticated_user",
                    new=mock.AsyncMock(return_value={"db_user_id": "u1", "is_global_admin": is_admin}),
                ),
                mock.patch.object(
                    platform_auth,
                    "get_public_project_row",
                    new=mock.AsyncMock(return_value={"id": "p1", "name": "demo"}),
                ),
                mock.patch.object(
                    platform_auth,
                    "ensure_project_member_access",
                    new=mock.AsyncMock(return_value=role),
                ),
                mock.patch.object(
                    platform_auth,
                    "_project_service_key",
                    return_value="tenant-service-role-jwt",
                ),
                mock.patch.object(platform_auth.httpx, "AsyncClient", _FakeAsyncClient),
            ):
                response = asyncio.run(
                    platform_auth.proxy_project_auth_admin(
                        "abcdefghijklmnopqrst",
                        "auth/v1/admin/users",
                        _Request(),
                        pool=_Pool(),
                    )
                )
                self.assertEqual(response.status_code, 200)
                sent = {k.lower(): v for k, v in captured["headers"].items()}
                self.assertEqual(sent["authorization"], "Bearer tenant-service-role-jwt")
                self.assertEqual(sent["apikey"], "tenant-service-role-jwt")
                self.assertEqual(sent["accept"], "application/json")
                self.assertEqual(sent["content-type"], "application/json")
                self.assertEqual(sent["x-supabase-api-version"], "2024-01-01")
                for leaked in (
                    "cookie",
                    "proxy-authorization",
                    "x-step-up-token",
                    "x-user-token",
                    "x-user-id",
                    "x-user-groups",
                    "x-user-username",
                    "x-user-display-name",
                    "x-project-ref",
                    "x-studio-identity",
                    "x-internal-version",
                    "x-internal-service",
                    "x-internal-timestamp",
                    "x-internal-nonce",
                    "x-internal-signature",
                    "remote-groups",
                    "remote-email",
                    "remote-user",
                    "remote-name",
                ):
                    self.assertNotIn(leaked, sent, f"{leaked} leaked to GoTrue for {role}")


if __name__ == "__main__":
    unittest.main()
