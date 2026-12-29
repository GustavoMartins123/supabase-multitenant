from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


if sys.platform == "win32":
    raise unittest.SkipTest("requires POSIX bash (Linux-only)")


ROOT = pathlib.Path(__file__).resolve().parents[2]
HELPER = ROOT / "servidor" / "generateProject" / "lib" / "platform_capacity.sh"
ENV_EXAMPLE = ROOT / "servidor" / ".env.example"
START = ROOT / "start.sh"

BASE_ENV = (
    "PLATFORM_RESERVE_PERCENT=20\n"
    "PLATFORM_HOST_MEMORY=32g\n"
    "PLATFORM_HOST_CPUS=32\n"
    "PLATFORM_POSTGRES_SHARE_PERCENT=50\n"
    "PLATFORM_WORK_MEM_NODES=2\n"
    "PLATFORM_HOST_DISK=500g\n"
    "PLATFORM_CPU_OVERSUBSCRIBE_MAX=300\n"
    "PLATFORM_PROJECT_REFERENCE_MEMORY=1g\n"
    "PLATFORM_PROJECT_REFERENCE_CPUS=2.00\n"
)


def compute(env_text: str) -> dict[str, str]:
    bash = shutil.which("bash") or "bash"
    with tempfile.TemporaryDirectory() as tmp:
        root_env = pathlib.Path(tmp) / ".env"
        root_env.write_text(env_text, encoding="utf-8")
        result = subprocess.run(
            [
                bash,
                "-c",
                f'source "{HELPER}"; PLATFORM_SERVICE_CONTAINER=(); '
                f'platform_compute_capacity "{root_env}" '
                "&& set | grep '^PLATFORM_CAP_'",
            ],
            capture_output=True,
            text=True,
        )
    if result.returncode != 0:
        raise AssertionError(result.stderr.strip() or "calculador falhou")
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            values[key] = value.strip().strip("'")
    return values


class ReserveContract(unittest.TestCase):
    def test_reserve_is_never_allocated(self) -> None:
        values = compute(BASE_ENV)
        host = int(values["PLATFORM_CAP_HOST_MIB"])
        reserved = int(values["PLATFORM_CAP_RESERVED_MIB"])
        allocatable = int(values["PLATFORM_CAP_ALLOCATABLE_MIB"])
        self.assertEqual(host, 32 * 1024)
        self.assertEqual(reserved, host * 20 // 100)
        self.assertEqual(allocatable, host - reserved)

    def test_allocation_never_exceeds_the_allocatable(self) -> None:
        for reserve in (10, 20, 35, 50):
            env = BASE_ENV.replace(
                "PLATFORM_RESERVE_PERCENT=20",
                f"PLATFORM_RESERVE_PERCENT={reserve}",
            ).replace("PLATFORM_HOST_CPUS=32", "PLATFORM_HOST_CPUS=64")
            values = compute(env)
            with self.subTest(reserve=reserve):
                total = (
                    int(values["PLATFORM_CAP_SHARED_TOTAL_MIB"])
                    + int(values["PLATFORM_CAP_POSTGRES_MIB"])
                    + int(values["PLATFORM_CAP_PROJECTS"])
                    * int(values["PLATFORM_CAP_PROJECT_MIB"])
                )
                self.assertLessEqual(total, int(values["PLATFORM_CAP_ALLOCATABLE_MIB"]))

    def test_invalid_reserve_falls_back_to_default(self) -> None:
        for reserve in ("0", "5", "80", "abc"):
            env = BASE_ENV.replace(
                "PLATFORM_RESERVE_PERCENT=20",
                f"PLATFORM_RESERVE_PERCENT={reserve}",
            )
            with self.subTest(reserve=reserve):
                values = compute(env)
                self.assertEqual(25, int(values["PLATFORM_CAP_RESERVE_PERCENT"]))

    def test_reserve_tolerates_carriage_returns_and_spaces(self) -> None:
        env = BASE_ENV.replace(
            "PLATFORM_RESERVE_PERCENT=20", "PLATFORM_RESERVE_PERCENT=10\r"
        )
        values = compute(env)
        self.assertEqual(10, int(values["PLATFORM_CAP_RESERVE_PERCENT"]))
        env = BASE_ENV.replace(
            "PLATFORM_RESERVE_PERCENT=20", "PLATFORM_RESERVE_PERCENT= 30 "
        )
        self.assertEqual(30, int(compute(env)["PLATFORM_CAP_RESERVE_PERCENT"]))


class DerivationContract(unittest.TestCase):
    def test_work_mem_is_output_not_input(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("PLATFORM_WORK_MEM=", source)
        self.assertIn("work_mem_mib=$(( available_for_sorts", source)

        small = compute(
            BASE_ENV.replace("PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=16g")
        )
        large = compute(
            BASE_ENV.replace("PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=128g")
        )
        self.assertGreater(
            int(large["PLATFORM_CAP_PROJECTS"]),
            int(small["PLATFORM_CAP_PROJECTS"]),
            "host maior tem de comportar mais projetos",
        )

    def test_postgres_budget_covers_its_own_terms(self) -> None:
        values = compute(BASE_ENV)
        postgres = int(values["PLATFORM_CAP_POSTGRES_MIB"])
        used = (
            int(values["PLATFORM_CAP_SHARED_BUFFERS_MIB"])
            + int(values["PLATFORM_CAP_MAINTENANCE_MIB"])
            * int(values["PLATFORM_CAP_AUTOVACUUM_WORKERS"])
            + int(values["PLATFORM_CAP_WORK_MEM_MIB"])
            * int(values["PLATFORM_CAP_ACTIVE_CONNECTIONS"])
            * int(values["PLATFORM_CAP_ALLOCATIONS_PER_CONNECTION"])
        )
        self.assertLessEqual(used, postgres)

    def test_allocation_factor_includes_parallelism_and_hash(self) -> None:
        values = compute(BASE_ENV)
        nodes = int(values["PLATFORM_CAP_WORK_MEM_NODES"])
        parallel = int(values["PLATFORM_CAP_PARALLEL_PER_GATHER"])
        hash_multiplier = int(values["PLATFORM_CAP_HASH_MEM_MULTIPLIER"])
        self.assertEqual(
            nodes * (1 + parallel) * hash_multiplier,
            int(values["PLATFORM_CAP_ALLOCATIONS_PER_CONNECTION"]),
        )
        self.assertGreaterEqual(hash_multiplier, 2)

    def test_parallelism_is_reduced_on_crowded_hosts(self) -> None:
        crowded = compute(
            BASE_ENV.replace("PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=128g")
        )
        self.assertLessEqual(int(crowded["PLATFORM_CAP_PARALLEL_PER_GATHER"]), 1)

    def test_concurrency_factor_is_explicit_and_bounded(self) -> None:
        values = compute(BASE_ENV)
        active = int(values["PLATFORM_CAP_ACTIVE_CONNECTIONS"])
        total = int(values["PLATFORM_CAP_MAX_CONNECTIONS"])
        self.assertLess(active, total)
        self.assertEqual(
            active, total * int(values["PLATFORM_CAP_ACTIVE_PERCENT"]) // 100
        )

        for bad in ("0", "3", "150", "abc", "25\r"):
            env = BASE_ENV + f"PLATFORM_ACTIVE_CONNECTION_PERCENT={bad}\n"
            with self.subTest(percent=bad):
                values = compute(env)
                self.assertEqual(25, int(values["PLATFORM_CAP_ACTIVE_PERCENT"]))

        strict = compute(BASE_ENV + "PLATFORM_ACTIVE_CONNECTION_PERCENT=100\n")
        self.assertLess(
            int(strict["PLATFORM_CAP_PROJECTS"]), int(values["PLATFORM_CAP_PROJECTS"])
        )

    def test_connections_cover_the_control_plane_plus_every_project(self) -> None:
        bash = shutil.which("bash") or "bash"
        values = compute(BASE_ENV)
        projects = int(values["PLATFORM_CAP_PROJECTS"])
        control = subprocess.run(
            [
                bash,
                "-c",
                f'source "{HELPER}"; platform_control_connections {projects}',
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertGreaterEqual(
            int(values["PLATFORM_CAP_MAX_CONNECTIONS"]),
            int(control.stdout.strip()) + 20 + projects * 40,
        )

    def test_control_plane_connections_scale_with_projects(self) -> None:
        bash = shutil.which("bash") or "bash"

        def control(projects: int) -> int:
            result = subprocess.run(
                [
                    bash,
                    "-c",
                    f'source "{HELPER}"; platform_control_connections {projects}',
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            return int(result.stdout.strip())

        self.assertLess(control(0), control(10))
        self.assertLess(control(10), control(50))

        self.assertLess(control(0), 100)

    def _small_host_env(self, memory: str) -> str:
        return (
            "PLATFORM_RESERVE_PERCENT=20\n"
            f"PLATFORM_HOST_MEMORY={memory}\n"
            "PLATFORM_HOST_CPUS=32\n"
            "PLATFORM_HOST_DISK=500g\n"
            "PLATFORM_CPU_OVERSUBSCRIBE_MAX=300\n"
            "PLATFORM_PROJECT_REFERENCE_MEMORY=256m\n"
            "PLATFORM_PROJECT_REFERENCE_CPUS=1.85\n"
        )

    def test_modest_host_fits_at_least_one_project(self) -> None:
        values = compute(self._small_host_env("12g"))
        self.assertGreaterEqual(int(values["PLATFORM_CAP_PROJECTS"]), 1)

    def test_host_below_the_minimum_starts_degraded(self) -> None:
        values = compute(self._small_host_env("4g"))
        self.assertGreaterEqual(int(values["PLATFORM_CAP_PROJECTS"]), 1)
        self.assertTrue(values.get("PLATFORM_CAP_DEGRADED"))

    def test_ceiling_grows_with_the_host(self) -> None:
        sizes = ["12g", "16g", "32g", "64g"]
        ceilings = [
            int(compute(self._small_host_env(size))["PLATFORM_CAP_PROJECTS"])
            for size in sizes
        ]
        self.assertEqual(ceilings, sorted(ceilings))
        self.assertLess(ceilings[0], ceilings[-1])

    def test_zero_capacity_starts_degraded(self) -> None:
        env = (
            "PLATFORM_RESERVE_PERCENT=20\n"
            "PLATFORM_HOST_MEMORY=3g\n"
            "PLATFORM_HOST_CPUS=2\n"
            "PLATFORM_PROJECT_REFERENCE_MEMORY=4g\n"
            "PLATFORM_PROJECT_REFERENCE_CPUS=3.00\n"
        )
        values = compute(env)
        self.assertGreaterEqual(int(values["PLATFORM_CAP_PROJECTS"]), 1)
        self.assertTrue(values.get("PLATFORM_CAP_DEGRADED"))
        self.assertGreater(int(values["PLATFORM_CAP_POSTGRES_MIB"]), 0)
        self.assertGreater(int(values["PLATFORM_CAP_WORK_MEM_MIB"]), 0)

    def test_replication_slots_cover_every_project_with_slack(self) -> None:
        values = compute(BASE_ENV)
        self.assertGreater(
            int(values["PLATFORM_CAP_REPLICATION_SLOTS"]),
            int(values["PLATFORM_CAP_PROJECTS"]),
        )
        self.assertGreater(
            int(values["PLATFORM_CAP_WAL_SENDERS"]),
            int(values["PLATFORM_CAP_REPLICATION_SLOTS"]),
        )

    def test_capacity_scales_with_the_reference_estimate(self) -> None:
        capable_env = BASE_ENV.replace(
            "PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=64g"
        ).replace("PLATFORM_HOST_CPUS=16", "PLATFORM_HOST_CPUS=32")
        medium = compute(capable_env)
        large_env = capable_env.replace(
            "PLATFORM_PROJECT_REFERENCE_MEMORY=1g",
            "PLATFORM_PROJECT_REFERENCE_MEMORY=4g",
        ).replace(
            "PLATFORM_PROJECT_REFERENCE_CPUS=2.00",
            "PLATFORM_PROJECT_REFERENCE_CPUS=3.00",
        )
        large = compute(large_env)
        self.assertLess(
            int(large["PLATFORM_CAP_PROJECTS"]),
            int(medium["PLATFORM_CAP_PROJECTS"]),
        )


def run_helper(script: str, *, measure: bool = False) -> str:
    bash = shutil.which("bash") or "bash"
    prelude = "" if measure else "PLATFORM_SERVICE_CONTAINER=(); "
    result = subprocess.run(
        [bash, "-c", f'source "{HELPER}"; {prelude}{script}'],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr.strip() or "helper falhou")
    return result.stdout.strip()


class PostgresConfigSourceContract(unittest.TestCase):
    DERIVED = (
        "max_connections",
        "shared_buffers",
        "effective_cache_size",
        "maintenance_work_mem",
        "work_mem",
        "max_wal_size",
        "min_wal_size",
        "max_worker_processes",
        "max_parallel_workers",
        "max_parallel_workers_per_gather",
        "max_parallel_maintenance_workers",
        "autovacuum_max_workers",
        "max_replication_slots",
        "max_wal_senders",
    )

    def test_derived_parameters_left_the_command_line(self) -> None:
        compose = (ROOT / "servidor" / "docker-compose.yml").read_text(encoding="utf-8")
        block = compose.split("  db:", 1)[1].split("\n  realtime:", 1)[0]
        for parameter in self.DERIVED:
            with self.subTest(parameter=parameter):
                self.assertNotRegex(block, rf"(?m)^\s+- {parameter}=")

    def test_generated_config_is_mounted_into_conf_d(self) -> None:
        compose = (ROOT / "servidor" / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("platform-capacity.conf:/etc/postgresql-custom/conf.d/", compose)

    def test_renderer_emits_every_derived_parameter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(BASE_ENV, encoding="utf-8")
            output = pathlib.Path(tmp) / "pg.conf"
            run_helper(f'platform_render_postgres_conf "{root_env}" "{output}"')
            rendered = output.read_text(encoding="utf-8")
        for parameter in self.DERIVED + ("temp_file_limit",):
            with self.subTest(parameter=parameter):
                self.assertRegex(rendered, rf"(?m)^{parameter} = ")

    def test_rendered_config_separates_restart_from_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(BASE_ENV, encoding="utf-8")
            output = pathlib.Path(tmp) / "pg.conf"
            run_helper(f'platform_render_postgres_conf "{root_env}" "{output}"')
            rendered = output.read_text(encoding="utf-8")
        self.assertIn("exigem RESTART", rendered)
        self.assertIn("aceitam reload", rendered)
        restart_at = rendered.index("exigem RESTART")
        reload_at = rendered.index("aceitam reload")

        self.assertLess(restart_at, rendered.index("max_connections = "))
        self.assertLess(rendered.index("max_connections = "), reload_at)
        self.assertLess(reload_at, rendered.index("work_mem = "))

    def test_start_generates_before_the_database_starts(self) -> None:
        start = (ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn("platform_render_postgres_conf", start)
        self.assertLess(
            start.index("platform_render_postgres_conf"),
            start.index('docker compose -f docker-compose.yml -f "$CAPACITY_SERVIDOR"'),
        )

    def test_generated_config_is_not_tracked(self) -> None:
        ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("platform-capacity.conf", ignored)


class ComposeLimitsContract(unittest.TestCase):
    TARGETS = {
        "servidor": ROOT / "servidor" / "docker-compose.yml",
        "api": ROOT / "servidor" / "docker-compose-api.yml",
        "studio": ROOT / "studio" / "docker-compose.yml",
        "traefik": ROOT / "servidor" / "traefik" / "docker-compose.yml",
    }

    def _render(self, target: str) -> dict:
        import yaml

        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(BASE_ENV, encoding="utf-8")
            output = pathlib.Path(tmp) / "ov.yml"
            run_helper(
                f'platform_render_compose_override "{root_env}" {target} "{output}"'
            )
            return yaml.safe_load(output.read_text(encoding="utf-8")) or {}

    def test_every_service_gets_all_three_limits(self) -> None:
        for target in self.TARGETS:
            rendered = self._render(target).get("services") or {}
            self.assertTrue(rendered, target)
            for name, spec in rendered.items():
                with self.subTest(target=target, service=name):
                    for key in ("mem_limit", "memswap_limit", "cpu_shares", "pids_limit"):
                        self.assertIn(key, spec)
                    self.assertNotIn("cpus", spec)
                    mem = int(str(spec["mem_limit"])[:-1])
                    swap = int(str(spec["memswap_limit"])[:-1])
                    if name == "traffic-redis":
                        self.assertEqual(swap, mem)
                    else:
                        self.assertGreater(swap, mem)

    def test_authelia_swap_is_present_in_base_compose_and_generated_override(self) -> None:
        import yaml
        base = yaml.safe_load(self.TARGETS['studio'].read_text(encoding='utf-8'))['services']['authelia']
        self.assertEqual((base['mem_limit'], base['memswap_limit']), ('384m', '768m'))
        services = self._render('studio')['services']
        for name, service in services.items():
            memory = int(service['mem_limit'][:-1])
            swap_total = int(service['memswap_limit'][:-1])
            self.assertEqual(swap_total, memory * 2, name)

    def test_swap_scales_with_authentication_memory_and_rejects_invalid_input(self) -> None:
        self.assertEqual(run_helper('platform_service_memswap_mib authelia 512'), '1024')
        self.assertEqual(run_helper('platform_service_memswap_mib studio-nginx 256'), '512')
        self.assertGreater(int(run_helper('platform_db_memswap_mib 4096')), 4096)
        for service, memory in (('unknown', '384'), ('authelia', '-1'), ('authelia', '0'), ('authelia', 'invalid')):
            result = subprocess.run(['bash', '-c', f'source "{HELPER}"; platform_service_memswap_mib {service} {memory}'],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
        for memory in ('-1', '0', 'invalid'):
            result = subprocess.run(['bash', '-c', f'source "{HELPER}"; platform_db_memswap_mib {memory}'],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)

    def test_override_targets_only_services_that_exist(self) -> None:
        import yaml

        for target, compose_path in self.TARGETS.items():
            base = yaml.safe_load(compose_path.read_text(encoding="utf-8")) or {}
            declared = set((base.get("services") or {}).keys())
            rendered = set((self._render(target).get("services") or {}).keys())
            with self.subTest(target=target):
                self.assertEqual(set(), rendered - declared)

    def test_postgres_gets_the_derived_budget_not_a_env_constant(self) -> None:
        rendered = self._render("servidor")["services"]["db"]
        self.assertRegex(str(rendered["mem_limit"]), r"^\d+m$")
        self.assertIn("pids_limit", rendered)

        compose = self.TARGETS["servidor"].read_text(encoding="utf-8")
        self.assertNotIn("POSTGRES_MEM_LIMIT", compose)
        example = (ROOT / "servidor" / ".env.example").read_text(encoding="utf-8")
        self.assertNotRegex(example, r"(?m)^POSTGRES_MEM_LIMIT=")

    def test_start_uses_every_override(self) -> None:
        start = (ROOT / "start.sh").read_text(encoding="utf-8")
        for name in (
            "docker-compose.capacity.yml",
            "docker-compose-api.capacity.yml",
            "traefik/docker-compose.capacity.yml",
        ):
            with self.subTest(name=name):
                self.assertIn(name, start)
        self.assertIn("platform_render_compose_override", start)

    def test_overrides_are_not_tracked(self) -> None:
        ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("docker-compose.capacity.yml", ignored)


class HostAdaptiveBaselineContract(unittest.TestCase):
    def test_authentication_budget_covers_password_hashing_not_only_idle_rss(self) -> None:
        for cores in (1, 4, 20):
            with self.subTest(cores=cores):
                baseline = int(run_helper(
                    f"PLATFORM_SERVICE_CONTAINER=(); platform_service_baseline_mib authelia {cores}"
                ))
                limit = int(run_helper(
                    f"PLATFORM_SERVICE_CONTAINER=(); platform_service_limit_mib authelia 0 20 {cores}"
                ))
                self.assertGreaterEqual(baseline, 43 + 2 * 64)
                self.assertGreaterEqual(limit, 384)

    def test_measurement_can_only_raise_the_baseline(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        body = source.split("platform_service_baseline_mib() {", 1)[1].split("\n}", 1)[
            0
        ]
        self.assertIn('-gt "$floor"', body)

        for service in ("realtime", "supavisor", "analytics"):
            with self.subTest(service=service):
                value = int(
                    run_helper(
                        "PLATFORM_SERVICE_CONTAINER=(); "
                        f"platform_service_baseline_mib {service} 20"
                    )
                )
                self.assertGreater(value, 0)

    def test_reference_scales_with_host_cores(self) -> None:
        small = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib supavisor 4"
            )
        )
        large = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib supavisor 64"
            )
        )
        self.assertLess(small, large)

        flat_small = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib projects-api 4"
            )
        )
        flat_large = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib projects-api 64"
            )
        )
        self.assertEqual(flat_small, flat_large)

        analytics_small = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib analytics 4"
            )
        )
        analytics_large = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                "platform_service_baseline_mib analytics 64"
            )
        )
        self.assertLess(analytics_small, analytics_large)

    def test_measurement_reads_the_peak_not_the_instant(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("platform_container_anon_mib", source)

        memory = source.split("platform_container_peak_mib() {", 1)[1].split("\n}", 1)[
            0
        ]
        self.assertIn("memory.peak", memory)
        pids = source.split("platform_container_peak_pids() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("pids.peak", pids)

        code = "\n".join(
            line for line in source.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("docker stats", code)

    def test_measurement_clipped_by_its_own_limit_is_rejected(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        for function in (
            "platform_container_peak_mib",
            "platform_container_peak_pids",
        ):
            with self.subTest(function=function):
                body = source.split(f"{function}() {{", 1)[1].split("\n}", 1)[0]
                self.assertIn("* 95 / 100", body)
                self.assertIn("docker inspect", body)

    def test_worker_per_core_runtimes_scale_with_cores(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        scaled = source.split("PLATFORM_CPU_SCALED_SERVICES=(", 1)[1].split(")", 1)[0]
        for service in ("analytics", "realtime", "supavisor", "studio-nginx"):
            with self.subTest(service=service):
                self.assertIn(service, scaled)

    def test_limit_headroom_is_separate_from_budget_reserve(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        self.assertIn("PLATFORM_LIMIT_HEADROOM_PERCENT", source)
        headroom = int(
            re.search(r"PLATFORM_LIMIT_HEADROOM_PERCENT=(\d+)", source).group(1)
        )
        self.assertGreaterEqual(headroom, 100, "limite a menos de 2x do pico")

        limit = source.split("platform_service_limit_mib() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("PLATFORM_LIMIT_HEADROOM_PERCENT", limit)
        self.assertIn("PLATFORM_LIMIT_FLOOR_MIB", limit)

    def test_pids_limits_are_orders_of_magnitude_above_normal(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        body = source.split("platform_service_pids() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("pids.peak", source)
        self.assertIn("baseline * 4", body)
        self.assertIn("PLATFORM_LIMIT_FLOOR_PIDS", body)

        for service in ("realtime", "supavisor", "analytics"):
            with self.subTest(service=service):
                value = int(
                    run_helper(
                        "PLATFORM_SERVICE_CONTAINER=(); "
                        f"platform_service_pids {service} 20"
                    )
                )
                self.assertGreaterEqual(value, 128)

    def test_every_service_maps_to_a_container(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        baseline_block = source.split("PLATFORM_SHARED_BASELINE_MIB=(", 1)[1].split(
            ")", 1
        )[0]
        container_block = source.split("PLATFORM_SERVICE_CONTAINER=(", 1)[1].split(
            ")", 1
        )[0]
        services = set(re.findall(r'"([a-z-]+):\d+"', baseline_block))
        mapped = set(re.findall(r'"([a-z-]+):[^"]+"', container_block))
        self.assertEqual(set(), services - mapped)


class BaselineMethodContract(unittest.TestCase):
    def test_baselines_use_the_anon_method(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        body = source.split("platform_container_peak_mib() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("memory.stat", body)
        self.assertIn("/^anon /", body)
        self.assertNotIn("docker stats", body)

    def test_beam_services_are_not_undersized(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        block = source.split("PLATFORM_SHARED_BASELINE_MIB=(", 1)[1].split(")", 1)[0]
        baselines = {
            m.group(1): int(m.group(2))
            for m in re.finditer(r'"([a-z-]+):(\d+)"', block)
        }
        for service in ("realtime", "supavisor"):
            with self.subTest(service=service):
                self.assertGreater(baselines[service], 150)

    def test_per_project_increment_has_explicit_nonzero_values(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        block = source.split("PLATFORM_SHARED_PER_PROJECT_MIB=(", 1)[1].split(")", 1)[0]
        values = {
            match.group(1): int(match.group(2))
            for match in re.finditer(r'"([a-z-]+):(\d+)"', block)
        }
        self.assertEqual({"realtime", "supavisor", "storage"}, set(values))
        self.assertTrue(all(value > 0 for value in values.values()))


class CpuContract(unittest.TestCase):
    def test_default_does_not_oversubscribe_cpu(self) -> None:
        values = compute(BASE_ENV.replace("PLATFORM_CPU_OVERSUBSCRIBE_MAX=300\n", ""))
        self.assertEqual(int(values["PLATFORM_CAP_CPU_OVERSUBSCRIBE_MAX"]), 100)

    def test_oversubscription_is_at_least_neutral(self) -> None:
        values = compute(BASE_ENV)
        self.assertGreaterEqual(
            int(values["PLATFORM_CAP_CPU_OVERSUBSCRIBE"]), 100
        )

    def test_cpu_never_lowers_the_ceiling_or_fails_the_host(self) -> None:
        scarce_env = (
            "PLATFORM_RESERVE_PERCENT=25\n"
            "PLATFORM_HOST_MEMORY=32g\n"
            "PLATFORM_HOST_CPUS=20\n"
            "PLATFORM_POSTGRES_SHARE_PERCENT=50\n"
            "PLATFORM_WORK_MEM_NODES=2\n"
            "PLATFORM_HOST_DISK=500g\n"
            "PLATFORM_PROJECT_REFERENCE_MEMORY=1g\n"
            "PLATFORM_PROJECT_REFERENCE_CPUS=2.00\n"
        )
        scarce = compute(scarce_env)
        self.assertGreaterEqual(int(scarce["PLATFORM_CAP_PROJECTS"]), 1)
        self.assertNotEqual("cpu", scarce["PLATFORM_CAP_BINDING"])
        self.assertEqual("proporcional (cpu_shares)", scarce["PLATFORM_CAP_CPU_FIT"])

        relaxed = compute(
            scarce_env + "PLATFORM_CPU_OVERSUBSCRIBE_MAX=200000\n"
        )
        self.assertEqual(
            scarce["PLATFORM_CAP_PROJECTS"], relaxed["PLATFORM_CAP_PROJECTS"]
        )

    def test_declared_maximum_is_kept_as_a_report_reference(self) -> None:
        generous = compute(
            BASE_ENV.replace("PLATFORM_CPU_OVERSUBSCRIBE_MAX=300", "800")
        )
        strict = compute(
            BASE_ENV.replace("PLATFORM_CPU_OVERSUBSCRIBE_MAX=300", "100")
        )
        self.assertEqual(
            generous["PLATFORM_CAP_PROJECTS"], strict["PLATFORM_CAP_PROJECTS"]
        )

    def test_cpu_shares_replace_hard_quotas_and_prioritize_critical_path(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("PLATFORM_SHARED_CPU_FLOOR_CENTI", source)
        self.assertNotIn("PLATFORM_POSTGRES_CPU_FLOOR_CENTI", source)
        self.assertNotIn("cpus: \"", source)

        baseline = source.split("PLATFORM_SHARED_BASELINE_MIB=(", 1)[1].split(")", 1)[0]
        services = re.findall(r'"([a-z-]+):\d+"', baseline)
        shares = {
            service: int(run_helper(f"platform_service_cpu_shares {service}"))
            for service in services
        }
        self.assertTrue(all(value > 0 for value in shares.values()))
        for critical in ("traefik", "key-authorizer", "traffic-redis", "supavisor"):
            self.assertGreater(shares[critical], shares["analytics"], critical)
            self.assertGreater(shares[critical], shares["vector"], critical)

        values = compute(BASE_ENV.replace("PLATFORM_POSTGRES_SHARE_PERCENT=50\n", ""))
        db_shares = int(values["PLATFORM_CAP_POSTGRES_CPU_SHARES"])
        self.assertGreater(db_shares, max(shares.values()))
        self.assertNotIn("PLATFORM_CAP_PROFILE", values)
        self.assertNotIn("PLATFORM_CAP_DEPLOYMENT_PROFILE", values)
        higher_pg = compute(
            BASE_ENV.replace(
                "PLATFORM_POSTGRES_SHARE_PERCENT=50\n",
                "PLATFORM_POSTGRES_SHARE_PERCENT=75\n",
            )
        )
        self.assertGreater(int(higher_pg["PLATFORM_CAP_POSTGRES_CPU_SHARES"]), db_shares)


class DiskContract(unittest.TestCase):
    def test_reserve_applies_to_disk_too(self) -> None:
        values = compute(BASE_ENV)
        total = int(values["PLATFORM_CAP_DISK_MIB"])
        reserved = int(values["PLATFORM_CAP_DISK_RESERVED_MIB"])
        self.assertEqual(reserved, total * 20 // 100)
        self.assertEqual(
            int(values["PLATFORM_CAP_DISK_ALLOCATABLE_MIB"]), total - reserved
        )

    def test_temp_files_are_capped_per_connection(self) -> None:
        values = compute(BASE_ENV)
        limit = int(values["PLATFORM_CAP_TEMP_FILE_LIMIT_MIB"])
        self.assertGreater(limit, 0)
        allocatable = int(values["PLATFORM_CAP_DISK_ALLOCATABLE_MIB"])
        active = int(values["PLATFORM_CAP_ACTIVE_CONNECTIONS"])
        self.assertLessEqual(limit * active, allocatable)

    def test_wal_and_project_quota_fit_the_disk_budget(self) -> None:
        values = compute(BASE_ENV)
        allocatable = int(values["PLATFORM_CAP_DISK_ALLOCATABLE_MIB"])
        used = int(values["PLATFORM_CAP_MAX_WAL_MIB"]) + int(
            values["PLATFORM_CAP_PROJECT_DISK_MIB"]
        ) * int(values["PLATFORM_CAP_PROJECTS"])
        self.assertLessEqual(used, allocatable)
        self.assertGreater(
            int(values["PLATFORM_CAP_MAX_WAL_MIB"]),
            int(values["PLATFORM_CAP_MIN_WAL_MIB"]),
        )


class WorkerContract(unittest.TestCase):
    def test_autovacuum_scales_with_tenant_databases(self) -> None:
        small = compute(BASE_ENV)
        large = compute(
            BASE_ENV.replace(
                "PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=128g"
            ).replace("PLATFORM_HOST_CPUS=32", "PLATFORM_HOST_CPUS=64")
        )
        self.assertGreater(
            int(large["PLATFORM_CAP_PROJECTS"]), int(small["PLATFORM_CAP_PROJECTS"])
        )
        self.assertGreaterEqual(int(small["PLATFORM_CAP_AUTOVACUUM_WORKERS"]), 4)
        self.assertGreater(
            int(large["PLATFORM_CAP_AUTOVACUUM_WORKERS"]),
            int(small["PLATFORM_CAP_AUTOVACUUM_WORKERS"]),
        )

    def test_worker_processes_cover_parallel_plus_logical(self) -> None:
        values = compute(BASE_ENV)
        self.assertGreaterEqual(
            int(values["PLATFORM_CAP_MAX_WORKER_PROCESSES"]),
            int(values["PLATFORM_CAP_MAX_PARALLEL_WORKERS"])
            + int(values["PLATFORM_CAP_LOGICAL_WORKERS"]),
        )

    def test_logical_workers_cover_every_realtime_tenant(self) -> None:
        values = compute(BASE_ENV)
        self.assertGreaterEqual(
            int(values["PLATFORM_CAP_REPLICATION_SLOTS"]),
            int(values["PLATFORM_CAP_PROJECTS"]),
        )


class SharedTierContract(unittest.TestCase):
    def test_edge_infrastructure_is_budgeted_and_limited(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        start = START.read_text(encoding="utf-8")
        infrastructure = {
            "traefik",
            "geoip",
            "traefik-config",
            "guard-daemon",
            "deny-service",
            "storage-vector-proxy",
            "template-service",
            "edge-bundler",
            "redis-sessions",
            "studio-assistant",
        }
        for array in (
            "PLATFORM_SERVICE_CONTAINER",
            "PLATFORM_SERVICE_COMPOSE",
            "PLATFORM_SHARED_BASELINE_MIB",
            "PLATFORM_SHARED_CPU_WEIGHT",
            "PLATFORM_SHARED_PIDS_BASELINE",
        ):
            block = source.split(f"{array}=(", 1)[1].split(")", 1)[0]
            with self.subTest(array=array):
                self.assertTrue(
                    all(f'"{service}:' in block for service in infrastructure)
                )
        self.assertIn(
            'platform_render_compose_override "$ROOT_DIR/servidor/.env" traefik',
            start,
        )
        self.assertIn('-f "$CAPACITY_TRAEFIK"', start)

    def test_service_limits_carry_the_reserve(self) -> None:
        bash = shutil.which("bash") or "bash"
        source = HELPER.read_text(encoding="utf-8")

        block = source.split("PLATFORM_SHARED_BASELINE_MIB=(", 1)[1].split(")", 1)[0]
        baselines = dict(
            (m.group(1), int(m.group(2)))
            for m in re.finditer(r'"([a-z-]+):(\d+)"', block)
        )
        self.assertIn("realtime", baselines)
        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(BASE_ENV, encoding="utf-8")
            for service, baseline in baselines.items():
                result = subprocess.run(
                    [
                        bash,
                        "-c",
                        f'source "{HELPER}"; '
                        f'platform_service_limit_mib "{service}" 0 20',
                    ],
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    continue
                with self.subTest(service=service):
                    self.assertGreaterEqual(int(result.stdout.strip()), baseline)

    def test_every_shared_service_has_all_three_limits(self) -> None:
        bash = shutil.which("bash") or "bash"
        source = HELPER.read_text(encoding="utf-8")
        block = source.split("PLATFORM_SHARED_BASELINE_MIB=(", 1)[1].split(")", 1)[0]
        services = re.findall(r'"([a-z-]+):\d+"', block)
        self.assertGreaterEqual(len(services), 10)
        for service in services:
            for fn, args in (
                ("platform_service_limit_mib", f'"{service}" 5 20'),
                ("platform_service_cpu_shares", f'"{service}"'),
                ("platform_service_pids", f'"{service}" 20'),
            ):
                with self.subTest(service=service, fn=fn):
                    result = subprocess.run(
                        [bash, "-c", f'source "{HELPER}"; {fn} {args}'],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertGreater(int(result.stdout.strip()), 0)

    def test_env_example_declares_only_the_inputs(self) -> None:
        example = ENV_EXAMPLE.read_text(encoding="utf-8")
        for key in (
            "PLATFORM_RESERVE_PERCENT",
            "PLATFORM_HOST_MEMORY",
            "PLATFORM_POSTGRES_SHARE_PERCENT",
            "PLATFORM_WORK_MEM_NODES",
            "PLATFORM_ACTIVE_CONNECTION_PERCENT",
            "PLATFORM_HOST_DISK",
            "PLATFORM_CPU_OVERSUBSCRIBE_MAX",
        ):
            with self.subTest(key=key):
                self.assertRegex(example, rf"(?m)^{key}=")
        for derived in ("PLATFORM_CAP_PROJECTS", "PLATFORM_MAX_CONNECTIONS"):
            with self.subTest(derived=derived):
                self.assertNotRegex(example, rf"(?m)^{derived}=")


class SharedLimitsReapplicationContract(unittest.TestCase):
    def test_live_updates_use_the_same_swap_policy_and_fail_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = pathlib.Path(tmp) / 'docker-arguments'
            script = f'''source "{HELPER}"
platform_compute_capacity() {{ PLATFORM_CAP_PROJECTS=0; PLATFORM_CAP_RESERVE_PERCENT=20; PLATFORM_CAP_HOST_CPUS=4; PLATFORM_CAP_ALLOCATABLE_MIB=0; }}
platform_service_limit_mib() {{ printf 384; }}
PLATFORM_SHARED_BASELINE_MIB=("authelia:192")
docker() {{
    if [ "$1" = inspect ]; then printf 'true\\n'; return 0; fi
    printf '%s\\n' "$*" >> "{log}"
    return "${{UPDATE_EXIT_CODE:-0}}"
}}
platform_apply_shared_limits unused.env
'''
            result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            logged = log.read_text()
            self.assertIn('--memory 384m --memory-swap 768m', logged)
            self.assertIn('--cpu-shares ', logged)
            self.assertNotIn('--cpus ', logged)
            result = subprocess.run(['bash', '-c', 'UPDATE_EXIT_CODE=1; ' + script], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('nao foi possivel aplicar limites em authelia', result.stderr)

    def test_shared_limits_are_reapplied_on_create_and_delete(self) -> None:
        for script in (
            ROOT / "servidor/generateProject/lib/generate_project_impl.sh",
            ROOT / "servidor/generateProject/lib/duplicate_project_impl.sh",
            ROOT / "servidor/generateProject/delete_project.sh",
        ):
            with self.subTest(script=script.name):
                self.assertIn(
                    "platform_apply_shared_limits", script.read_text(encoding="utf-8")
                )
                self.assertNotIn('Aviso: limites da camada compartilhada nao foram reaplicados', script.read_text(encoding='utf-8'))


class SingleHostCapacityContract(unittest.TestCase):
    def test_capacity_helper_has_no_topology_profile_branching(self) -> None:
        source = HELPER.read_text(encoding="utf-8")
        for token in (
            "DEPLOYMENT_PROFILE",
            "PLATFORM_CAP_DEPLOYMENT_PROFILE",
            "split-node-server",
            "split-node-studio",
            "split-node",
            "single-node",
            "platform_service_in_profile",
            "platform_validate_profile",
            "platform_resolve_profile",
            "PLATFORM_STUDIO_SERVICES",
        ):
            with self.subTest(token=token):
                self.assertNotIn(token, source)

    def test_single_host_always_sizes_all_services_and_renders_all_targets(self) -> None:
        import yaml

        base_auto = BASE_ENV.replace("PLATFORM_POSTGRES_SHARE_PERCENT=50\n", "")
        values = compute(base_auto)
        host = int(values["PLATFORM_CAP_HOST_MIB"])
        self.assertNotIn("PLATFORM_CAP_DEPLOYMENT_PROFILE", values)
        self.assertEqual(int(values["PLATFORM_CAP_POSTGRES_SHARE_PERCENT"]), 60)
        self.assertGreater(int(values["PLATFORM_CAP_POSTGRES_MIB"]), 0)
        self.assertEqual(int(values["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"]), host * 55 // 100)
        self.assertGreater(
            int(values["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"]),
            int(values["PLATFORM_CAP_SHARED_BUFFERS_MIB"]) * 2,
        )
        baseline_total = int(
            run_helper(
                "PLATFORM_SERVICE_CONTAINER=(); "
                f"platform_shared_baseline_total 20 {values['PLATFORM_CAP_HOST_CPUS']}"
            )
        )
        self.assertGreaterEqual(int(values["PLATFORM_CAP_SHARED_TOTAL_MIB"]), baseline_total)

        ignored_profile = compute(base_auto + "DEPLOYMENT_PROFILE=split-node-studio\n")
        self.assertEqual(ignored_profile["PLATFORM_CAP_POSTGRES_MIB"], values["PLATFORM_CAP_POSTGRES_MIB"])
        self.assertEqual(
            ignored_profile["PLATFORM_CAP_SHARED_TOTAL_MIB"],
            values["PLATFORM_CAP_SHARED_TOTAL_MIB"],
        )
        self.assertEqual(
            ignored_profile["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"],
            values["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(base_auto, encoding="utf-8")
            rendered = {}
            for target in ("servidor", "api", "studio", "traefik"):
                out = pathlib.Path(tmp) / f"{target}.yml"
                run_helper(f'platform_render_compose_override "{root_env}" {target} "{out}"')
                text = out.read_text(encoding="utf-8")
                self.assertNotIn("Perfil:", text)
                rendered[target] = set(yaml.safe_load(text)["services"].keys())
            self.assertIn("db", rendered["servidor"])
            self.assertEqual(
                rendered["studio"],
                {"studio", "nginx", "authelia", "redis-sessions", "studio-assistant"},
            )
            self.assertTrue(rendered["api"])
            self.assertTrue(rendered["traefik"])

            unknown = subprocess.run(
                [
                    shutil.which("bash") or "bash",
                    "-c",
                    f'source "{HELPER}"; platform_render_compose_override "{root_env}" unknown "{tmp}/unknown.yml"',
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(unknown.returncode, 0)

            pg_conf = pathlib.Path(tmp) / "pg.conf"
            run_helper(f'platform_render_postgres_conf "{root_env}" "{pg_conf}"')
            self.assertNotIn("Perfil:", pg_conf.read_text(encoding="utf-8"))

            report = run_helper(f'platform_capacity_report "{root_env}"')
            self.assertIn("CAPACIDADE DA PLATAFORMA", report)
            self.assertNotIn("single-node", report)
            self.assertNotIn("split-node", report)
            self.assertNotIn("CAPACIDADE DA PLATAFORMA (", report)
            self.assertIn("Postgres derivado", report)

    def test_postgres_budget_does_not_shrink_with_reference_project_memory(self) -> None:
        env_1g = BASE_ENV
        env_4g = BASE_ENV.replace(
            "PLATFORM_PROJECT_REFERENCE_MEMORY=1g",
            "PLATFORM_PROJECT_REFERENCE_MEMORY=4g",
        )
        v1 = compute(env_1g)
        v4 = compute(env_4g)
        self.assertEqual(v1["PLATFORM_CAP_POSTGRES_MIB"], v4["PLATFORM_CAP_POSTGRES_MIB"])
        self.assertEqual(v1["PLATFORM_CAP_SHARED_BUFFERS_MIB"], v4["PLATFORM_CAP_SHARED_BUFFERS_MIB"])
        self.assertEqual(v1["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"], v4["PLATFORM_CAP_EFFECTIVE_CACHE_MIB"])

    def test_critical_services_avoid_tiny_hard_caps(self) -> None:
        import yaml

        env_16g = BASE_ENV.replace("PLATFORM_HOST_MEMORY=32g", "PLATFORM_HOST_MEMORY=16g").replace(
            "PLATFORM_HOST_CPUS=32", "PLATFORM_HOST_CPUS=16"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root_env = pathlib.Path(tmp) / ".env"
            root_env.write_text(env_16g, encoding="utf-8")
            rendered = {}
            for target in ("servidor", "api", "studio", "traefik"):
                out = pathlib.Path(tmp) / f"{target}.yml"
                run_helper(f'platform_render_compose_override "{root_env}" {target} "{out}"')
                rendered.update(yaml.safe_load(out.read_text(encoding="utf-8"))["services"])
        for svc in (
            "traefik",
            "key-authorizer",
            "client-configuration",
            "projects-api",
            "vector",
            "geoip-api",
            "storage-data-plane",
            "storage-vector-proxy",
        ):
            mem = int(str(rendered[svc]["mem_limit"])[:-1])
            swap = int(str(rendered[svc]["memswap_limit"])[:-1])
            self.assertGreater(mem, 160, svc)
            self.assertEqual(swap, mem * 2, svc)


if __name__ == "__main__":
    unittest.main()
