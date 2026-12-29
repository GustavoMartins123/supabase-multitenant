from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
HELPER = ROOT / "servidor" / "generateProject" / "lib" / "platform_capacity.sh"

COMPOSE_FILES = {
    "servidor": ROOT / "servidor" / "docker-compose.yml",
    "api": ROOT / "servidor" / "docker-compose-api.yml",
    "traefik": ROOT / "servidor" / "traefik" / "docker-compose.yml",
    "studio": ROOT / "studio" / "docker-compose.yml",
    "project": ROOT / "servidor" / "generateProject" / "dockercomposetemplate",
}


def load_yaml(path: pathlib.Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def parse_mib(raw: str | int) -> int:
    text = str(raw).strip().lower()
    if text.endswith("m"):
        return int(text[:-1])
    if text.endswith("g"):
        return int(text[:-1]) * 1024
    raise AssertionError(f"unexpected memory format: {raw}")


def to_posix_path(path: pathlib.Path) -> str:
    if sys.platform != "win32":
        return str(path)
    raw = str(path.resolve())
    drive, rest = raw[0].lower(), raw[2:].replace("\\", "/")
    return f"/mnt/{drive}{rest}"


def run_bash(script: str) -> str:
    if sys.platform == "win32":
        wsl = shutil.which("wsl")
        if not wsl:
            raise AssertionError("wsl is required on Windows to run platform_capacity.sh")
        cmd = [wsl, "bash", "-c", script]
    else:
        bash = shutil.which("bash") or "bash"
        cmd = [bash, "-c", script]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def run_posix_sh(script: str) -> str:
    if sys.platform == "win32":
        wsl = shutil.which("wsl")
        if not wsl:
            raise AssertionError("wsl is required on Windows to run POSIX sh scripts")
        cmd = [wsl, "sh", "-eu", "-c", script]
    else:
        sh = shutil.which("sh") or "/bin/sh"
        cmd = [sh, "-eu", "-c", script]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def extract_dynamic_redis_maxmemory_fn(text: str) -> str:
    match = re.search(r"(?ms)^detect_maxmemory_mib\(\)\s*\{.*?^\}", text)
    if match is None:
        raise AssertionError("detect_maxmemory_mib() missing from dynamic Redis startup script")
    return match.group(0)


def assert_printf_binds_maxmemory_var(test: unittest.TestCase, text: str) -> None:
    test.assertRegex(text, r'(?m)^maxmemory_mib="\$\(detect_maxmemory_mib\)"$')
    printf_match = re.search(r"(?m)^printf\s+'([^']+)'\s+(.*?)\s*>\s*/tmp/traffic\.conf$", text)
    test.assertIsNotNone(printf_match, "traffic.conf printf invocation missing")
    fmt, raw_args = printf_match.groups()
    args = re.findall(r'"[^"]+"|\S+', raw_args)
    specs = list(re.finditer(r"%[sd]", fmt))
    test.assertEqual(len(specs), len(args), "printf format specifiers and arguments mismatch")
    maxmemory_match = re.search(r"maxmemory %smb\\n", fmt)
    test.assertIsNotNone(maxmemory_match, "maxmemory %smb directive missing from traffic.conf")
    spec_index = next(
        idx for idx, spec in enumerate(specs) if spec.start() == maxmemory_match.start() + len("maxmemory ")
    )
    test.assertEqual(args[spec_index], '"$maxmemory_mib"')


class AntiOomComposeContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.composes = {name: load_yaml(path) for name, path in COMPOSE_FILES.items()}

    def test_no_zero_swap_traps_or_hard_cpu_quotas_in_base_composes(self) -> None:
        for name, data in self.composes.items():
            for svc, spec in (data.get("services") or {}).items():
                with self.subTest(compose=name, service=svc):
                    self.assertNotIn("cpus", spec)
                    if "mem_limit" in spec:
                        self.assertIn("memswap_limit", spec)
                        if name == "api" and svc == "traffic-redis":
                            self.assertEqual(
                                parse_mib(spec["memswap_limit"]),
                                parse_mib(spec["mem_limit"]),
                            )
                        else:
                            self.assertGreater(
                                parse_mib(spec["memswap_limit"]),
                                parse_mib(spec["mem_limit"]),
                            )

    def test_redis_services_have_cow_headroom_and_swap(self) -> None:
        traffic_redis = self.composes["api"]["services"]["traffic-redis"]
        redis_sessions = self.composes["studio"]["services"]["redis-sessions"]
        for name, spec, start_script in (
            ("traffic-redis", traffic_redis, ROOT / "servidor/traffic-redis/start.sh"),
            ("redis-sessions", redis_sessions, ROOT / "studio/redis/start-sessions.sh"),
        ):
            with self.subTest(service=name):
                text = start_script.read_text(encoding="utf-8")
                mem_mib = parse_mib(spec["mem_limit"])
                swap_mib = parse_mib(spec["memswap_limit"])
                if name == "traffic-redis":
                    self.assertEqual(swap_mib, mem_mib)
                else:
                    self.assertGreaterEqual(swap_mib, mem_mib * 2)
                match = re.search(r"maxmemory\s+(\d+)mb", text)
                if match is not None:
                    maxmemory_mib = int(match.group(1))
                    self.assertGreater(maxmemory_mib, 0)
                    self.assertGreaterEqual(mem_mib, maxmemory_mib * 2)
                    continue

                assert_printf_binds_maxmemory_var(self, text)
                env_override = (spec.get("environment") or {}).get("TRAFFIC_REDIS_MAXMEMORY_MIB")
                if env_override is not None:
                    self.fail(f"{name} unexpectedly hardcodes TRAFFIC_REDIS_MAXMEMORY_MIB={env_override}")
                fn_source = extract_dynamic_redis_maxmemory_fn(text)
                for path in (
                    "/sys/fs/cgroup/memory.max",
                    "/sys/fs/cgroup/memory/memory.limit_in_bytes",
                    "/proc/meminfo",
                ):
                    self.assertIn(path, fn_source)

                with tempfile.TemporaryDirectory() as tmp:
                    tmpdir = pathlib.Path(tmp)
                    v2_max = tmpdir / "memory.max"
                    v1_limit = tmpdir / "memory.limit_in_bytes"
                    meminfo = tmpdir / "meminfo"
                    patched_fn = (
                        fn_source.replace("/sys/fs/cgroup/memory.max", to_posix_path(v2_max))
                        .replace("/sys/fs/cgroup/memory/memory.limit_in_bytes", to_posix_path(v1_limit))
                        .replace("/proc/meminfo", to_posix_path(meminfo))
                    )
                    host_mib = max(mem_mib * 8, 16384)
                    meminfo.write_text(f"MemTotal: {host_mib * 1024} kB\n", encoding="utf-8")
                    for limit_mib in sorted({256, 512, mem_mib, 1024, 4096}):
                        v2_max.write_text(f"{limit_mib * 1048576}\n", encoding="utf-8")
                        if v1_limit.exists():
                            v1_limit.unlink()
                        actual = int(
                            run_posix_sh(f"unset TRAFFIC_REDIS_MAXMEMORY_MIB\n{patched_fn}\ndetect_maxmemory_mib").strip()
                        )
                        self.assertGreater(actual, 0)
                        self.assertGreaterEqual(limit_mib, actual * 2)

                    v2_max.unlink()
                    v1_limit.write_text(f"{mem_mib * 1048576}\n", encoding="utf-8")
                    v1_actual = int(
                        run_posix_sh(f"unset TRAFFIC_REDIS_MAXMEMORY_MIB\n{patched_fn}\ndetect_maxmemory_mib").strip()
                    )
                    self.assertGreater(v1_actual, 0)
                    self.assertGreaterEqual(mem_mib, v1_actual * 2)

                    v1_limit.unlink()
                    v2_max.write_text("max\n", encoding="utf-8")
                    meminfo.write_text(f"MemTotal: {mem_mib * 1024} kB\n", encoding="utf-8")
                    fallback_actual = int(
                        run_posix_sh(f"unset TRAFFIC_REDIS_MAXMEMORY_MIB\n{patched_fn}\ndetect_maxmemory_mib").strip()
                    )
                    self.assertGreater(fallback_actual, 0)
                    self.assertGreaterEqual(mem_mib, fallback_actual * 2)

    def test_critical_and_proxy_services_drop_tiny_base_caps(self) -> None:
        self.assertNotIn("mem_limit", self.composes["api"]["services"]["client-configuration"])
        self.assertNotIn("mem_limit", self.composes["servidor"]["services"]["storage-vector-proxy"])

    def test_oom_score_adj_hierarchy_matches_blast_radius(self) -> None:
        expected = {
            ("servidor", "db"): -900,
            ("servidor", "supavisor"): -700,
            ("api", "traffic-redis"): -700,
            ("studio", "redis-sessions"): -700,
            ("traefik", "traefik"): -500,
            ("traefik", "guard-daemon"): -300,
            ("api", "key-authorizer"): -500,
            ("api", "client-configuration"): -500,
            ("studio", "nginx"): -500,
            ("studio", "authelia"): -500,
            ("api", "projects-api"): 0,
            ("servidor", "storage"): 0,
            ("servidor", "storage-data-plane"): 0,
            ("servidor", "storage-vector-proxy"): 0,
            ("servidor", "realtime"): 0,
            ("api", "postgres-meta-global"): 0,
            ("api", "template-service"): 0,
            ("studio", "studio"): 0,
            ("traefik", "geoip-api"): 0,
            ("traefik", "traefik-config-watcher"): 0,
            ("traefik", "deny-service"): 0,
            ("project", "nginx"): 300,
            ("project", "auth"): 300,
            ("project", "rest"): 300,
            ("servidor", "functions"): 500,
            ("api", "edge-bundler"): 500,
            ("servidor", "imgproxy"): 500,
            ("studio", "studio-assistant"): 500,
            ("servidor", "vector"): 800,
            ("servidor", "analytics"): 800,
        }
        for (compose_name, svc), score in expected.items():
            with self.subTest(compose=compose_name, service=svc):
                self.assertEqual(
                    self.composes[compose_name]["services"][svc].get("oom_score_adj"),
                    score,
                )

        db_env = self.composes["servidor"]["services"]["db"]["environment"]
        self.assertEqual(db_env.get("PG_OOM_ADJUST_FILE"), "/proc/self/oom_score_adj")
        self.assertEqual(str(db_env.get("PG_OOM_ADJUST_VALUE")), "0")

    def test_runtime_memory_flags_in_base_composes_and_env_example(self) -> None:
        rest_env = self.composes["project"]["services"]["rest"]["environment"]
        ghc_rts = rest_env["GHCRTS"]
        self.assertIn("-Fd1", ghc_rts)
        self.assertIn("-A16m", ghc_rts)
        self.assertIn("-c", ghc_rts)
        self.assertNotIn("-M", ghc_rts)

        auth_env = self.composes["project"]["services"]["auth"]["environment"]
        self.assertIn("GOMEMLIMIT", auth_env)

        env_example = (ROOT / "servidor" / ".env.example").read_text(encoding="utf-8")
        for key in ("REALTIME_ERL_AFLAGS", "POOLER_ERL_AFLAGS", "ANALYTICS_ERL_AFLAGS"):
            match = re.search(rf'(?m)^{key}="([^"]+)"$', env_example)
            self.assertIsNotNone(match, key)
            for token in ("-proto_dist inet_tcp", "+MBas aobf", "+MBlmbcs 512", "+sbwt none"):
                self.assertIn(token, match.group(1), key)

        analytics_env = self.composes["servidor"]["services"]["analytics"]["environment"]
        self.assertIn("ANALYTICS_ERL_AFLAGS", analytics_env["ERL_AFLAGS"])

        for compose_name, svc in (
            ("servidor", "storage"),
            ("servidor", "imgproxy"),
            ("studio", "studio"),
            ("studio", "studio-assistant"),
        ):
            env = self.composes[compose_name]["services"][svc]["environment"]
            self.assertEqual(str(env.get("MALLOC_ARENA_MAX")), "2", f"{compose_name}:{svc}")

        imgproxy_env = self.composes["servidor"]["services"]["imgproxy"]["environment"]
        self.assertIn("IMGPROXY_WORKERS", imgproxy_env)
        self.assertIn("IMGPROXY_MAX_SRC_RESOLUTION", imgproxy_env)

        self.assertIn(
            "--require /etc/storage/imgproxy-signer.cjs",
            self.composes["servidor"]["services"]["storage"]["environment"]["NODE_OPTIONS"],
        )
        self.assertIn(
            "--require=/usr/local/lib/studio-logflare-hmac.cjs",
            self.composes["studio"]["services"]["studio"]["environment"]["NODE_OPTIONS"],
        )

    def test_vector_logflare_sinks_drop_newest_on_memory_buffer_full(self) -> None:
        vector_cfg = load_yaml(ROOT / "servidor" / "volumes" / "logs" / "vector.yml")
        sinks = vector_cfg.get("sinks") or {}
        logflare_sinks = {name: spec for name, spec in sinks.items() if name.startswith("logflare_")}
        self.assertEqual(len(logflare_sinks), 7)
        for name, spec in logflare_sinks.items():
            with self.subTest(sink=name):
                self.assertEqual(spec.get("type"), "http")
                self.assertEqual(
                    spec.get("buffer"),
                    {"type": "memory", "when_full": "drop_newest"},
                )

    def test_rendered_capacity_overrides_emit_derived_runtime_memory_controls(self) -> None:
        helper_posix = to_posix_path(HELPER)
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = pathlib.Path(tmp)
            env_path = tmpdir / ".env"
            env_path.write_text(
                "PLATFORM_RESERVE_PERCENT=25\n"
                "PLATFORM_HOST_MEMORY=16g\n"
                "PLATFORM_HOST_CPUS=16\n"
                "PLATFORM_POSTGRES_SHARE_PERCENT=auto\n"
                "PLATFORM_WORK_MEM_NODES=2\n"
                "PLATFORM_HOST_DISK=500g\n"
                "PLATFORM_PROJECT_REFERENCE_MEMORY=1g\n"
                "PLATFORM_PROJECT_REFERENCE_CPUS=2.00\n",
                encoding="utf-8",
                newline="\n",
            )
            env_posix = to_posix_path(env_path)
            rendered = {}
            for target in ("servidor", "api", "studio", "traefik"):
                out = tmpdir / f"{target}.yml"
                out_posix = to_posix_path(out)
                run_bash(
                    f'source "{helper_posix}"; '
                    f'PLATFORM_SERVICE_CONTAINER=(); '
                    f'platform_render_compose_override "{env_posix}" {target} "{out_posix}"'
                )
                rendered[target] = load_yaml(out)["services"]

        for svc, expected_sched in (("analytics", 4), ("realtime", 8), ("supavisor", 8)):
            aflags = rendered["servidor"][svc]["environment"]["ERL_AFLAGS"]
            self.assertIn("+MBas aobf +MBlmbcs 512 +sbwt none", aflags, svc)
            self.assertIn(f"+S {expected_sched}:{expected_sched}", aflags, svc)

        for target, svc, ratio in (
            ("traefik", "traefik", 80),
            ("studio", "authelia", 80),
            ("servidor", "imgproxy", 45),
        ):
            spec = rendered[target][svc]
            mem = parse_mib(spec["mem_limit"])
            self.assertEqual(spec["environment"]["GOMEMLIMIT"], f"{mem * ratio // 100}MiB", svc)

        img_env = rendered["servidor"]["imgproxy"]["environment"]
        self.assertEqual(int(img_env["IMGPROXY_WORKERS"]), 4)
        self.assertGreaterEqual(int(img_env["IMGPROXY_MAX_SRC_RESOLUTION"]), 16)

        storage_spec = rendered["servidor"]["storage"]
        storage_opts = storage_spec["environment"]["NODE_OPTIONS"]
        self.assertIn("--require /etc/storage/imgproxy-signer.cjs", storage_opts)
        self.assertIn(
            f"--max-old-space-size={parse_mib(storage_spec['mem_limit']) * 70 // 100}",
            storage_opts,
        )

        studio_spec = rendered["studio"]["studio"]
        studio_opts = studio_spec["environment"]["NODE_OPTIONS"]
        self.assertIn("--require=/usr/local/lib/studio-logflare-hmac.cjs", studio_opts)
        self.assertIn(
            f"--max-old-space-size={parse_mib(studio_spec['mem_limit']) * 70 // 100}",
            studio_opts,
        )

        assistant_spec = rendered["studio"]["studio-assistant"]
        self.assertIn(
            f"--max-old-space-size={parse_mib(assistant_spec['mem_limit']) * 70 // 100}",
            assistant_spec["environment"]["NODE_OPTIONS"],
        )


if __name__ == "__main__":
    unittest.main()
