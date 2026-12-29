"""Contrato estatico das variaveis de ambiente da plataforma.

Compara o que os `.env.example` declaram com o que o codigo realmente
consome (Python, Compose, Lua), valida higiene de valores (placeholders
restantes, espacos, subnet/gateway, labels do Traefik) e, opcionalmente,
roda `docker compose config -q` nos arquivos Compose da plataforma.

Uso:
    python3 tools/check-env-contract.py [--compose] [--env-file DIR]

Sem `--compose`, nao precisa de Docker nem de `.env` gerados: e puro
estatico e roda no CI. Com `--compose`, valida a interpolacao real dos
Composes com env-files sinteticos isolados (erro se Docker estiver ausente).
"""

from __future__ import annotations

import ipaddress
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

EXAMPLE_FILES = [
    "servidor/.env.example",
    "servidor/.analytics.env.example",
    "servidor/.storage.env.example",
    "studio/.env.example",
    "studio/.analytics.env.example",
]

REAL_FILES = [
    "servidor/.env",
    "servidor/.analytics.env",
    "servidor/.storage.env",
    "studio/.env",
    "studio/.analytics.env",
]

PYTHON_SCAN_DIRS = [
    "servidor/api-internal/app",
    "servidor/host-agent/hostagent",
    "servidor/traefik",
    "servidor/key-authorizer",
    "servidor/client-configuration",
    "servidor/template-service",
    "servidor/edge-bundler",
    "tools",
]

COMPOSE_FILES = [
    "servidor/docker-compose.yml",
    "servidor/docker-compose-api.yml",
    "servidor/traefik/docker-compose.yml",
    "studio/docker-compose.yml",
]

LUA_SCAN_DIR = "studio/nginx/lua"

SETUP_SCRIPT = "setup.sh"

KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
PY_GETENV_RE = re.compile(r"os\.getenv\(\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']\s*[,)]")
PY_ENVIRON_INDEX_RE = re.compile(r"os\.environ\[\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']\s*\]")
PY_ENVIRON_GET_RE = re.compile(r"os\.environ\.get\(\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']\s*[,)]")
COMPOSE_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)[^}]*\}")
ENV_ASSIGN_RE = re.compile(r"^\s*(?:-\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*[:=]")
PLACEHOLDER_TOKEN_RE = re.compile(r"<[^<>\s]+>")

KNOWN_OPTIONAL = {
    "MAILER_TEMPLATE_URL": "default interno http://template-service:18020 no adapter de templates",
    "EDGE_BUNDLER_URL": "default interno http://edge-bundler:18030 no cliente RPC do bundler",
    "EDGE_BUNDLER_TIMEOUT_SECONDS": "timeout opcional de bundling (padrao 60s) em edge_bundler.py",
    "EDGE_BUNDLER_MAX_ESZIP_BYTES": "limite maximo opcional de tamanho ESZIP em edge_bundler.py",
    "EDGE_DB_HOST": "hostname do Postgres na rede isolada functions-db (padrao supabase-db)",
    "FUNCTIONS_TENANT_TEST_URL": "harness sintetico obrigatorio em run_functions_security_tests.py, nunca runtime",
    "FUNCTIONS_PROJECTION_TEST_DIR": "diretorio sintetico do mesmo harness, nunca runtime",
    "CONTROL_PLANE_TEST_DSN": "DSN descartavel gerado pelo runner obrigatorio de seguranca, nunca runtime",
    "TENANT_SQL_TEST_ADMIN_DSN": "cluster exclusivo do runner de seguranca SQL, nunca runtime",
    "STUDIO_DIRECTORY_TEST_URL": "OpenResty sintetico do runner de seguranca, nunca runtime",
    "ANALYTICS_INTERNAL_URL": "default em runtime_config.py",
    "INTERNAL_HMAC_NONCE_STORE_PATH": "default /var/lib/projects-api/hmac-nonces.zst em runtime_config.py",
    "INTERNAL_HMAC_BODY_SPOOL_BYTES": "limiar opcional de spool em disco para corpos grandes no middleware HMAC (padrao 1 MiB)",
    "DB_DSN": "computado no environment do Compose",
    "DB_POOL_TOTAL_MAX": "orcamento opcional de conexoes asyncpg por container (padrao 32 em key-authorizer e 10 em client-configuration)",
    "LEGACY_FERNET_SECRET": "migracao opt-in (migrate_project_secrets.py)",
    "META_ADMIN_DSN": "computado no environment do Compose",
    "PG_META_ALLOWED_HOSTS": "default em runtime_config.py + Compose",
    "PG_META_INTERNAL_URL": "default em runtime_config.py",
    "PLATFORM_LOAD_ANON_KEY": "ferramenta manual (platform_load_probe.py)",
    "PLATFORM_LOAD_SERVICE_KEY": "ferramenta manual (platform_load_probe.py)",
    "REALTIME_INTERNAL_URL": "default em runtime_config.py",
    "STUDIO_CACHE_INVALIDATION_URL": "default em runtime_config.py",
    "SUPAVISOR_INTERNAL_URL": "default em runtime_config.py",
    "UVICORN_WORKERS": "override opcional de workers Uvicorn por container (padrao automatico por CPU e pool em start.py)",
    "DOCKER_HOST": "endpoint do daemon Docker descartavel do harness run_isolated_lifecycle_tests.py, nunca runtime",
    "PG_META_PREVIOUS_CRYPTO_KEYS": "chaves anteriores opcionais separadas por virgula para rotacao dual-key do postgres-meta",
    "STUDIO_SERVICE_KEY_PREVIOUS_ENCRYPTION_KEYS": "chaves Fernet anteriores opcionais separadas por virgula para rotacao dual-key de transporte",
    "STUDIO_GATEWAY_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC do gateway",
    "PROJECTS_API_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC da Projects API",
    "NGINX_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao de tokens do Studio",
    "ASSISTANT_EXECUTION_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na prova de execucao do assistente",
    "EDGE_BUNDLER_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC do edge-bundler",
    "HOST_AGENT_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC do host-agent",
    "ACCESS_ADMISSION_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao de admissao do key-authorizer",
    "STUDIO_ANALYTICS_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC de analytics",
    "INTERNAL_HMAC_SECRET_PREVIOUS": "segredos anteriores opcionais separados por virgula na verificacao HMAC interna de push",
    "TLS_AUTO_RENEWAL_INTERVAL_SECONDS": "intervalo em segundos da verificacao automatica de renovacao TLS privada no host-agent (padrao 21600, 0 desabilita)",
    "ACCESS_RATE_REDIS_USERNAME": "usuario ACL opcional do Redis de admissao (padrao key_authorizer)",
    "ARGON2_SALT_HEX": "injetada internamente no subprocesso luajit por argon2_password.lua",
    "DEFAULT_ORGANIZATION_SLUG": "default default-org-slug em studio/nginx/lua/studio_compat/mock_organizations.lua",
    "EDGE_BUNDLER_ALLOWED_REGISTRIES": "allowlist publica opcional de registries em servidor/edge-bundler/server.py",
    "EDGE_BUNDLER_ALLOW_LOOPBACK_FOR_TESTS": "flag exclusiva de testes em servidor/edge-bundler/server.py",
    "EDGE_BUNDLER_BLOCKED_CIDRS": "blocklist CIDR adicional opcional em servidor/edge-bundler/server.py",
    "EDGE_BUNDLER_CONCURRENCY": "override opcional de concorrencia em servidor/edge-bundler/server.py",
    "EDGE_BUNDLER_PORT": "porta opcional do servidor HTTP do edge-bundler (padrao 18030)",
    "EDGE_BUNDLER_PRIVATE_REGISTRY_HOSTS": "allowlist opcional de registries privados em servidor/edge-bundler/server.py",
    "EDGE_FUNCTIONS_BUNDLER_BIN": "override opcional do binario edge-runtime em servidor/edge-bundler/server.py",
    "EDGE_FUNCTIONS_BUNDLER_CACHE_DIR": "override opcional do diretorio de cache em servidor/edge-bundler/server.py",
    "EDGE_FUNCTIONS_RUNTIME_URL": "default http://functions:9000 em studio_edge_functions.py",
    "EDGE_FUNCTION_SCHEDULE_POLL_SECONDS": "default 15 em studio_edge_functions.py",
    "HOST_AGENT_ROOT": "injetada pela unit systemd supabase-host-agent.service",
    "MAILER_ENGINE_CONCURRENCY": "override opcional de concorrencia em servidor/template-service/service.py",
    "MAILER_TEMPLATE_CACHE_SECONDS": "default 60 em servidor/template-service/service.py",
    "MAILER_TEMPLATE_ENGINE": "default /usr/local/bin/template-engine em servidor/template-service/service.py",
    "PATH": "variavel padrao do sistema operacional propagada para o subprocesso bundler",
    "ARGON2_MAX_CONCURRENCY": "override opcional de concorrencia em argon2_password.lua (encaminhada por nginx.conf)",
    "ARGON2_WAIT_TIMEOUT_MS": "override opcional de timeout de fila em argon2_password.lua (encaminhada por nginx.conf)",
    "SERVICE_KEY_HTTP_TIMEOUT_MS": "override opcional de timeout HTTP em get_service_key.lua (padrao 3000ms, encaminhada por nginx.conf)",
    "STORAGE_JSON_REWRITE_MAX_BYTES": "override opcional em storage_body_filter.lua e storage_header_filter.lua (encaminhada por nginx.conf)",
    "VECTOR_INDEX_LOOKUP_CONCURRENCY": "override opcional em storage_vector_platform.lua (encaminhada por nginx.conf)",
}

REAL_FILE_PASS_ALLOWLIST = {
    "TRAEFIK_ACME_EMAIL": "exigido apenas com TRAEFIK_TLS_MODE=acme",
}

REQUIRED_IN_REAL_ENV = [
    "PROJECT_SECRETS_MASTER_KEY",
    "PG_META_CRYPTO_KEY",
    "IMGPROXY_KEY",
    "IMGPROXY_SALT",
    "STUDIO_SERVICE_KEY_ENCRYPTION_KEY",
    "NGINX_HMAC_SECRET",
    "STUDIO_GATEWAY_HMAC_SECRET",
    "PROJECTS_API_HMAC_SECRET",
    "ASSISTANT_EXECUTION_HMAC_SECRET",
    "EDGE_BUNDLER_HMAC_SECRET",
    "LOGFLARE_PRIVATE_ACCESS_TOKEN",
    "HOST_AGENT_HMAC_SECRET",
    "ACCESS_ADMISSION_SECRET",
    "ACCESS_RATE_REDIS_PASSWORD",
    "ACCESS_ADMIN_CIDRS",
]

OPTIONAL_EMPTY_IN_REAL_ENV = {
    "PROJECT_SECRETS_PREVIOUS_MASTER_KEYS",
    "FUNCTIONS_SUPABASE_ANON_KEY",
    "FUNCTIONS_SUPABASE_SERVICE_ROLE_KEY",
    "ACCESS_TRUSTED_PROXY_CIDRS",
}


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warning(self, message: str) -> None:
        self.warnings.append(message)

    def render(self) -> int:
        for message in self.errors:
            print(f"ERROR: {message}")
        for message in self.warnings:
            print(f"WARNING: {message}")
        print(
            f"env-contract: {len(self.errors)} error(s), "
            f"{len(self.warnings)} warning(s)"
        )
        return 1 if self.errors else 0


def parse_env_file(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = KEY_RE.match(line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def load_declared() -> dict[str, list[str]]:
    declared: dict[str, list[str]] = {}
    for relative in EXAMPLE_FILES:
        path = ROOT / relative
        for key in parse_env_file(path):
            declared.setdefault(key, []).append(relative)
    return declared


def scan_python() -> set[str]:
    names: set[str] = set()
    for relative in PYTHON_SCAN_DIRS:
        base = ROOT / relative
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            names.update(PY_GETENV_RE.findall(text))
            names.update(PY_ENVIRON_INDEX_RE.findall(text))
            names.update(PY_ENVIRON_GET_RE.findall(text))
    return names


def scan_compose_vars() -> set[str]:
    names: set[str] = set()
    for relative in COMPOSE_FILES:
        path = ROOT / relative
        if path.is_file():
            names.update(COMPOSE_VAR_RE.findall(path.read_text(encoding="utf-8")))
    return names


def scan_compose_defined() -> set[str]:
    names: set[str] = set()
    for relative in COMPOSE_FILES:
        path = ROOT / relative
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            match = ENV_ASSIGN_RE.match(line)
            if match:
                names.add(match.group(1))
    return names


def scan_lua() -> set[str]:
    names: set[str] = set()
    base = ROOT / LUA_SCAN_DIR
    if not base.is_dir():
        return names
    for path in base.rglob("*.lua"):
        names.update(PY_GETENV_RE.findall(path.read_text(encoding="utf-8")))
    return names


def check_parity(report: Report) -> None:
    declared = load_declared()
    python_names = scan_python()
    lua_names = scan_lua()
    compose_names = scan_compose_vars()
    compose_defined = scan_compose_defined()
    known = set(declared) | compose_defined | set(KNOWN_OPTIONAL)
    for name in sorted(python_names - known):
        report.error(
            f"Python consome {name} mas nenhuma fonte declara "
            "(adicione ao .env.example ou a KNOWN_OPTIONAL)"
        )
    for name in sorted(lua_names - known):
        report.error(
            f"Lua consome {name} mas nenhuma fonte declara "
            "(adicione ao .env.example ou a KNOWN_OPTIONAL)"
        )
    for name in sorted(compose_names - set(declared) - compose_defined):
        report.error(
            f"Compose interpola {name} mas nenhum .env.example declara"
        )
    setup_text = (ROOT / SETUP_SCRIPT).read_text(encoding="utf-8")
    if "tools/configure_access_runtime.py" in setup_text:
        setup_text += (ROOT / "tools/configure_access_runtime.py").read_text(encoding="utf-8")
    pass_keys: set[str] = set()
    for relative in EXAMPLE_FILES:
        for line in (ROOT / relative).read_text(encoding="utf-8").splitlines():
            if line.endswith("=pass"):
                pass_keys.add(line[:-len("=pass")])
    for key in sorted(pass_keys):
        if key not in setup_text:
            report.warning(
                f"{key}=pass no example sem geracao no setup.sh "
                "(intencional? documente ou gere)"
            )


def check_example_hygiene(report: Report) -> None:
    for relative in EXAMPLE_FILES:
        path = ROOT / relative
        for lineno, raw in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=" not in raw:
                report.error(f"{relative}:{lineno}: linha sem '=': {raw!r}")
                continue
            key, _, value = raw.partition("=")
            if key != key.strip() or " " in key:
                report.error(
                    f"{relative}:{lineno}: chave com espaco: {key!r}"
                )
            if value != value.strip():
                report.error(
                    f"{relative}:{lineno}: valor com espaco nas bordas: "
                    f"{key}={value!r}"
                )


def _cidr_list(value: str, *, allow_placeholders: bool) -> list[str]:
    problems: list[str] = []
    items = [item.strip() for item in value.split(",") if item.strip()]
    if not items:
        problems.append("lista vazia")
    for item in items:
        if allow_placeholders and PLACEHOLDER_TOKEN_RE.search(item):
            continue
        candidate = item.split("/")[0]
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            problems.append(f"IP/CIDR invalido: {item!r}")
            continue
        if "/" in item:
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                problems.append(f"CIDR invalido: {item!r}")
    return problems


def check_network(report: Report, values: dict[str, str], origin: str) -> None:
    subnet_raw = values.get("SUPABASE_NETWORK_SUBNET", "")
    gateway_raw = values.get("SUPABASE_NETWORK_GATEWAY", "")
    ip_range_raw = values.get("SUPABASE_NETWORK_IP_RANGE", "")
    if not subnet_raw or PLACEHOLDER_TOKEN_RE.search(subnet_raw):
        return
    try:
        subnet = ipaddress.ip_network(subnet_raw.strip(), strict=False)
    except ValueError:
        report.error(f"{origin}: SUPABASE_NETWORK_SUBNET invalida: {subnet_raw!r}")
        return
    if gateway_raw and not PLACEHOLDER_TOKEN_RE.search(gateway_raw):
        try:
            gateway = ipaddress.ip_address(gateway_raw.strip())
        except ValueError:
            report.error(
                f"{origin}: SUPABASE_NETWORK_GATEWAY invalido: {gateway_raw!r}"
            )
        else:
            if gateway not in subnet:
                report.error(
                    f"{origin}: gateway {gateway} fora da subnet {subnet}"
                )
    if ip_range_raw and not PLACEHOLDER_TOKEN_RE.search(ip_range_raw):
        try:
            ip_range = ipaddress.ip_network(ip_range_raw.strip(), strict=False)
        except ValueError:
            report.error(
                f"{origin}: SUPABASE_NETWORK_IP_RANGE invalido: {ip_range_raw!r}"
            )
        else:
            if isinstance(subnet, ipaddress.IPv4Network):
                contained = isinstance(
                    ip_range, ipaddress.IPv4Network
                ) and ip_range.subnet_of(subnet)
            else:
                contained = isinstance(
                    ip_range, ipaddress.IPv6Network
                ) and ip_range.subnet_of(subnet)
            if not contained:
                report.error(
                    f"{origin}: ip-range {ip_range} fora da subnet {subnet}"
                )
    allowed = values.get("PROJECTS_API_ALLOWED_IP_RANGES", "")
    if allowed:
        for problem in _cidr_list(
            allowed, allow_placeholders=origin.endswith(".example")
        ):
            report.error(f"{origin}: PROJECTS_API_ALLOWED_IP_RANGES: {problem}")
    gateways_subnet_raw = values.get("PROJECT_GATEWAYS_SUBNET", "")
    if gateways_subnet_raw and not PLACEHOLDER_TOKEN_RE.search(gateways_subnet_raw):
        try:
            ipaddress.ip_network(gateways_subnet_raw.strip(), strict=False)
        except ValueError:
            report.error(
                f"{origin}: PROJECT_GATEWAYS_SUBNET invalida: {gateways_subnet_raw!r}"
            )


def check_traefik_labels(report: Report) -> None:
    for relative in COMPOSE_FILES:
        path = ROOT / relative
        if not path.is_file():
            continue
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            if "traefik.http." not in line:
                continue
            if line.count("`") % 2:
                report.error(
                    f"{relative}:{lineno}: crases desbalanceadas em label: "
                    f"{line.strip()[:100]}"
                )
            for host in re.findall(r"`([^`]*)`", line):
                if host != host.strip():
                    report.error(
                        f"{relative}:{lineno}: hostname com espaco: {host!r}"
                    )
                if "," in host:
                    report.error(
                        f"{relative}:{lineno}: virgula dentro de hostname: "
                        f"{host!r}"
                    )


def check_real_files(
    report: Report, real_files: list[str] | None = None
) -> None:
    targets = real_files if real_files is not None else REAL_FILES
    missing = [r for r in targets if not (ROOT / r).is_file()]
    if missing:
        report.warning(
            "arquivos .env reais ausentes (setup.sh ainda nao rodou?): "
            + ", ".join(missing)
        )
        return
    merged: dict[str, str] = {}
    for relative in targets:
        values = parse_env_file(ROOT / relative)
        for key, value in values.items():
            merged.setdefault(key, value)
        for key in REQUIRED_IN_REAL_ENV:
            if relative != "servidor/.env" and key in (
                "PROJECT_SECRETS_MASTER_KEY",
                "PG_META_CRYPTO_KEY",
                "IMGPROXY_KEY",
                "IMGPROXY_SALT",
                "STUDIO_SERVICE_KEY_ENCRYPTION_KEY",
                "NGINX_HMAC_SECRET",
                "HOST_AGENT_HMAC_SECRET",
                "ASSISTANT_EXECUTION_HMAC_SECRET",
                "EDGE_BUNDLER_HMAC_SECRET",
            ):
                continue
            if key in values and (
                not values[key].strip() or values[key].strip() == "pass"
            ) and key not in REAL_FILE_PASS_ALLOWLIST:
                report.error(
                    f"{relative}: {key} vazio ou placeholder apos setup"
                )
        if relative == "studio/.env" and "ASSISTANT_EXECUTION_HMAC_SECRET" in values:
            report.error(
                "studio/.env: ASSISTANT_EXECUTION_HMAC_SECRET nao pode constar em studio/.env"
            )
        if relative == "studio/.env" and "EDGE_BUNDLER_HMAC_SECRET" in values:
            report.error(
                "studio/.env: EDGE_BUNDLER_HMAC_SECRET nao pode constar em studio/.env"
            )
        for key, value in values.items():
            if key in OPTIONAL_EMPTY_IN_REAL_ENV:
                continue
            if value != value.strip():
                report.error(
                    f"{relative}: {key} com espaco nas bordas: {value!r}"
                )
            if PLACEHOLDER_TOKEN_RE.search(value):
                report.error(
                    f"{relative}: {key} com placeholder nao substituido: "
                    f"{value!r}"
                )
            if value.strip() == "pass" and key not in REAL_FILE_PASS_ALLOWLIST:
                report.error(f"{relative}: {key}=pass apos setup")
    check_network(report, merged, "real .env files")


def _example_env_for_compose(relative: str, tmpdir: pathlib.Path) -> pathlib.Path:
    values = parse_env_file(ROOT / relative)
    default_by_key = {
        "DOCKER_DESKTOP_WSL_HOST": "127.0.0.1",
    }
    lines = [
        f"{key}={value if value.strip() else default_by_key.get(key, 'dummy')}"
        for key, value in values.items()
    ]
    target = tmpdir / pathlib.Path(relative).name.removesuffix(".example")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def check_compose_profiles(report: Report) -> None:
    import tempfile

    docker = shutil.which("docker")
    if docker is None:
        report.error("docker ausente: validacao Compose obrigatoria nao executada")
        return
    combos = [
        (["servidor/docker-compose.yml"], "servidor/.env.example"),
        (["servidor/docker-compose.yml", "servidor/docker-compose.desktop-wsl.yml"], "servidor/.env.example"),
        (["servidor/docker-compose-api.yml"], "servidor/.env.example"),
        (["servidor/traefik/docker-compose.yml"], "servidor/.env.example"),
        (["servidor/traefik/docker-compose.yml", "servidor/traefik/docker-compose.desktop-wsl.yml"], "servidor/.env.example"),
        (["studio/docker-compose.yml"], "studio/.env.example"),
        (["studio/docker-compose.yml", "studio/docker-compose.desktop-wsl.yml"], "studio/.env.example"),
        (["studio/docker-compose.yml", "studio/docker-compose.maintenance.yml"], "studio/.env.example"),
    ]
    with tempfile.TemporaryDirectory(prefix="env-contract-") as tmp:
        tmpdir = pathlib.Path(tmp)
        for files, env in combos:
            # Compose resolves service env_file relative to its project dir.
            # Never read installation secrets or generate files in that tree.
            project_dir = tmpdir / pathlib.Path(files[0]).parent
            project_dir.mkdir(parents=True, exist_ok=True)
            env_file = _example_env_for_compose(env, project_dir)
            env_root = pathlib.Path(env).parent
            auxiliaries = {
                "servidor": (".analytics.env.example", ".storage.env.example"),
                "studio": (".analytics.env.example",),
            }[env_root.as_posix()]
            for name in auxiliaries:
                _example_env_for_compose((env_root / name).as_posix(), project_dir)
            cmd = [docker, "compose", "--project-directory", str(project_dir),
                   "--env-file", str(env_file)]
            for relative in files:
                cmd += ["-f", str(ROOT / relative)]
            cmd += ["config", "-q"]
            try:
                completed = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                report.error(f"compose {'+'.join(files)}: falha ao executar: {exc}")
                continue
            if completed.returncode != 0:
                report.error(
                    f"compose {'+'.join(files)}: config -q falhou: "
                    f"{completed.stderr.strip()[:500]}"
                )


def main() -> int:
    report = Report()
    check_parity(report)
    check_example_hygiene(report)
    for relative in EXAMPLE_FILES:
        values = parse_env_file(ROOT / relative)
        check_network(report, values, relative)
    check_traefik_labels(report)
    check_real_files(report)
    if "--compose" in sys.argv[1:]:
        check_compose_profiles(report)
    return report.render()


if __name__ == "__main__":
    raise SystemExit(main())
