"""Unit and contract tests for Studio gateway security hardening."""

from __future__ import annotations

import ast
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
LUA = ROOT / "studio" / "nginx" / "lua"
NGINX = ROOT / "studio" / "nginx" / "nginx.conf"
API_ROOT = ROOT / "servidor" / "api-internal"


def lua_runtime() -> str | None:
    return shutil.which("lua5.1") or shutil.which("lua") or shutil.which("resty")


def run_lua(script: str, *, env: dict[str, str] | None = None) -> None:
    runtime = lua_runtime()
    if runtime is None:
        raise RuntimeError("Lua runtime is required for gateway hardening tests")
    result = subprocess.run(
        [runtime, "-e", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"Lua script failed ({result.returncode}):\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


def minimal_cjson_preload() -> str:
    return r'''
package.preload["cjson.safe"] = function()
    local function esc(s)
        return (tostring(s):gsub('\\', '\\\\'):gsub('"', '\\"'))
    end
    local function encode(v)
        if type(v) == "table" then
            local parts = {}
            for k, val in pairs(v) do
                parts[#parts + 1] = '"' .. esc(k) .. '":' .. encode(val)
            end
            return "{" .. table.concat(parts, ",") .. "}"
        elseif type(v) == "string" then
            return '"' .. esc(v) .. '"'
        elseif type(v) == "boolean" or type(v) == "number" then
            return tostring(v)
        end
        return "null"
    end
    return {
        encode = encode,
        decode = function(raw)
            if type(raw) ~= "string" then return nil end
            if raw == "{}" then return {} end
            local ref = raw:match('"ref"%s*:%s*"([^"]+)"')
            if ref then
                return {
                    ref = ref,
                    technical_name = raw:match('"technical_name"%s*:%s*"([^"]+)"') or "demo_proj",
                    anon_key = raw:match('"anon_key"%s*:%s*"([^"]+)"') or "anon",
                    project_uuid = raw:match('"project_uuid"%s*:%s*"([^"]+)"') or "11111111-1111-4111-8111-111111111111",
                    enc_admin_key = raw:match('"enc_admin_key"%s*:%s*"([^"]+)"'),
                    role = raw:match('"role"%s*:%s*"([^"]+)"'),
                }
            end
            return nil
        end,
    }
end
'''


class LogflareBackendDefenseTest(unittest.TestCase):
    def test_analytics_path_validation_rejects_traversal_and_empty(self) -> None:
        source = (API_ROOT / "app" / "routers" / "internal.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        ns = {"re": __import__("re")}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "_analytics_allowed_methods":
                exec(compile(ast.Module(body=[node], type_ignores=[]), "<internal>", "exec"), ns)
        fn = ns["_analytics_allowed_methods"]
        self.assertEqual(fn("api/backends"), {"GET", "POST"})
        self.assertEqual(fn("api/backends/my-backend_1"), {"GET", "PUT", "DELETE"})
        self.assertEqual(fn("api/endpoints/query/logs.v1"), {"GET"})
        self.assertEqual(fn("api/sources"), {"GET"})
        self.assertEqual(fn("api/rules"), {"POST"})
        for bad in (
            "",
            "api/endpoints/query/.",
            "api/endpoints/query/..",
            "api/backends/.",
            "api/backends/..",
            "api//backends",
            "api/backends\\x",
            "api/backends/a/../b",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(fn(bad))

    def test_proxy_global_analytics_rejects_end_user_context(self) -> None:
        source = (API_ROOT / "app" / "routers" / "internal.py").read_text(encoding="utf-8")
        start = source.index("async def proxy_global_analytics(")
        end = source.index('@router.post("/api/projects/internal/users/sync"', start)
        block = source[start:end]
        self.assertIn("_require_studio_nginx(request)", block)
        self.assertIn("_reject_end_user_context(request)", block)

    def test_nginx_requires_non_empty_logflare_path_and_rejects_empty(self) -> None:
        nginx = NGINX.read_text(encoding="utf-8")
        self.assertIn("location = /_internal/logflare {", nginx)
        self.assertIn("location = /_internal/logflare/ {", nginx)
        self.assertIn("location ~ ^/_internal/logflare/(?<logflare_path>.+)$ {", nginx)
        self.assertNotIn("(?<logflare_path>.*)", nginx)

        signer = (LUA / "security" / "projects_api_signer.lua").read_text(encoding="utf-8")
        self.assertIn('^/_internal/logflare/(.+)$', signer)
        self.assertNotIn('^/_internal/logflare/(.*)$', signer)

    def test_logflare_guard_runtime_cases(self) -> None:
        runtime = lua_runtime()
        if runtime is None:
            raise RuntimeError("Lua runtime is required")
        result = subprocess.run(
            [runtime, str(ROOT / "tests" / "smoke" / "test_logflare_internal_guard_runtime.lua")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


class StudioCsrfHardeningTest(unittest.TestCase):
    def test_csrf_covers_auth_api_and_guards_wire_enforcement(self) -> None:
        csrf_src = (LUA / "security" / "csrf.lua").read_text(encoding="utf-8")
        self.assertIn('uri:find("^/auth/api/")', csrf_src)
        for rel in (
            "security/check_authenticated.lua",
            "security/check_admin.lua",
            "security/check_admin_with_email.lua",
            "security/user_me.lua",
        ):
            src = (LUA / rel).read_text(encoding="utf-8")
            self.assertIn('require("security.csrf").enforce()', src, rel)

        pwd_proxy = (LUA / "admin_api" / "authelia_password_proxy.lua").read_text(encoding="utf-8")
        self.assertIn("csrf.enforce()", pwd_proxy)
        self.assertIn("csrf.require_json()", pwd_proxy)

    def test_csrf_runtime_enforces_auth_api_and_rejects_duplicate_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            origin_file = pathlib.Path(tmp) / ".studio-origin"
            origin_file.write_text("https://studio.example.test:9091\n", encoding="utf-8")
            script = f'''
package.path = "{LUA.as_posix()}/?.lua;{LUA.as_posix()}/?/init.lua;" .. package.path
{minimal_cjson_preload()}
local real_open = io.open
io.open = function(path, mode)
    if path == "/config/.studio-origin" then
        return real_open("{origin_file.as_posix()}", mode)
    end
    return real_open(path, mode)
end

local last_status, last_body
local function reset(method, uri, headers)
    last_status, last_body = nil, nil
    _G.ngx = {{
        is_subrequest = false,
        status = 0,
        header = {{}},
        var = {{ uri = uri }},
        req = {{
            get_method = function() return method end,
            get_headers = function() return headers or {{}} end,
        }},
        say = function(body) last_body = body end,
        exit = function(status) last_status = status; return false end,
    }}
end

local csrf = require("security.csrf")

reset("POST", "/auth/api/change-password", {{}})
assert(csrf.enforce() == false and last_status == 403 and last_body:find("csrf_origin_denied"))

reset("POST", "/auth/api/reset-password", {{ Origin = "https://evil.example.test" }})
assert(csrf.enforce() == false and last_status == 403 and last_body:find("csrf_origin_denied"))

reset("POST", "/auth/api/change-password", {{
    Origin = {{ "https://studio.example.test:9091", "https://evil.example.test" }},
}})
assert(csrf.enforce() == false and last_status == 403 and last_body:find("csrf_origin_denied"))

reset("POST", "/auth/api/change-password", {{
    Origin = "https://studio.example.test:9091",
    ["Sec-Fetch-Site"] = "cross-site",
}})
assert(csrf.enforce() == false and last_status == 403 and last_body:find("csrf_fetch_site_denied"))

reset("POST", "/auth/api/change-password", {{
    Origin = "https://studio.example.test:9091",
    ["Sec-Fetch-Site"] = "same-origin",
    ["Content-Type"] = "application/json; charset=utf-8",
}})
assert(csrf.enforce() == true)
assert(csrf.require_json() == true)

reset("POST", "/auth/api/change-password", {{
    ["Content-Type"] = {{ "application/json", "text/plain" }},
}})
assert(csrf.require_json() == false and last_status == 415)

reset("POST", "/api/internal/push", {{}})
assert(csrf.enforce() == true)

reset("POST", "/api/internal/push", {{ Cookie = "authelia_session=abc" }})
assert(csrf.enforce() == false and last_status == 403)
'''
            run_lua(script)


class CanonicalHostEnforcementTest(unittest.TestCase):
    def test_canonical_origin_runtime_host_matching_and_redirects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            origin_file = pathlib.Path(tmp) / ".studio-origin"
            origin_file.write_text("https://studio.example.test\n", encoding="utf-8")
            script = f'''
package.path = "{LUA.as_posix()}/?.lua;{LUA.as_posix()}/?/init.lua;" .. package.path
{minimal_cjson_preload()}
local real_open = io.open
io.open = function(path, mode)
    if path == "/config/.studio-origin" then
        return real_open("{origin_file.as_posix()}", mode)
    end
    return real_open(path, mode)
end

local last_status, last_body, redirected
local function reset(uri, request_uri, headers)
    last_status, last_body, redirected = nil, nil, nil
    _G.ngx = {{
        is_subrequest = false,
        HTTP_MOVED_PERMANENTLY = 301,
        status = 0,
        header = {{}},
        var = {{ uri = uri, request_uri = request_uri }},
        req = {{
            get_headers = function() return headers or {{}} end,
        }},
        say = function(body) last_body = body end,
        exit = function(status) last_status = status; return false end,
        redirect = function(target, code) redirected = {{ target = target, code = code }}; return true end,
    }}
end

local co = require("security.canonical_origin")
assert(co.get() == "https://studio.example.test")
assert(co.host() == "studio.example.test")
assert(co.matches_host("studio.example.test") == true)
assert(co.matches_host("STUDIO.EXAMPLE.TEST:443") == true)
assert(co.matches_host("studio.example.test:8443") == false)
assert(co.matches_host("evil.example.test") == false)
assert(co.matches_host("nginx") == false)
assert(co.is_valid_origin("https://[not-ipv6]:9091") == false)
assert(co.is_valid_origin("https://[not-ipv6]") == false)
assert(co.is_valid_origin("https://[::1]:9091") == true)
assert(co.is_valid_origin("https://[::1]:443") == true)

reset("/api/projects", "/api/projects", {{ Host = "evil.example.test" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/api/projects", "/api/projects", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/api/projects", "/api/projects", {{ Host = {{ "studio.example.test", "evil.example.test" }} }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/_internal/logflare/api/backends", "/_internal/logflare/api/backends", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/_internal/assistant/abcdefghijklmnopqrst/context", "/_internal/assistant/abcdefghijklmnopqrst/context", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/_internal/assistant/abcdefghijklmnopqrst/privileges", "/_internal/assistant/abcdefghijklmnopqrst/privileges", {{ Host = "nginx" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/_internal/assistant/shortref/context", "/_internal/assistant/shortref/context", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/_internal/assistant/abcdefghijklmnopqrstu/context", "/_internal/assistant/abcdefghijklmnopqrstu/context", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/_internal/assistant/abcdefghijklmnopqrst/unknown", "/_internal/assistant/abcdefghijklmnopqrst/unknown", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/_internal/assistant/abcdefghijklmnopqrst/context/extra", "/_internal/assistant/abcdefghijklmnopqrst/context/extra", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/internal/cache/service-key/abcdefghijklmnopqrst", "/internal/cache/service-key/abcdefghijklmnopqrst", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/internal/cache/service-key/short", "/internal/cache/service-key/short", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/internal/cache/studio-context/abcdefghijklmnopqrst", "/internal/cache/studio-context/abcdefghijklmnopqrst", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/internal/cache/studio-context/abcdefghijklmnopqrstu", "/internal/cache/studio-context/abcdefghijklmnopqrstu", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/api/internal/push", "/api/internal/push", {{ Host = "nginx:443" }})
assert(co.enforce_host(true) == "https://studio.example.test")

reset("/api/internal/push", "/api/internal/push", {{ Host = "nginx:443", Cookie = "s=1" }})
assert(co.enforce_host(true) == nil and last_status == 421)

reset("/login", "//evil.example.test", {{ Host = "studio.example.test" }})
assert(co.redirect_to_https() == true)
assert(redirected.code == 301 and redirected.target == "https://studio.example.test/")

reset("/login", "/projects", {{ Host = "evil.example.test" }})
assert(co.redirect_to_https() == nil and last_status == 421 and redirected == nil)
'''
            run_lua(script)

    def test_handlers_no_longer_fallback_to_http_host(self) -> None:
        avatar = (LUA / "admin_api" / "user_avatar_handler.lua").read_text(encoding="utf-8")
        auth_req = (LUA / "security" / "authentication_required.lua").read_text(encoding="utf-8")
        pub_url = (LUA / "proxy_rewrites" / "storage_public_url.lua").read_text(encoding="utf-8")
        body_filter = (LUA / "proxy_rewrites" / "storage_body_filter.lua").read_text(encoding="utf-8")
        resumable = (LUA / "proxy_rewrites" / "storage_resumable_location.lua").read_text(encoding="utf-8")

        self.assertNotIn("http_host", avatar)
        self.assertIn("canonical_origin.get()", avatar)
        self.assertIn("canonical_origin.get()", auth_req)
        self.assertIn("canonical_origin.safe_redirect_path", auth_req)
        self.assertIn("canonical_origin.is_valid_origin", pub_url)
        self.assertIn("canonical_origin.is_valid_origin", body_filter)
        self.assertIn("valid_origin", resumable)


class StorageUploadLimitHardeningTest(unittest.TestCase):
    def test_chunked_deferred_missing_and_ambiguous_lengths_are_rejected(self) -> None:
        script = f'''
package.path = "{LUA.as_posix()}/?.lua;{LUA.as_posix()}/?/init.lua;" .. package.path
{minimal_cjson_preload()}

local last_status, last_body
local function run(method, uri, headers, ctx)
    last_status, last_body = nil, nil
    _G.ngx = {{
        HTTP_BAD_REQUEST = 400,
        HTTP_FORBIDDEN = 403,
        HTTP_REQUEST_ENTITY_TOO_LARGE = 413,
        status = 0,
        header = {{}},
        var = {{ uri = uri }},
        req = {{
            get_method = function() return method end,
            get_headers = function() return headers end,
        }},
        say = function(body) last_body = body end,
        exit = function(status) last_status = status; return status end,
    }}
    local limiter = require("security.storage_upload_limit")
    limiter.enforce(ctx)
    return last_status, last_body
end

local ctx = {{ file_size_limit = 100 }}

assert(run("POST", "/storage/v1/object/bucket/a.bin", {{ ["Transfer-Encoding"] = "chunked" }}, ctx) == 411)
assert(run("POST", "/storage/v1/object/bucket/a.bin", {{ ["Transfer-Encoding"] = "chunked", ["Content-Length"] = "10" }}, ctx) == 411)
assert(run("POST", "/storage/v1/object/bucket/a.bin", {{}}, ctx) == 411)
assert(run("POST", "/storage/v1/upload/resumable", {{ ["Upload-Defer-Length"] = "1" }}, ctx) == 411)
assert(run("POST", "/storage/v1/upload/resumable", {{ ["Content-Length"] = "0" }}, ctx) == 411)
assert(run("POST", "/storage/v1/upload/resumable", {{ ["Upload-Length"] = "100" }}, ctx) == nil)
assert(run("POST", "/storage/v1/upload/resumable", {{ ["Upload-Length"] = "101" }}, ctx) == 413)
assert(run("POST", "/storage/v1/upload/resumable", {{ ["Upload-Length"] = "0" }}, ctx) == nil)
assert(run("PATCH", "/storage/v1/upload/resumable/abc", {{ ["Content-Length"] = "50" }}, ctx) == nil)
assert(run("PATCH", "/storage/v1/upload/resumable/abc", {{ ["Transfer-Encoding"] = "chunked" }}, ctx) == 411)
assert(run("PUT", "/storage/v1/object/bucket/a.bin", {{ ["Content-Length"] = {{ "10", "999" }} }}, ctx) == 400)
assert(run("PUT", "/storage/v1/object/bucket/a.bin", {{ ["Content-Length"] = "abc" }}, ctx) == 400)
assert(run("PUT", "/storage/v1/object/bucket/a.bin", {{ ["Content-Length"] = "0" }}, ctx) == nil)
assert(run("PUT", "/storage/v1/object/bucket/a.bin", {{ ["Content-Length"] = "10" }}, nil) == 403)
'''
        run_lua(script)


class PushWorkerAndStudioContextCacheTest(unittest.TestCase):
    def test_push_worker_uses_isolated_dict_and_safe_add(self) -> None:
        nginx = NGINX.read_text(encoding="utf-8")
        push = (LUA / "security" / "check_push_worker.lua").read_text(encoding="utf-8")
        self.assertIn("lua_shared_dict push_worker_hmac_nonces 1m;", nginx)
        self.assertIn("ngx.shared.push_worker_hmac_nonces", push)
        self.assertNotIn("ngx.shared.internal_hmac_nonces", push)
        self.assertIn("nonce_cache:safe_add(", push)
        self.assertIn('nonce_err == "no memory"', push)
        self.assertIn("ngx.HTTP_SERVICE_UNAVAILABLE", push)

    def test_studio_context_cache_keys_on_canonical_revision_and_epoch(self) -> None:
        env = dict(os.environ)
        env["SERVER_DOMAIN"] = "https://api.example.test"
        env["STUDIO_GATEWAY_HMAC_SECRET"] = "ab" * 32
        env["STUDIO_CONTEXT_CACHE_TTL_SECONDS"] = "15"
        script = f'''
package.path = "{LUA.as_posix()}/?.lua;{LUA.as_posix()}/?/init.lua;" .. package.path
{minimal_cjson_preload()}
package.preload["security.internal_hmac"] = function()
    return {{ sign_headers = function() return {{ ["X-Internal-Signature"] = "sig" }} end }}
end
package.preload["utils.outbound_tls"] = function()
    return {{ apply_internal = function(_, opts) return opts end }}
end

local fetch_count = 0
local hook_during_fetch = nil
package.preload["resty.http"] = function()
    return {{
        new = function()
            return {{
                set_timeout = function() end,
                request_uri = function()
                    fetch_count = fetch_count + 1
                    if hook_during_fetch then
                        local fn = hook_during_fetch
                        hook_during_fetch = nil
                        fn()
                    end
                    return {{
                        status = 200,
                        body = '{{"ref":"abcdefghijklmnopqrst","technical_name":"demo_proj","anon_key":"anon","project_uuid":"11111111-1111-4111-8111-111111111111","enc_admin_key":"k' .. tostring(fetch_count) .. '","role":"admin"}}',
                    }}
                end,
            }}
        end,
    }}
end

local store = {{}}
local dict = {{}}
function dict:get(k) return store[k] end
function dict:safe_set(k, v) store[k] = v; return true end
function dict:delete(k) store[k] = nil end
function dict:get_keys()
    local out = {{}}
    for k in pairs(store) do out[#out + 1] = k end
    return out
end
function dict:incr(k, value, init)
    local cur = store[k]
    if cur == nil then cur = init or 0 end
    cur = cur + value
    store[k] = cur
    return cur
end

_G.ngx = {{
    HTTP_BAD_REQUEST = 400,
    HTTP_UNAUTHORIZED = 401,
    HTTP_INTERNAL_SERVER_ERROR = 500,
    HTTP_SERVICE_UNAVAILABLE = 503,
    HTTP_FORBIDDEN = 403,
    HTTP_NOT_FOUND = 404,
    ERR = "ERR",
    log = function() end,
    var = {{
        auth_user_id = "user-1",
        auth_user_token = "tok-1",
        authelia_groups = "stale-cookie-group",
    }},
    ctx = {{
        directory_revision = "rev-1",
        canonical_groups = "active,admin",
    }},
    shared = {{ studio_context_cache = dict }},
}}

local sc = require("project_context.studio_context")
local inv = require("cache.studio_context_invalidation")

local c1 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 1 and c1.enc_admin_key == "k1")

ngx.var.authelia_groups = "different-raw-authelia-group"
local c2 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 1 and c2.enc_admin_key == "k1")

ngx.ctx.directory_revision = "rev-2"
local c3 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 2 and c3.enc_admin_key == "k2")

ngx.ctx.canonical_groups = "active"
local c4 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 3 and c4.enc_admin_key == "k3")

ngx.ctx.directory_revision = nil
assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 4)
assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 5)

ngx.ctx.directory_revision = "rev-3"
ngx.ctx.canonical_groups = "active,admin"
hook_during_fetch = function()
    assert(inv.invalidate("abcdefghijklmnopqrst") == 1)
end
local c5 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 6 and c5.enc_admin_key == "k6")

local c6 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 7 and c6.enc_admin_key == "k7")

local c6b = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 7 and c6b.enc_admin_key == "k7")

assert(inv.invalidate("abcdefghijklmnopqrst") == 2)
local c7 = assert(sc.load("abcdefghijklmnopqrst", "admin"))
assert(fetch_count == 8 and c7.enc_admin_key == "k8")
'''
        run_lua(script, env=env)

    def test_invalidation_endpoint_and_python_callers_are_wired(self) -> None:
        nginx = NGINX.read_text(encoding="utf-8")
        self.assertIn('/internal/cache/studio-context/(?<cache_ref>[a-z]{20})', nginx)
        self.assertIn("cache/invalidate_studio_context.lua", nginx)

        cache_py = (API_ROOT / "app" / "service_key_cache.py").read_text(encoding="utf-8")
        self.assertIn("async def invalidate_studio_context_cache(", cache_py)
        self.assertIn("/internal/cache/studio-context/{project_ref}", cache_py)

        members_py = (API_ROOT / "app" / "routers" / "project_members.py").read_text(encoding="utf-8")
        self.assertIn("invalidate_studio_context_cache", members_py)
        self.assertGreaterEqual(members_py.count("_invalidate_context_best_effort(project_ref)"), 2)

        insights_py = (API_ROOT / "app" / "routers" / "project_insights.py").read_text(encoding="utf-8")
        self.assertIn("invalidate_studio_context_cache(project_ref)", insights_py)

        if str(API_ROOT) not in sys.path:
            sys.path.insert(0, str(API_ROOT))
        os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
        os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
        os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
        os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
        from app import service_key_cache

        with mock.patch.object(service_key_cache, "_post_invalidation") as post_mock:
            import asyncio
            asyncio.run(service_key_cache.invalidate_studio_context_cache("abcdefghijklmnopqrst"))
            post_mock.assert_called_once()
            url, body, _label = post_mock.call_args.args
            self.assertTrue(url.endswith("/internal/cache/studio-context/abcdefghijklmnopqrst"))
            self.assertEqual(body, b"{}")


if __name__ == "__main__":
    unittest.main()
