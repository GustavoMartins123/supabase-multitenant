from __future__ import annotations

import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "servidor/traefik/render_dynamic_config.py"
spec = importlib.util.spec_from_file_location("render_dynamic_config", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


class FileProviderRendererTests(unittest.TestCase):
    def test_cli_stages_middlewares_inside_the_dynamic_directory(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = pathlib.Path(temp.name) / "fixture"
        root_env = root / "server.env"
        projects = root / "projects"
        middlewares = root / "middlewares.yml"
        output = root / "dynamic" / "routes.yml"
        projects.mkdir(parents=True, exist_ok=True)
        root_env.write_text(
            "PROJECTS_API_PORT=18000\nACCESS_ADMISSION_SECRET=" + "a" * 64 + "\nACCESS_TRUSTED_PROXY_CIDRS=\n",
            encoding="utf-8",
        )
        middlewares.write_text("http:\n  middlewares: {}\n", encoding="utf-8")
        try:
            arguments = [
                "render_dynamic_config.py",
                "--root-env",
                str(root_env),
                "--projects-dir",
                str(projects),
                "--middlewares-file",
                str(middlewares),
                "--output",
                str(output),
            ]
            with mock.patch("sys.argv", arguments):
                self.assertEqual(0, module.main())

            self.assertEqual(
                middlewares.read_text(encoding="utf-8"),
                (output.parent / "00-middlewares.yml").read_text(encoding="utf-8"),
            )
            self.assertTrue(output.is_file())
        finally:
            output.unlink(missing_ok=True)
            (output.parent / "00-middlewares.yml").unlink(missing_ok=True)
            output.parent.rmdir()
            middlewares.unlink(missing_ok=True)
            root_env.unlink(missing_ok=True)
            projects.rmdir()
            root.rmdir()

    def test_renderer_discovers_valid_projects_and_uses_uuid_scope(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fixture_root = pathlib.Path(temp.name) / "fixture"
        projects = fixture_root / "projects"
        project = projects / "meu_projeto"
        project.mkdir(parents=True, exist_ok=True)
        root_env = fixture_root / "server.env"
        root_env.write_text(
            "PROJECTS_API_PORT=18000\n"
            "PROJECTS_API_ALLOWED_IP_RANGES=127.0.0.1/32,172.50.0.0/16\nACCESS_ADMISSION_SECRET=" + "a" * 64 + "\nACCESS_TRUSTED_PROXY_CIDRS=\n",
            encoding="utf-8",
        )
        (project / ".env").write_text(
            "PROJECT_ID=meu_projeto\n"
            "PROJECT_UUID=11111111-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=abcdefghijklmnopqrst\nAPI_GATEWAY_TOKEN_PROJETO=" + "b" * 64 + "\n",
            encoding="utf-8",
        )
        try:
            result = module.render(root_env, projects)
        finally:
            (project / ".env").unlink()
            project.rmdir()
            projects.rmdir()
            root_env.unlink()
            fixture_root.rmdir()

        self.assertIn("project-meu_projeto:", result)
        self.assertIn("project-meu_projeto-vector-deny:", result)
        deny_router = result.split("    project-meu_projeto-vector-deny:", 1)[1].split("\n  middlewares:\n", 1)[0]
        self.assertIn('rule: "Path(`/abcdefghijklmnopqrst/vector`) || PathPrefix(`/abcdefghijklmnopqrst/vector/`)"', deny_router)
        self.assertIn("priority: 600", deny_router)
        self.assertIn("service: forbidden-service", deny_router)
        self.assertIn('scope: "11111111-2222-3333-4444-555555555555"', result)
        self.assertIn("http://supabase-nginx-meu_projeto:8080", result)
        self.assertIn("project-guard-meu_projeto", result)
        self.assertIn("project-strip-meu_projeto", result)
        self.assertIn("PathPrefix(`/api/projects`)", result)
        self.assertIn("PathPrefix(`/api/jobs`)", result)
        self.assertIn("PathPrefix(`/api/admin`)", result)
        self.assertIn("PathPrefix(`/api/internal/analytics`)", result)
        self.assertIn("PathPrefix(`/config/`)", result)
        api_router = result.split("    projects-api:", 1)[1].split("    client-configuration:", 1)[0]
        self.assertIn("projects-api-allowlist", api_router)
        self.assertIn("api-security-chain", api_router)
        self.assertNotIn('/config', api_router)
        public_router = result.split('    client-configuration:', 1)[1].split('    project-meu_projeto:', 1)[0]
        self.assertIn('service: client-configuration', public_router)
        self.assertNotIn('projects-api', public_router)
        self.assertIn('http://client-configuration:18011', result)
        self.assertNotIn("X-Shared-Token", result)

    def test_renderer_isolates_invalid_and_duplicate_projects(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = pathlib.Path(temp.name) / "fixture"
        projects = root / "projects"
        root_env = root / "server.env"
        middlewares = root / "middlewares.yml"
        output = root / "dynamic" / "routes.yml"
        root.mkdir(parents=True, exist_ok=True)
        root_env.write_text(
            "PROJECTS_API_PORT=18000\n"
            "ACCESS_ADMISSION_SECRET=" + "a" * 64 + "\n"
            "ACCESS_TRUSTED_PROXY_CIDRS=\n",
            encoding="utf-8",
        )
        middlewares.write_text("http:\n  middlewares: {}\n", encoding="utf-8")

        def write_project(name: str, content: str) -> None:
            proj = projects / name
            proj.mkdir(parents=True, exist_ok=True)
            (proj / ".env").write_text(content, encoding="utf-8")

        write_project(
            "healthy_proj",
            "PROJECT_ID=healthy_proj\n"
            "PROJECT_UUID=11111111-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=abcdefghijklmnopqrst\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "b" * 64 + "\n",
        )
        write_project(
            "broken_missing_ref",
            "PROJECT_ID=broken_missing_ref\n"
            "PROJECT_UUID=22222222-2222-3333-4444-555555555555\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "c" * 64 + "\n",
        )
        write_project(
            "broken_dup_key",
            "PROJECT_ID=broken_dup_key\n"
            "PROJECT_UUID=33333333-3333-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=bbbbbbbbbbbbbbbbbbbb\n"
            "PROJECT_PUBLIC_REF=bbbbbbbbbbbbbbbbbbbb\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "d" * 64 + "\n",
        )
        write_project(
            "broken_bad_token",
            "PROJECT_ID=broken_bad_token\n"
            "PROJECT_UUID=44444444-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=cccccccccccccccccccc\n"
            "API_GATEWAY_TOKEN_PROJETO=short\n",
        )
        write_project(
            "collide_one",
            "PROJECT_ID=collide_one\n"
            "PROJECT_UUID=55555555-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=zzzzzzzzzzzzzzzzzzzz\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "e" * 64 + "\n",
        )
        write_project(
            "collide_two",
            "PROJECT_ID=collide_two\n"
            "PROJECT_UUID=66666666-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=zzzzzzzzzzzzzzzzzzzz\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "f" * 64 + "\n",
        )

        import io
        stderr = io.StringIO()
        arguments = [
            "render_dynamic_config.py",
            "--root-env",
            str(root_env),
            "--projects-dir",
            str(projects),
            "--middlewares-file",
            str(middlewares),
            "--output",
            str(output),
        ]
        with mock.patch("sys.argv", arguments), mock.patch("sys.stderr", stderr):
            self.assertEqual(0, module.main())

        rendered = output.read_text(encoding="utf-8")
        self.assertIn("project-healthy_proj:", rendered)
        for skipped in (
            "broken_missing_ref",
            "broken_dup_key",
            "broken_bad_token",
            "collide_one",
            "collide_two",
        ):
            self.assertNotIn(f"project-{skipped}:", rendered)
        self.assertIn("zzzzzzzzzzzzzzzzzzzz", stderr.getvalue())

        root_env.write_text(
            "PROJECTS_API_PORT=18000\n"
            "ACCESS_ADMISSION_SECRET=invalid\n"
            "ACCESS_TRUSTED_PROXY_CIDRS=\n",
            encoding="utf-8",
        )
        with mock.patch("sys.argv", arguments):
            with self.assertRaises(SystemExit):
                module.main()
        self.assertIn("routers: {}", output.read_text(encoding="utf-8"))

    def test_watch_mode_preserves_last_good_routes_on_transient_error_and_recovers(self) -> None:
        import io
        import json

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = pathlib.Path(temp.name) / "fixture"
        projects = root / "projects"
        healthy = projects / "healthy_proj"
        healthy.mkdir(parents=True, exist_ok=True)
        root_env = root / "server.env"
        middlewares = root / "middlewares.yml"
        output = root / "dynamic" / "routes.yml"
        valid_env = (
            "PROJECTS_API_PORT=18000\n"
            "ACCESS_ADMISSION_SECRET=" + "a" * 64 + "\n"
            "ACCESS_TRUSTED_PROXY_CIDRS=\n"
        )
        root_env.write_text(valid_env, encoding="utf-8")
        middlewares.write_text("http:\n  middlewares: {}\n", encoding="utf-8")
        (healthy / ".env").write_text(
            "PROJECT_ID=healthy_proj\n"
            "PROJECT_UUID=11111111-2222-3333-4444-555555555555\n"
            "PROJECT_PUBLIC_REF=abcdefghijklmnopqrst\n"
            "API_GATEWAY_TOKEN_PROJETO=" + "b" * 64 + "\n",
            encoding="utf-8",
        )
        arguments = [
            "render_dynamic_config.py",
            "--watch",
            "--interval",
            "0.5",
            "--root-env",
            str(root_env),
            "--projects-dir",
            str(projects),
            "--middlewares-file",
            str(middlewares),
            "--output",
            str(output),
        ]

        class StopWatch(BaseException):
            pass

        ticks = {"count": 0}
        saved_routes = {}
        saved_middlewares = {}
        original_read_text = pathlib.Path.read_text
        fail_middlewares = {"enabled": False}

        def fake_read_text(path_obj: pathlib.Path, *args, **kwargs):
            if fail_middlewares["enabled"] and path_obj == middlewares:
                raise OSError("temporary unreadable middlewares")
            return original_read_text(path_obj, *args, **kwargs)

        def fake_sleep(_seconds: float) -> None:
            ticks["count"] += 1
            if ticks["count"] == 1:
                saved_routes["v1"] = output.read_text(encoding="utf-8")
                saved_middlewares["v1"] = (output.parent / "00-middlewares.yml").read_text(encoding="utf-8")
                self.assertIn("project-healthy_proj:", saved_routes["v1"])
                root_env.write_text("ACCESS_ADMISSION_SECRET=mid-edit\n", encoding="utf-8")
            elif ticks["count"] == 2:
                self.assertEqual(output.read_text(encoding="utf-8"), saved_routes["v1"])
                self.assertEqual(
                    (output.parent / "00-middlewares.yml").read_text(encoding="utf-8"),
                    saved_middlewares["v1"],
                )
                root_env.write_text(valid_env, encoding="utf-8")
                fail_middlewares["enabled"] = True
            elif ticks["count"] == 3:
                self.assertEqual(output.read_text(encoding="utf-8"), saved_routes["v1"])
                fail_middlewares["enabled"] = False
                second = projects / "second_proj"
                second.mkdir(parents=True, exist_ok=True)
                (second / ".env").write_text(
                    "PROJECT_ID=second_proj\n"
                    "PROJECT_UUID=22222222-2222-3333-4444-555555555555\n"
                    "PROJECT_PUBLIC_REF=bcdefghijklmnopqrstu\n"
                    "API_GATEWAY_TOKEN_PROJETO=" + "c" * 64 + "\n",
                    encoding="utf-8",
                )
            else:
                raise StopWatch()

        stderr = io.StringIO()
        with (
            mock.patch("sys.argv", arguments),
            mock.patch("sys.stderr", stderr),
            mock.patch.object(module.time, "sleep", side_effect=fake_sleep),
            mock.patch.object(pathlib.Path, "read_text", autospec=True, side_effect=fake_read_text),
        ):
            with self.assertRaises(StopWatch):
                module.main()

        recovered = output.read_text(encoding="utf-8")
        self.assertIn("project-healthy_proj:", recovered)
        self.assertIn("project-second_proj:", recovered)
        events = [json.loads(line) for line in stderr.getvalue().splitlines() if line.strip()]
        failed_events = [ev for ev in events if ev["event"] == "route_render_failed"]
        self.assertEqual(len(failed_events), 2)
        self.assertTrue(all(ev["preserved_existing"] for ev in failed_events))
        self.assertTrue(any(ev["event"] == "route_render_recovered" for ev in events))

    def test_watch_mode_leaves_output_absent_when_no_prior_file_exists(self) -> None:
        import io
        import json

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = pathlib.Path(temp.name) / "fixture"
        projects = root / "projects"
        projects.mkdir(parents=True, exist_ok=True)
        root_env = root / "server.env"
        middlewares = root / "middlewares.yml"
        output = root / "dynamic" / "routes.yml"
        root_env.write_text("ACCESS_ADMISSION_SECRET=invalid\n", encoding="utf-8")
        middlewares.write_text("http:\n  middlewares: {}\n", encoding="utf-8")
        arguments = [
            "render_dynamic_config.py",
            "--watch",
            "--root-env",
            str(root_env),
            "--projects-dir",
            str(projects),
            "--middlewares-file",
            str(middlewares),
            "--output",
            str(output),
        ]

        class StopWatch(BaseException):
            pass

        stderr = io.StringIO()
        with (
            mock.patch("sys.argv", arguments),
            mock.patch("sys.stderr", stderr),
            mock.patch.object(module.time, "sleep", side_effect=StopWatch()),
        ):
            with self.assertRaises(StopWatch):
                module.main()

        self.assertFalse(output.exists())
        events = [json.loads(line) for line in stderr.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "route_render_failed")
        self.assertFalse(events[0]["preserved_existing"])


if __name__ == "__main__":
    unittest.main()
