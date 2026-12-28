import unittest
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class SetupTopologyProfileContractTests(unittest.TestCase):
    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_studio_startup_stops_when_registry_pull_fails(self) -> None:
        self._check_studio_startup(pull_fails=True)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_studio_startup_builds_only_the_gateway_after_pull(self) -> None:
        self._check_studio_startup(pull_fails=False)

    def _check_studio_startup(self, *, pull_fails: bool) -> None:
        source = (ROOT / "start.sh").read_text(encoding="utf-8")
        start = source.index("start_studio() {")
        function = source[start:source.index("\n}", start) + 2]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "studio").mkdir()
            (root / "servidor").mkdir()
            (root / "servidor/.env").write_text("")
            binary = root / "bin"
            binary.mkdir()
            docker = binary / "docker"
            docker.write_text(
                '#!/usr/bin/env bash\n'
                'printf "%s\\n" "$*" >> "$TRACE"\n'
                'if [[ " $* " == *" pull "* && "$PULL_FAIL" == 1 ]]; then exit 42; fi\n'
            )
            docker.chmod(0o755)
            trace = root / "trace"
            env = {**os.environ, "ROOT_DIR": str(root), "TRACE": str(trace),
                   "PULL_FAIL": "1" if pull_fails else "0",
                   "PATH": str(binary) + os.pathsep + os.environ["PATH"]}
            script = 'set -euo pipefail\ndie() { echo "$*" >&2; exit 1; }\n' + function + '\nstart_studio\n'
            result = subprocess.run([shutil.which("bash"), "-c", script], env=env,
                                    capture_output=True, text=True)
            self.assertTrue(trace.is_file(), result.stderr)
            calls = trace.read_text().splitlines()
            self.assertIn("pull --ignore-buildable --policy always", calls[0])
            if pull_fails:
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(calls), 1)
                self.assertIn("falha ao baixar", result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(calls), 3)
                self.assertTrue(calls[1].endswith("build nginx studio-assistant"))
                self.assertTrue(calls[2].endswith("up --no-build --pull never -d"))

    def test_single_machine_setup_has_no_topology_profiles(self) -> None:
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        start = (ROOT / "start.sh").read_text(encoding="utf-8")
        stop = (ROOT / "stop_containers.sh").read_text(encoding="utf-8")

        for forbidden in (
            "single-node",
            "split-node",
            "split-node-server",
            "split-node-studio",
            "topology_profile",
            "SERVER_TOPOLOGY",
            "API_OVERRIDE",
            "confirm_network_topology",
            "get_server_ip",
            "VECTOR_FLUENTD_BIND=0.0.0.0",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, setup)
                self.assertNotIn(forbidden, start)
                self.assertNotIn(forbidden, stop)

        self.assertNotIn("DEPLOYMENT_PROFILE", start)
        self.assertNotIn("DEPLOYMENT_PROFILE", stop)
        dp_lines = [line.strip() for line in setup.splitlines() if "DEPLOYMENT_PROFILE" in line]
        self.assertEqual(
            dp_lines,
            [
                'obsolete_re = re.compile(r"^(PROJECT_RESOURCE_PROFILE|PROJECT_RES_.*|DEPLOYMENT_PROFILE)$")',
                'obsolete_re = re.compile(r"^(PROJECT_RESOURCE_PROFILE|PROJECT_RES_.*|DEPLOYMENT_PROFILE)$")',
            ],
        )

        self.assertIn('SERVER_IP="$LOCAL_IP"', setup)
        self.assertIn('main "$@"', setup)
        self.assertIn('docker compose -f docker-compose-api.yml -f "$CAPACITY_API" --env-file .env', start)
        self.assertIn('docker compose -f docker-compose-api.yml --env-file .env', stop)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_setup_start_stop_cli_accept_help_and_reject_profiles(self) -> None:
        bash = shutil.which("bash")
        assert bash is not None
        for script_name in ("setup.sh", "start.sh", "stop_containers.sh"):
            script_path = ROOT / script_name
            help_res = subprocess.run([bash, str(script_path), "--help"], capture_output=True, text=True)
            self.assertEqual(help_res.returncode, 0, help_res.stderr)
            self.assertIn("Uso:", help_res.stdout)
        for script_name, args in (
            ("setup.sh", ["single-node"]),
            ("setup.sh", ["split-node"]),
            ("setup.sh", ["split-node", "192.0.2.10"]),
            ("setup.sh", ["192.0.2.10", "extra"]),
            ("setup.sh", ["--unknown"]),
            ("start.sh", ["single-node"]),
            ("start.sh", ["split-node-server"]),
            ("start.sh", ["split-node-studio"]),
            ("stop_containers.sh", ["single-node"]),
            ("stop_containers.sh", ["split-node-studio"]),
        ):
            with self.subTest(script=script_name, args=args):
                res = subprocess.run([bash, str(ROOT / script_name), *args], capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("Uso:", res.stderr)

    @unittest.skipUnless(os.name != "nt" and shutil.which("bash"), "Linux Bash runtime required")
    def test_setup_syncs_missing_example_keys_and_strips_obsolete_keys(self) -> None:
        source = (ROOT / "setup.sh").read_text(encoding="utf-8")
        start = source.index("sync_env_from_example() {")
        function = source[start:source.index("\n}\n", start) + 2]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server = root / "servidor"
            server.mkdir()
            example = server / ".env.example"
            example.write_text(
                "# template comment\n"
                "POSTGRES_PASSWORD=pass\n"
                "POSTGRES_ARCHIVE_MODE=off\n"
                "POOLER_TENANT_MAX_CLIENT_CONN=200\n"
                "IMGPROXY_WORKERS=2\n"
                "IMGPROXY_MAX_SRC_RESOLUTION=32\n"
                'ANALYTICS_ERL_AFLAGS="-proto_dist inet_tcp +MBas aobf +MBlmbcs 512 +sbwt none"\n'
                "INTERNAL_HMAC_REDIS_PASSWORD=pass\n"
                "ACCESS_ADMISSION_SECRET=pass\n"
                "ACCESS_RATE_REDIS_PASSWORD=pass\n"
                "ACCESS_ADMIN_CIDRS=pass\n",
                encoding="utf-8",
            )
            target = server / ".env"
            target.write_text(
                "# user comment\n"
                "POSTGRES_PASSWORD=keep_existing_secret\n"
                "\n"
                "PROJECT_RESOURCE_PROFILE=small\n"
                "PROJECT_RES_SMALL_CPU=1\n"
                "PROJECT_RES_MEDIUM_MEM=2g\n"
                "PROJECT_RES_LARGE_DISK=50g\n"
                "PROJECT_RES_CUSTOM_LIMIT=99\n"
                "DEPLOYMENT_PROFILE=split-node-server\n",
                encoding="utf-8",
            )
            tx_dir = root / "tx"
            tx_dir.mkdir()
            script = (
                "set -euo pipefail\n"
                f'TRANSACTION_DIR="{tx_dir}"\n'
                "MODIFIED_FILES=()\n"
                "CREATED_FILES=()\n"
                'print_status() { :; }\n'
                'print_error() { echo "$*" >&2; }\n'
                'backup_file() { cp "$1" "$TRANSACTION_DIR/$(echo "$1" | tr "/" "_")"; MODIFIED_FILES+=("$1"); }\n'
                + function
                + f'\nsync_env_from_example "{example}" "{target}" true\n'
            )
            bash = shutil.which("bash")
            assert bash is not None
            first = subprocess.run([bash, "-c", script], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            synced = target.read_text(encoding="utf-8")
            self.assertIn("# user comment\n", synced)
            self.assertIn("POSTGRES_PASSWORD=keep_existing_secret\n", synced)
            for key_line in (
                "POSTGRES_ARCHIVE_MODE=off",
                "POOLER_TENANT_MAX_CLIENT_CONN=200",
                "IMGPROXY_WORKERS=2",
                "IMGPROXY_MAX_SRC_RESOLUTION=32",
                'ANALYTICS_ERL_AFLAGS="-proto_dist inet_tcp +MBas aobf +MBlmbcs 512 +sbwt none"',
                "INTERNAL_HMAC_REDIS_PASSWORD=pass",
                "ACCESS_ADMISSION_SECRET=pass",
                "ACCESS_RATE_REDIS_PASSWORD=pass",
                "ACCESS_ADMIN_CIDRS=pass",
            ):
                self.assertIn(key_line, synced)
            for obsolete in (
                "PROJECT_RESOURCE_PROFILE",
                "PROJECT_RES_SMALL_CPU",
                "PROJECT_RES_MEDIUM_MEM",
                "PROJECT_RES_LARGE_DISK",
                "PROJECT_RES_CUSTOM_LIMIT",
                "DEPLOYMENT_PROFILE",
            ):
                self.assertNotIn(obsolete, synced)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertTrue(any(tx_dir.iterdir()))

            second = subprocess.run([bash, "-c", script], capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), synced)

            missing_target = server / ".storage.env"
            missing_example = server / ".storage.env.example"
            missing_example.write_text("SERVER_ADMIN_API_KEYS=pass\nAUTH_ENCRYPTION_KEY=pass\n", encoding="utf-8")
            create_script = script.replace(
                f'sync_env_from_example "{example}" "{target}" true',
                f'sync_env_from_example "{missing_example}" "{missing_target}" false',
            )
            created = subprocess.run([bash, "-c", create_script], capture_output=True, text=True)
            self.assertEqual(created.returncode, 0, created.stderr)
            self.assertEqual(missing_target.read_text(encoding="utf-8"), missing_example.read_text(encoding="utf-8"))
            self.assertEqual(missing_target.stat().st_mode & 0o777, 0o600)

    def test_documentation_uses_direct_single_machine_commands(self) -> None:
        for document in ("README.md", "LEIAME.md"):
            source = (ROOT / document).read_text(encoding="utf-8")
            self.assertIn("bash setup.sh", source)
            self.assertIn("bash start.sh", source)
            self.assertNotIn("single-node", source)
            self.assertNotIn("split-node", source)

    def test_published_address_is_explicit_and_tls_is_required(self) -> None:
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.assertIn('validate_ip "$published_ip"', setup)
        self.assertIn('LOCAL_IP="$published_ip"', setup)
        self.assertNotIn("/etc/resolv.conf", setup)
        self.assertNotIn('PROTO="http"', setup)
        self.assertIn('TRAEFIK_ENABLE_TLS=true', setup)
        self.assertIn('--server-host "$SERVER_IP"', setup)

    def test_setup_resolves_geoip_paths_under_the_server_directory(self) -> None:
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.assertIn('$SCRIPT_DIR/servidor/traefik/geoip/GeoLite2-Country.mmdb', setup)
        self.assertIn('$SCRIPT_DIR/servidor/traefik/logs_backup/geo', setup)
        self.assertIn('safe_sed "s|^MMDB_PATH=.*', setup)
        self.assertIn('safe_sed "s|^BACKUP_DIR=.*', setup)

    def test_ip_deployments_use_one_dns_identity_for_lua_tls(self) -> None:
        setup = (ROOT / "setup.sh").read_text(encoding="utf-8")
        start = (ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn('BACKEND_HOST="supabase-backend.internal"', setup)
        self.assertIn('RUNTIME_DNS_ARGS=(--server-dns-host "$BACKEND_HOST")', setup)
        self.assertIn('SERVER_DOMAIN=${PROTO}://${SERVER_IP}', setup)
        self.assertIn('STUDIO_BACKEND_TLS_NAME="$BACKEND_HOST"', setup)
        self.assertIn('"${STUDIO_COMPOSE[@]}" up --no-build --pull never -d', start)


if __name__ == "__main__":
    unittest.main()
