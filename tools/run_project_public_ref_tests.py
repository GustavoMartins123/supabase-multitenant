"""Run identity/schema tests in isolated containers without installation credentials."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
LABEL = "multitenant.public-ref-test"
STUDIO_CONTRACT_TESTS = (
    "test_step_up_authentication", "test_step_up_secret_management",
    "test_service_key_cache_contract", "test_opaque_api_keys",
    "test_opaque_api_key_optional_expiration", "test_opaque_api_key_step_up_permissions",
    "test_s3_meta_identity", "test_storage_vector_lifecycle_integration",
    "test_content_stable_project_identity", "test_python_review_fixes",
    "test_studio_slug_context_contract", "test_internal_hmac_migration",
    "test_lua_security_hardening", "test_hmac_contracts",
    "test_project_reference_rotation", "test_rename_destination_guard", "test_host_agent_contract",
)
ISOLATED_CONTRACT_TESTS = (
    "test_client_configuration",
    "test_tenant_reader_and_recovery_contract", "test_key_generation_contract",
    "test_reserved_route_names_contract",
    "test_functions_projection_contract", "test_shared_storage_architecture_contract",
    "test_project_telemetry", "test_jobs_contract",
)


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(
            f"Docker {args[0]} failed:\n{result.stdout.strip()}\n{result.stderr.strip()}"
        )
    if args[0] in {"run", "logs"} and result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    return result.stdout.strip()


def owned_remove(kind: str, identifier: str, token: str) -> None:
    record = json.loads(docker(kind, "inspect", identifier))[0]
    labels = record["Config"]["Labels"] if kind == "container" else record["Labels"]
    if labels.get(LABEL) != token:
        raise RuntimeError("Refusing to remove a resource without the test ownership label")
    removals = {"container": ("rm", "-f"), "network": ("network", "rm"), "volume": ("volume", "rm")}
    docker(*removals[kind], identifier)


def remove_owned_resources(resources: list[tuple[str, str]], token: str) -> None:
    errors = []
    for kind, identifier in resources:
        try:
            owned_remove(kind, identifier, token)
        except Exception as exc:
            errors.append(exc)
    if errors:
        raise ExceptionGroup("Could not remove every disposable test resource", errors)


def validate_routing(executor_image: str, nginx_image: str, traefik_image: str) -> None:
    for image in (executor_image, nginx_image, traefik_image):
        if docker("image", "inspect", image, "--format", "{{.Os}}") != "linux":
            raise RuntimeError("Existing Linux routing images required")
    token = uuid.uuid4().hex
    network = volume = None
    containers: list[str] = []
    try:
        network = docker("network", "create", "--internal", "--label", f"{LABEL}={token}",
                         f"ref-routing-{token[:12]}")
        volume = docker("volume", "create", "--label", f"{LABEL}={token}", f"ref-routing-{token[:12]}")
        common = (
            "run", "--rm", "--read-only", "--pull=never", "--network", network,
            "--label", f"{LABEL}={token}", "--tmpfs", "/tmp:rw,exec,size=64m",
            "--mount", f"type=bind,source={ROOT},target=/workspace,readonly",
            "-w", "/workspace", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONPATH=/workspace/servidor/host-agent",
        )
        fixture = "tests/integration/fixtures/project_public_ref_routing.py"
        docker(*common, "-v", volume + ":/test", "--entrypoint", "python", executor_image,
               fixture, "prepare", "/test")
        base = ("run", "--detach", "--read-only", "--pull=never", "--network", network,
                "--label", f"{LABEL}={token}", "--tmpfs", "/tmp:rw,size=64m",
                "--tmpfs", "/var/cache/nginx:rw,size=16m", "-v", volume + ":/test:ro")
        containers.append(docker(
            *base, "--network-alias", "key-authorizer", "--entrypoint", "nginx", nginx_image,
            "-g", "daemon off;", "-c", "/test/deny-authorizer.conf",
        ))
        containers.append(docker(
            *base, "--network-alias", "supabase-nginx-technical_project",
            "-e", "FILE_SIZE_LIMIT=52428800", "-e", "SUPABASE_NETWORK_SUBNET=127.0.0.0/8",
            "-e", "PROJECT_GATEWAYS_SUBNET=127.0.0.0/8",
            "-e", "ANON_KEY_PROJETO=header.payload.sig", "-e", "SERVICE_ROLE_KEY_PROJETO=header.payload.sig",
            "-e", "API_GATEWAY_TOKEN_PROJETO=" + "b" * 64,
            "--entrypoint", "/bin/sh", nginx_image, "-c",
            "envsubst '$FILE_SIZE_LIMIT $SUPABASE_NETWORK_SUBNET $PROJECT_GATEWAYS_SUBNET $ANON_KEY_PROJETO $SERVICE_ROLE_KEY_PROJETO "
            "$API_GATEWAY_TOKEN_PROJETO' < /test/projects/technical_project/nginx/"
            "nginx_technical_project.conf > /tmp/nginx.conf && exec nginx -g 'daemon off;' -c /tmp/nginx.conf",
        ))
        containers.append(docker(
            *base, "--network-alias", "router", "--mount",
            f"type=bind,source={ROOT / 'servidor/traefik/plugins-local'},target=/plugins-local,readonly",
            "-w", "/", traefik_image, "--configFile=/test/traefik.yml",
        ))
        try:
            print(docker(*common, "--entrypoint", "python", executor_image, fixture, "verify"))
        except RuntimeError:
            for identifier in containers:
                print(docker("logs", "--tail", "20", identifier))
            raise
    finally:
        resources = [("container", identifier) for identifier in reversed(containers)]
        if network:
            resources.append(("network", network))
        if volume:
            resources.append(("volume", volume))
        remove_owned_resources(resources, token)


def validate_studio(studio_nginx_image: str) -> None:
    if docker("image", "inspect", studio_nginx_image, "--format", "{{.Os}}") != "linux":
        raise RuntimeError("Existing Linux Studio gateway image required")
    print(docker(
        "run", "--rm", "--read-only", "--pull=never", "--network", "none",
        "--label", f"{LABEL}={uuid.uuid4().hex}", "--tmpfs", "/tmp:rw,exec,size=128m",
        "--mount", f"type=bind,source={ROOT},target=/workspace,readonly",
        "-e", "SERVER_DOMAIN=http://127.0.0.1:19842",
        "-e", "STUDIO_GATEWAY_HMAC_SECRET=fixture-hmac-secret-not-an-installation-key",
        "-e", "PROJECTS_API_HMAC_SECRET=fixture-projects-secret-not-an-installation-key",
        "--entrypoint", "resty", studio_nginx_image,
        "/workspace/tests/integration/fixtures/studio_public_ref.lua",
    ))
    print(docker(
        "run", "--rm", "--read-only", "--pull=never", "--network", "none",
        "--label", f"{LABEL}={uuid.uuid4().hex}", "--tmpfs", "/tmp:rw,exec,size=128m",
        "--mount", f"type=bind,source={ROOT},target=/workspace,readonly",
        "-e", "SERVER_DOMAIN=http://127.0.0.1:19853",
        "-e", "STUDIO_GATEWAY_HMAC_SECRET=fixture-hmac-secret-not-an-installation-key",
        "--entrypoint", "resty", studio_nginx_image,
        "/workspace/tests/integration/fixtures/studio_content_gateway.lua",
    ))


def execute(executor_image: str, postgres_image: str, redis_image: str = "redis:8.8.6-alpine3.23") -> None:
    for image in (executor_image, postgres_image, redis_image):
        if docker("image", "inspect", image, "--format", "{{.Os}}") != "linux":
            raise RuntimeError("Existing Linux images required; no automatic pull/build")
    token = uuid.uuid4().hex
    network_id = database_id = redis_id = None
    try:
        network_id = docker(
            "network", "create", "--internal", "--label", f"{LABEL}={token}",
            f"public-ref-test-{token[:12]}",
        )
        password = secrets.token_hex(24)
        access_redis_password = secrets.token_hex(32)
        hmac_redis_password = secrets.token_hex(32)
        while hmac_redis_password == access_redis_password:
            hmac_redis_password = secrets.token_hex(32)
        redis_id = docker(
            "run", "--detach", "--pull=never", "--name", f"public-ref-redis-{token[:12]}",
            "--label", f"{LABEL}={token}", "--network", network_id, "--network-alias", "traffic-redis",
            "--tmpfs", "/tmp:rw,size=16m", "--tmpfs", "/data:rw,size=64m",
            "-e", f"ACCESS_RATE_REDIS_PASSWORD={access_redis_password}",
            "-e", f"INTERNAL_HMAC_REDIS_PASSWORD={hmac_redis_password}",
            "--mount", f"type=bind,source={ROOT / 'servidor/traffic-redis/start.sh'},target=/start-traffic.sh,readonly",
            "--entrypoint", "/bin/sh", redis_image, "/start-traffic.sh",
        )
        redis_deadline = time.monotonic() + 60
        while True:
            ready = subprocess.run(
                ["docker", "exec", "-e", f"REDISCLI_AUTH={access_redis_password}", redis_id, "redis-cli", "ping"],
                capture_output=True, text=True,
            )
            if ready.returncode == 0 and ready.stdout.strip() == "PONG":
                break
            if time.monotonic() >= redis_deadline:
                raise RuntimeError("Disposable traffic-redis did not become ready")
            time.sleep(0.5)
        database_id = docker(
            "run", "--detach", "--pull=never", "--name", f"public-ref-db-{token[:12]}",
            "--label", f"{LABEL}={token}", "--network", network_id, "--network-alias", "db",
            "--tmpfs", "/var/lib/postgresql/data:rw,size=256m",
            "--tmpfs", "/var/run/postgresql:rw,size=16m",
            "-e", f"POSTGRES_PASSWORD={password}", postgres_image,
        )
        deadline = time.monotonic() + 60
        while True:
            ready = subprocess.run(
                ["docker", "exec", database_id, "pg_isready", "-U", "postgres"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Disposable PostgreSQL did not become ready")
            time.sleep(1)
        common = (
            "run", "--rm", "--pull=never", "--read-only", "--label", f"{LABEL}={token}",
            "--network", network_id, "--tmpfs", "/tmp:rw,exec,size=64m",
            "--mount", f"type=bind,source={ROOT},target=/workspace,readonly",
            "-w", "/workspace", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONPATH=/workspace/servidor/api-internal",
        )
        print(docker(
            *common, "--entrypoint", "python", executor_image,
            "-m", "unittest", "discover", "-s", "tests/smoke",
            "-p", "test_project_public_ref*.py", "-v",
        ))
        print(docker(
            *common, "--entrypoint", "python", executor_image,
            "-m", "unittest", *(f"tests.smoke.{name}" for name in STUDIO_CONTRACT_TESTS),
        ))
        for name in ISOLATED_CONTRACT_TESTS:
            print(docker(
                *common, "--entrypoint", "python", executor_image,
                "-m", "unittest", f"tests.smoke.{name}",
            ))
        print(docker(
            *common, "--entrypoint", "python", executor_image,
            "-m", "unittest", "discover", "-s", "tests/smoke",
            "-p", "test_control_plane_migrations.py", "-v",
        ))
        print(docker(
            *common, "-e", f"DB_DSN=postgresql://postgres:{password}@db:5432/postgres",
            "--entrypoint", "python", executor_image,
            "tests/integration/fixtures/project_public_ref.py",
        ))
        print(docker(
            *common, "-e", f"DB_DSN=postgresql://postgres:{password}@db:5432/postgres",
            "--entrypoint", "python", executor_image,
            "tests/integration/fixtures/job_watch.py",
        ))
        print(docker(
            *common, "-e", f"DB_DSN=postgresql://postgres:{password}@db:5432/postgres",
            "--entrypoint", "python", executor_image,
            "tests/integration/fixtures/client_configuration.py",
        ))
        print(docker(
            *common, "-e", f"CONTROL_PLANE_TEST_DSN=postgresql://postgres:{password}@db:5432/postgres",
            "-e", f"INTERNAL_HMAC_REDIS_PASSWORD={hmac_redis_password}",
            "--entrypoint", "python", executor_image,
            "-m", "unittest", "discover", "-s", "tests/smoke",
            "-p", "test_authorization_behavior.py", "-v",
        ))
    finally:
        resources = []
        if redis_id:
            resources.append(("container", redis_id))
        if database_id:
            resources.append(("container", database_id))
        if network_id:
            resources.append(("network", network_id))
        remove_owned_resources(resources, token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor-image", required=True)
    parser.add_argument("--postgres-image", required=True)
    parser.add_argument("--redis-image", default="redis:8.8.6-alpine3.23")
    parser.add_argument("--routing", action="store_true")
    parser.add_argument("--nginx-image")
    parser.add_argument("--traefik-image")
    parser.add_argument("--studio-nginx-image")
    args = parser.parse_args()
    execute(args.executor_image, args.postgres_image, args.redis_image)
    if args.studio_nginx_image:
        validate_studio(args.studio_nginx_image)
    if args.routing:
        if not args.nginx_image or not args.traefik_image:
            parser.error("--routing requires --nginx-image and --traefik-image")
        validate_routing(args.executor_image, args.nginx_image, args.traefik_image)
