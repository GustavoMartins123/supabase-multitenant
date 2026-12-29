from __future__ import annotations

import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RENDERER_PATH = ROOT / "servidor/traefik/render_dynamic_config.py"
spec = importlib.util.spec_from_file_location("render_dynamic_config", RENDERER_PATH)
renderer = importlib.util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
spec.loader.exec_module(renderer)


class TraefikGuardContractTests(unittest.TestCase):
    def test_local_plugins_replace_legacy_fail2ban_and_external_geoblock(self) -> None:
        static = (ROOT / "servidor/traefik/traefik.yml").read_text(encoding="utf-8")
        dynamic = (ROOT / "servidor/traefik/middlewares.yml").read_text(encoding="utf-8")

        self.assertIn("localPlugins:", static)
        self.assertIn("github.com/GustavoMartins123/supabaseguard", static)
        self.assertIn("github.com/GustavoMartins123/geoblock", static)
        self.assertNotIn("github.com/tomMoulard/fail2ban", static)
        self.assertNotIn("PascalMinder/geoblock", static)
        self.assertNotIn("plugins-storage", (ROOT / "servidor/traefik/docker-compose.yml").read_text(encoding="utf-8"))
        self.assertNotIn("monitoredStatusCodes", dynamic)
        self.assertNotIn("fail2ban-global", dynamic)
        self.assertNotIn("fail2ban-malicious", dynamic)
        self.assertNotIn("maxTrackedClients", dynamic)
        self.assertNotIn("cachesize", dynamic)

    def test_plugin_and_guard_daemon_compose_wiring(self) -> None:
        compose = (ROOT / "servidor/traefik/docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("working_dir: /", compose)
        self.assertIn("./plugins-local:/plugins-local:ro", compose)
        self.assertIn("guard-daemon:", compose)
        self.assertIn("container_name: traefik-guard-daemon", compose)
        self.assertIn("guard-data:/var/lib/guard", compose)
        self.assertIn("guard-sock:/run/guard", compose)
        self.assertIn("guard-data:", compose)
        self.assertIn("guard-sock:", compose)
        self.assertIn("condition: service_healthy", compose)
        self.assertIn("read_only: true", compose)
        self.assertIn('test: ["CMD", "/guardd", "--healthcheck"]', compose)

    def test_project_router_has_uuid_scoped_guard_before_strip_prefix(self) -> None:
        renderer_src = RENDERER_PATH.read_text(encoding="utf-8")
        template = (
            ROOT / "servidor/generateProject/dockercomposetemplate"
        ).read_text(encoding="utf-8")

        self.assertIn('"          profile: project"', renderer_src)
        self.assertIn('f"          scope: {yaml_quote(project_uuid)}"', renderer_src)
        self.assertIn('f"        - project-guard-{project_id}"', renderer_src)
        self.assertIn('f"        - project-strip-{project_id}"', renderer_src)
        self.assertNotIn("maxTrackedClients", renderer_src)
        self.assertNotIn("traefik.enable", template)
        self.assertNotIn("traefik.http.", template)
        self.assertIn("traefik.docker.network=supabase-project-gateways", template)

    def test_renderer_propagates_trusted_proxies_and_daemon_socket_to_middlewares(self) -> None:
        middlewares_src = (ROOT / "servidor/traefik/middlewares.yml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            root_env = root / ".env"
            root_env.write_text(
                "PROJECTS_API_PORT=18000\n"
                "ACCESS_ADMISSION_SECRET=" + "a" * 64 + "\n"
                "ACCESS_TRUSTED_PROXY_CIDRS=10.0.0.0/8,172.50.0.0/16\n"
                "TRAEFIK_GUARD_DAEMON_SOCKET=/run/guard/guard.sock\n"
                "TRAEFIK_GUARD_ALLOWLIST=192.0.2.0/24\n"
                "TRAEFIK_GUARD_SYNC_INTERVAL=250ms\n"
                "TRAEFIK_GUARD_PROGRESSIVE_MULTIPLIER=3\n"
                "TRAEFIK_GUARD_MAX_BAN_TIME=12h\n"
                "TRAEFIK_GUARD_OFFENSE_HISTORY_TTL=48h\n"
                "TRAEFIK_GUARD_IPV6_BAN_PREFIX=64\n",
                encoding="utf-8",
            )
            rendered = renderer.render_middlewares(middlewares_src, root_env)
            self.assertEqual(4, rendered.count("        - websecure\n"))
            geo_block = rendered.split("    geoblock-global:", 1)[1].split("    block-bad-agents:", 1)[0]
            guard_block = rendered.split("    supabase-guard-malicious:", 1)[1].split("    api-security-chain:", 1)[0]
            for block in (geo_block, guard_block):
                self.assertIn('- "10.0.0.0/8"', block)
                self.assertIn('- "172.50.0.0/16"', block)
                self.assertIn('- "192.0.2.0/24"', block)
            self.assertIn('daemonSocket: "/run/guard/guard.sock"', guard_block)
            self.assertIn("progressiveMultiplier: 3", guard_block)
            self.assertIn("ipv6BanPrefix: 64", guard_block)

    def test_project_defaults_are_declared(self) -> None:
        env_example = (ROOT / "servidor/.env.example").read_text(encoding="utf-8")
        self.assertNotIn("TRAEFIK_GUARD_MAX_TRACKED_CLIENTS=", env_example)
        for key in (
            "TRAEFIK_GUARD_PROJECT_MODE",
            "TRAEFIK_GUARD_DAEMON_SOCKET",
            "TRAEFIK_GUARD_SYNC_INTERVAL",
            "TRAEFIK_GUARD_PROGRESSIVE_MULTIPLIER",
            "TRAEFIK_GUARD_MAX_BAN_TIME",
            "TRAEFIK_GUARD_OFFENSE_HISTORY_TTL",
            "TRAEFIK_GUARD_CROSS_ROUTE_PROMOTE_SCOPES",
            "TRAEFIK_GUARD_ALLOWLIST",
            "TRAEFIK_GUARD_IPV6_BAN_PREFIX",
            "TRAEFIK_GUARD_HTTP_LISTEN",
            "TRAEFIK_GUARD_API_TOKEN",
            "TRAEFIK_GUARD_CLEANUP_INTERVAL",
            "TRAEFIK_GUARD_AUTH_THRESHOLD",
            "TRAEFIK_GUARD_AUTH_WINDOW",
            "TRAEFIK_GUARD_AUTH_BAN_TIME",
            "TRAEFIK_GUARD_SCANNER_THRESHOLD",
            "TRAEFIK_GUARD_SCANNER_WINDOW",
            "TRAEFIK_GUARD_SCANNER_BAN_TIME",
        ):
            self.assertIn(f"{key}=", env_example)

    def test_malicious_routers_cover_tls_entrypoint(self) -> None:
        dynamic = (ROOT / "servidor/traefik/middlewares.yml").read_text(encoding="utf-8")
        self.assertEqual(4, dynamic.count("        - websecure\n"))
        self.assertNotIn("tls: {}", dynamic)


if __name__ == "__main__":
    unittest.main()
