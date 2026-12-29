from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
LUA = ROOT / "studio" / "nginx" / "lua"


class StudioSlugContextContractTest(unittest.TestCase):
    def test_flutter_opens_the_real_project_path_without_setting_a_cookie(self) -> None:
        project_list = (ROOT / "studio/seletor_de_projetos/lib/project_list_page.dart").read_text(
            encoding="utf-8"
        )
        admin = (ROOT / "studio/seletor_de_projetos/lib/user_projects_admin_screen.dart").read_text(
            encoding="utf-8"
        )
        settings = (
            ROOT
            / "studio/seletor_de_projetos/lib/widgets/project_settings/env_settings_section.dart"
        ).read_text(encoding="utf-8")

        for source in (project_list, admin):
            self.assertRegex(source, r"/project/\$(?:ref|refKey)")
            self.assertNotIn("/project/default", source)
            self.assertNotIn("/set-project", source)
        self.assertNotIn("/set-project", settings)

    def test_slug_resolver_accepts_only_explicit_path_or_tab_header(self) -> None:
        resolver = (LUA / "project_context/project_ref_resolver.lua").read_text(
            encoding="utf-8"
        )
        self.assertIn('"^/project/([^/]+)"', resolver)
        self.assertIn('"^/api/platform/projects/([^/]+)"', resolver)
        self.assertIn("ngx.var.request_uri", resolver)
        self.assertIn("ngx.var.http_x_studio_project_ref", resolver)
        self.assertIn('return nil, "project_ref_mismatch"', resolver)
        self.assertIn('return nil, "project_ref_missing"', resolver)
        self.assertNotIn("http_referer", resolver)
        self.assertNotIn("cookie_supabase_project", resolver)
        self.assertNotIn("resolve_cookie", resolver)
        self.assertNotIn('return "default"', resolver)

    def test_internal_context_authorizes_membership_and_never_returns_service_role(self) -> None:
        internal = (API_ROOT / "app/routers/internal.py").read_text(encoding="utf-8")
        start = internal.index("async def get_studio_project_context(")
        end = internal.index('@router.get("/api/projects/internal/enc-key/', start)
        endpoint = internal[start:end]

        self.assertIn("resolve_authenticated_user(request, pool)", endpoint)
        self.assertIn("ensure_project_member_access(", endpoint)
        self.assertIn('column="anon_key"', endpoint)
        self.assertIn('"tenant_uuid"', endpoint)
        self.assertIn('"file_size_limit"', endpoint)
        self.assertNotIn("service_role", endpoint)

    def test_service_role_is_loaded_only_after_the_membership_gate(self) -> None:
        self.assertFalse((LUA / "security" / "inject_service_key_apikey.lua").exists())
        for name in (
            "inject_service_key.lua",
            "inject_service_key_storage.lua",
            "inject_service_key_graphql.lua",
        ):
            with self.subTest(name=name):
                source = (LUA / "security" / name).read_text(encoding="utf-8")
                self.assertLess(
                    source.index('require("security.project_access").enforce'),
                    source.index('require("security.studio_administrative_key")'),
                )
                gate = (
                    "enforce_storage()"
                    if name == "inject_service_key_storage.lua"
                    else "enforce_studio()"
                )
                self.assertIn(gate, source)
                self.assertIn(".load(context)", source)
                self.assertNotIn("project_ref = context.ref", source)

    def test_access_gate_captures_context_once_without_repair_fallbacks(self) -> None:
        gate = (LUA / "security/project_access.lua").read_text(encoding="utf-8")
        request_context = (LUA / "project_context/request_context.lua").read_text(
            encoding="utf-8"
        )

        self.assertIn("request_context.capture(expected_ref)", gate)
        self.assertIn("ngx.ctx.studio_request_project_ref", request_context)
        self.assertIn("local ref, resolve_err, source = resolver.resolve()", request_context)
        self.assertIn("ngx.var.project_ref = ref", request_context)
        self.assertIn('ngx.var.server_path = server_domain .. "/" .. ref', request_context)
        self.assertIn('ngx.req.set_header("X-Project-Ref", ref)', request_context)
        self.assertIn('ngx.req.clear_header("X-Studio-Project-Ref")', request_context)
        self.assertNotIn("Referer", request_context)
        self.assertNotIn("cookie", request_context.lower())

    def test_browser_compatibility_responses_expose_only_the_anon_key(self) -> None:
        response = (LUA / "studio_compat/project_context_response.lua").read_text(
            encoding="utf-8"
        )
        self.assertIn("context.anon_key", response)
        self.assertIn('jwt_secret = ""', response)
        self.assertIn('serviceApiKey = ""', response)
        self.assertIn('tostring(version or "") ~= "2"', response)
        self.assertIn("projects = array({ project_summary() })", response)
        self.assertIn("pagination = {", response)
        self.assertNotIn("context.service_role", response)

    def test_ai_and_s3_require_an_explicit_project_ref(self) -> None:
        assistant_auth = (LUA / "assistant/authenticate.lua").read_text(encoding="utf-8")
        upload_guard = (LUA / "security/upload_route_guard.lua").read_text(encoding="utf-8")
        studio_patch = (ROOT / "studio/studio-slug/studio-project-context.patch").read_text(
            encoding="utf-8"
        )

        self.assertIn("decoded.projectRef", assistant_auth)
        self.assertIn("project_access", assistant_auth)
        self.assertIn("enforce(requested_ref)", assistant_auth)
        self.assertNotIn('/api/get-s3-keys', upload_guard)
        self.assertIn('/api/projects/${encodeURIComponent(projectRef)}/storage/s3-keys', studio_patch)

    def test_ai_chat_history_is_namespaced_and_does_not_use_a_global_cookie(self) -> None:
        store = (ROOT / "studio/assistant/store.mjs").read_text(encoding="utf-8")
        nginx = (ROOT / "studio/nginx/nginx.conf").read_text(encoding="utf-8")

        self.assertIn("WHERE user_id=? AND project_id=?", store)
        self.assertIn("aad(scope, 'chat-state')", store)
        self.assertNotIn("cookie_ai_chat_session", store)
        self.assertIn("ai_chat_session=; Path=/; HttpOnly; Secure;", nginx)

    def test_custom_studio_build_is_pinned_and_patch_checked(self) -> None:
        env = (ROOT / "studio/.env.example").read_text(encoding="utf-8")
        compose = (ROOT / "studio/docker-compose.yml").read_text(encoding="utf-8")
        nginx = (ROOT / "studio/nginx/nginx.conf").read_text(encoding="utf-8")
        gateway_dockerfile = (ROOT / "studio/Dockerfile").read_text(encoding="utf-8")
        studio_dockerfile = (ROOT / "studio/studio-slug/Dockerfile").read_text(
            encoding="utf-8"
        )
        studio_patch = (ROOT / "studio/studio-slug/studio-project-context.patch").read_text(
            encoding="utf-8"
        )

        full_sha = "20290c71bdc48bef1720bfe7d292f3b9e6154f7d"
        self.assertNotIn("SUPABASE_STUDIO_COMMIT", env)
        self.assertNotIn("SUPABASE_STUDIO_REPOSITORY", env)
        self.assertIn(full_sha, studio_dockerfile)
        self.assertIn("git -C /src apply --check", studio_dockerfile)
        maintenance = (ROOT / "studio/docker-compose.maintenance.yml").read_text(encoding="utf-8")
        self.assertIn("context: ./studio-slug", maintenance)
        self.assertNotIn("context: ./studio-slug", compose)
        self.assertIn("ghcr.io/gustavomartins123/multitenant-studio:", compose)
        self.assertIn("studio_compat/project_context_response.lua", nginx)
        self.assertIn("X-Studio-Project-Ref", studio_patch)
        self.assertIn(
            "+        const response = await fetchHandler(url as RequestInfo, init)",
            studio_patch,
        )
        self.assertIn(
            "+        const response = await fetchHandler(aiEndpoint, {",
            studio_patch,
        )
        self.assertNotIn("STUDIO_PROJECT_CONTEXT_MODE", env)
        self.assertIn("COPY nginx/lua/ /usr/local/openresty/lualib/", gateway_dockerfile)
        self.assertIn(
            "+  return safeSql`select pg_database_size(current_database())::bigint as db_size;`",
            studio_patch,
        )
        # v21: enable Vector Buckets natively off-platform (no CLI mode hack),
        # hide CLI-only config.toml/staging hints, and share the wrappers >= 0.5.7
        # IMPORT FOREIGN SCHEMA syntax between first exposure and table creation.
        self.assertIn(
            "+  const isVectorBucketsEnabled = !isPlatform || !!data?.features.vectorBuckets?.enabled",
            studio_patch,
        )
        self.assertIn(
            "+  const showVectors = (isPlatform && storageVectors) || !isPlatform",
            studio_patch,
        )
        self.assertIn(
            "+    isPlatform && isStagingLocal && !!project && project?.region !== 'us-east-1'",
            studio_patch,
        )
        self.assertIn(
            "diff --git a/apps/studio/components/interfaces/Storage/VectorBuckets/s3VectorsImportForeignSchema.ts",
            studio_patch,
        )
        self.assertIn(
            "+          ...getS3VectorsImportForeignSchemaParams({",
            studio_patch,
        )
        self.assertIn(
            "-  if (isCli) return <VectorBucketsLocalDisabledState />",
            studio_patch,
        )
        deps_patch = (ROOT / "studio/studio-slug/studio-security-deps.patch").read_text(encoding="utf-8")
        self.assertIn("+  outputFileTracingIncludes: {", deps_patch)
        self.assertIn("libpg-query/wasm/libpg-query.wasm", deps_patch)

    def test_installation_and_maintenance_share_the_published_image(self) -> None:
        import yaml

        runtime = yaml.safe_load((ROOT / "studio/docker-compose.yml").read_text(encoding="utf-8"))
        maintenance = yaml.safe_load((ROOT / "studio/docker-compose.maintenance.yml").read_text(encoding="utf-8"))
        service = runtime["services"]["studio"]
        self.assertNotIn("build", service)
        self.assertEqual(service["pull_policy"], "missing")
        self.assertEqual(service["image"], maintenance["services"]["studio"]["image"])
        self.assertTrue(service["image"].endswith(":20290c7-context-v21"))
        self.assertEqual(maintenance["services"]["studio"]["build"]["context"], "./studio-slug")
        self.assertEqual(set(maintenance["services"]), {"studio"})

    def test_nginx_gates_dynamic_routes_before_generic_fallbacks(self) -> None:
        nginx = (ROOT / "studio/nginx/nginx.conf").read_text(encoding="utf-8")

        detail = nginx.index(
            'location ~ "^/api/platform/projects/[a-z]{20}/?$"'
        )
        generic_platform = nginx.index("location ~* ^/api/platform/projects/ {")
        api_keys = nginx.index(
            'location ~ "^/api/v1/projects/[a-z]{20}/api-keys'
        )
        generic_v1 = nginx.index("location ~ ^/api/v1/projects/ {")
        self.assertLess(detail, generic_platform)
        self.assertLess(api_keys, generic_v1)

        run_lints_start = nginx.index("/run-lints$")
        run_lints_end = nginx.index("}", run_lints_start)
        run_lints = nginx[run_lints_start:run_lints_end]
        self.assertIn("studio_project_access.lua", run_lints)
        self.assertIn("return_empty_json.lua", run_lints)

        mcp_start = nginx.index("location = /api/mcp")
        mcp_end = nginx.index("}", mcp_start)
        mcp = nginx[mcp_start:mcp_end]
        self.assertIn("studio_project_access.lua", mcp)
        self.assertIn("mcp_disabled.lua", mcp)

        project_start = nginx.index('location ~ "^/project/[a-z]{20}')
        project_end = nginx.index("\n        }", project_start)
        project_route = nginx[project_start:project_end]
        self.assertIn("studio_project_access.lua", project_route)
        self.assertNotIn("set_by_lua", project_route)

    def test_privileged_routes_fail_closed_without_a_project_ref_or_service_key(self) -> None:
        for relative in (
            "proxy_rewrites/auth.lua",
            "security/inject_service_key.lua",
            "security/inject_service_key_storage.lua",
            "security/inject_service_key_graphql.lua",
            "security/pg_meta_access.lua",
        ):
            with self.subTest(relative=relative):
                source = (LUA / relative).read_text(encoding="utf-8")
                gate = source.index('require("security.project_access").enforce')
                key = source.index('require("security.studio_administrative_key")' if relative in {
                    "security/inject_service_key.lua", "security/inject_service_key_storage.lua", "security/inject_service_key_graphql.lua"
                } else 'require("security.get_service_key")')
                unavailable = source.index("project_service_unavailable")
                self.assertLess(gate, key)
                self.assertLess(key, unavailable)


class StorageMemberAccessTest(unittest.TestCase):
    def test_storage_context_cannot_be_reused_for_administrator_access(self) -> None:
        runtime = shutil.which("lua5.1") or shutil.which("lua")
        if runtime is None:
            self.skipTest("runtime Lua nao esta instalado")
        script = r"""
local root = arg[1]
package.path = root .. "/?.lua;" .. package.path
package.preload["cjson.safe"] = function()
    return {encode = function() return "{}" end}
end
package.preload["project_context.request_context"] = function()
    return {capture = function() return "abcdefghijklmnopqrst" end}
end
package.preload["project_context.user_context_headers"] = function()
    return {apply = function() end}
end
local calls = {}
package.preload["project_context.studio_context"] = function()
    return {load = function(ref, mode)
        calls[#calls + 1] = mode
        if mode == "storage" or mode == "studio" then
            return {ref = ref, role = "member", enc_admin_key = "encrypted"}
        end
        return nil, "Project access denied", 403
    end}
end
ngx = {
    ctx = {}, var = {authelia_email = "member@example.test"}, header = {},
    say = function() end, exit = function() end,
}
local access = require("security.project_access")
local storage = access.enforce_storage()
assert(storage.role == "member")
assert(storage.enc_admin_key == "encrypted")
assert(access.enforce_storage() == storage)
assert(#calls == 1)
local studio = access.enforce_studio()
assert(studio.role == "member")
assert(studio.enc_admin_key == "encrypted")
assert(access.enforce_studio() == studio)
assert(#calls == 2 and calls[2] == "studio")
assert(access.enforce_admin() == nil)
assert(ngx.status == 403)
assert(#calls == 3 and calls[3] == true)
assert(access.enforce() == studio)
"""
        subprocess.run([runtime, "-", str(LUA)], input=script, text=True, check=True)


class ProjectFileSizeLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(API_ROOT))
        from app.project_settings import get_project_file_size_limit

        cls.get_limit = staticmethod(get_project_file_size_limit)

    def test_limit_is_read_server_side_and_missing_config_fails_closed(self) -> None:
        from fastapi import HTTPException

        root = pathlib.Path("/projects")
        with mock.patch(
            "app.project_settings.dotenv_values",
            return_value={"FILE_SIZE_LIMIT": "123456"},
        ) as dotenv_values:
            self.assertEqual(
                self.get_limit("alpha", projects_root=root),
                "123456",
            )
            dotenv_values.assert_called_once_with(root / "alpha" / ".env")

        with mock.patch(
            "app.project_settings.dotenv_values",
            side_effect=OSError("missing"),
        ):
            with self.assertRaises(HTTPException) as context:
                self.get_limit("missing", projects_root=root)
            self.assertEqual(context.exception.status_code, 409)

        with mock.patch(
            "app.project_settings.dotenv_values",
            return_value={"FILE_SIZE_LIMIT": "invalid"},
        ):
            with self.assertRaises(HTTPException) as context:
                self.get_limit("invalid", projects_root=root)
            self.assertEqual(context.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
