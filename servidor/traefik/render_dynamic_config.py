#!/usr/bin/env python3
"""Renderiza a configuracao dinamica completa do Traefik sem consultar Docker."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import uuid


PROJECT_RE = re.compile(r"^[a-z_][a-z0-9_]{2,39}$")
PUBLIC_REF_RE = re.compile(r"[a-z]{20}\Z", re.ASCII)

TRUE_VALUES = {"1", "true", "yes", "on"}
TLS_MODES = {"file", "acme"}
TLS_CERT_NAME = "tls.crt"
TLS_KEY_NAME = "tls.key"
CONTAINER_CERT_DIR = "/certs/traefik"


def parse_bool(key: str, raw: str) -> bool:
    value = (raw or "").strip().lower()
    if not value:
        return False
    if value in TRUE_VALUES:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(
        f"{key} deve ser booleano (true/false); recebido: {raw!r}"
    )


def resolve_tls_settings(settings: dict[str, str], cert_dir: pathlib.Path | None) -> dict[str, object]:
    enable = parse_bool("TRAEFIK_ENABLE_TLS", settings.get("TRAEFIK_ENABLE_TLS", "false"))
    proto = (settings.get("SERVER_PROTO", "") or "").strip().lower()
    if proto == "https" and not enable:
        raise ValueError(
            "SERVER_PROTO=https exige TRAEFIK_ENABLE_TLS=true; recusando gerar "
            "configuracao sem routers TLS."
        )
    https_port = (settings.get("TRAEFIK_HTTPS_PORT", "443") or "").strip()
    if not https_port.isdigit():
        raise ValueError("TRAEFIK_HTTPS_PORT deve ser numerica")
    mode = (settings.get("TRAEFIK_TLS_MODE", "file") or "file").strip().lower() or "file"
    if mode not in TLS_MODES:
        raise ValueError(f"TRAEFIK_TLS_MODE deve ser um de {sorted(TLS_MODES)}; recebido: {mode!r}")
    tls_block: list[str] = []
    if enable:
        if mode == "acme":
            email = (settings.get("TRAEFIK_ACME_EMAIL", "") or "").strip()
            if not email or email.lower() == "pass":
                raise ValueError(
                    "TRAEFIK_ACME_EMAIL ausente ou placeholder; obrigatorio no modo acme."
                )
            tls_block = ["      tls:", "        certResolver: letsencrypt"]
        else:
            base = cert_dir if cert_dir is not None else pathlib.Path(CONTAINER_CERT_DIR)
            cert_file = base / TLS_CERT_NAME
            key_file = base / TLS_KEY_NAME
            missing = [str(item) for item in (cert_file, key_file) if not item.is_file()]
            if missing:
                raise ValueError(
                    "TRAEFIK_TLS_MODE=file exige "
                    f"{TLS_CERT_NAME} e {TLS_KEY_NAME} em {base}; ausentes: {missing}"
                )
            tls_block = ["      tls: {}"]
    return {
        "enable": enable,
        "mode": mode,
        "https_port": https_port,
        "tls_block": tls_block,
    }


def read_env(path: pathlib.Path, *, strict_identity: bool = False) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        normalized_key = key.strip().removeprefix("export ").strip()
        if strict_identity and normalized_key in {"PROJECT_ID", "PROJECT_UUID", "PROJECT_PUBLIC_REF"}:
            if raw_line != f"{normalized_key}={value}" or value != value.strip() or '"' in value or "'" in value:
                raise ValueError(f"{normalized_key} nao canonico em {path}")
        if key.strip() in values:
            raise ValueError(f"Atribuicao duplicada em {path}: {key.strip()}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def yaml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_cidr_list(raw: str, *, strict_proxy: bool) -> list[str]:
    entries = [item.strip() for item in (raw or "").split(",") if item.strip()]
    result: list[str] = []
    for value in entries:
        network = ipaddress.ip_network(value, strict=True if strict_proxy else False)
        if isinstance(network, ipaddress.IPv6Network) and network.network_address.ipv4_mapped:
            if strict_proxy:
                raise ValueError("Proxy IPv4 mapeado exige notacao IPv4")
            raise ValueError("Allowlist IPv4 mapeado exige notacao IPv4")
        if network.prefixlen == 0:
            if strict_proxy:
                raise ValueError("Proxy trust irrestrito recusado")
            raise ValueError("Allowlist irrestrita recusada")
        result.append(str(network))
    return result


def guard_settings_from_env(settings: dict[str, str]) -> dict[str, object]:
    allowlist = parse_cidr_list(settings.get("TRAEFIK_GUARD_ALLOWLIST", ""), strict_proxy=False)
    return {
        "mode": settings.get("TRAEFIK_GUARD_PROJECT_MODE", "enforce"),
        "cleanupInterval": settings.get("TRAEFIK_GUARD_CLEANUP_INTERVAL", "5m"),
        "authThreshold": settings.get("TRAEFIK_GUARD_AUTH_THRESHOLD", "12"),
        "authWindow": settings.get("TRAEFIK_GUARD_AUTH_WINDOW", "10m"),
        "authBanTime": settings.get("TRAEFIK_GUARD_AUTH_BAN_TIME", "15m"),
        "scannerThreshold": settings.get("TRAEFIK_GUARD_SCANNER_THRESHOLD", "2"),
        "scannerWindow": settings.get("TRAEFIK_GUARD_SCANNER_WINDOW", "2m"),
        "scannerBanTime": settings.get("TRAEFIK_GUARD_SCANNER_BAN_TIME", "1h"),
        "daemonSocket": settings.get("TRAEFIK_GUARD_DAEMON_SOCKET", ""),
        "syncInterval": settings.get("TRAEFIK_GUARD_SYNC_INTERVAL", "250ms"),
        "progressiveMultiplier": settings.get("TRAEFIK_GUARD_PROGRESSIVE_MULTIPLIER", "2"),
        "maxBanTime": settings.get("TRAEFIK_GUARD_MAX_BAN_TIME", "24h"),
        "offenseHistoryTTL": settings.get("TRAEFIK_GUARD_OFFENSE_HISTORY_TTL", "24h"),
        "ipv6BanPrefix": settings.get("TRAEFIK_GUARD_IPV6_BAN_PREFIX", "128"),
        "allowlist": allowlist,
    }


def _yaml_list_lines(indent: str, key: str, values: list[str]) -> list[str]:
    if not values:
        return [f"{indent}{key}: []"]
    out = [f"{indent}{key}:"]
    out.extend(f"{indent}  - {yaml_quote(item)}" for item in values)
    return out


def _replace_yaml_block_keys(
    text: str,
    middleware_name: str,
    replacements: dict[str, list[str]],
    key_indent: str = "          ",
) -> str:
    lines = text.splitlines()
    header = f"    {middleware_name}:"
    start = -1
    for idx, line in enumerate(lines):
        if line == header:
            start = idx
            break
    if start < 0:
        return text
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent_len = len(line) - len(line.lstrip(" "))
        if indent_len <= 4:
            end = idx
            break
    block = lines[start + 1 : end]
    filtered: list[str] = []
    skip_children = False
    replaced_keys: set[str] = set()
    for line in block:
        if skip_children:
            if not line.strip():
                skip_children = False
            else:
                indent_len = len(line) - len(line.lstrip(" "))
                if indent_len > len(key_indent):
                    continue
                skip_children = False
        matched_key = None
        for key in replacements:
            if line.startswith(f"{key_indent}{key}:"):
                matched_key = key
                break
        if matched_key is not None:
            if matched_key not in replaced_keys:
                filtered.extend(replacements[matched_key])
                replaced_keys.add(matched_key)
            skip_children = True
            continue
        filtered.append(line)
    for key, new_lines in replacements.items():
        if key not in replaced_keys:
            filtered.extend(new_lines)
    updated = lines[: start + 1] + filtered + lines[end:]
    trailing = "\n" if text.endswith("\n") else ""
    return "\n".join(updated) + trailing


def render_middlewares(middlewares_text: str, root_env: pathlib.Path) -> str:
    settings = read_env(root_env)
    proxy_cidrs = parse_cidr_list(settings.get("ACCESS_TRUSTED_PROXY_CIDRS", ""), strict_proxy=True)
    guard = guard_settings_from_env(settings)
    allowlist: list[str] = list(guard["allowlist"])  # type: ignore[arg-type]

    geo_replacements = {
        "trustedProxyCIDRs": _yaml_list_lines("          ", "trustedProxyCIDRs", proxy_cidrs),
        "allowlist": _yaml_list_lines("          ", "allowlist", allowlist),
    }
    guard_replacements = {
        "trustedProxyCIDRs": _yaml_list_lines("          ", "trustedProxyCIDRs", proxy_cidrs),
        "allowlist": _yaml_list_lines("          ", "allowlist", allowlist),
        "daemonSocket": [f"          daemonSocket: {yaml_quote(str(guard['daemonSocket']))}"],
        "syncInterval": [f"          syncInterval: {yaml_quote(str(guard['syncInterval']))}"],
        "progressiveMultiplier": [f"          progressiveMultiplier: {guard['progressiveMultiplier']}"],
        "maxBanTime": [f"          maxBanTime: {yaml_quote(str(guard['maxBanTime']))}"],
        "offenseHistoryTTL": [f"          offenseHistoryTTL: {yaml_quote(str(guard['offenseHistoryTTL']))}"],
        "ipv6BanPrefix": [f"          ipv6BanPrefix: {guard['ipv6BanPrefix']}"],
    }
    result = _replace_yaml_block_keys(middlewares_text, "geoblock-global", geo_replacements)
    result = _replace_yaml_block_keys(result, "supabase-guard-malicious", guard_replacements)
    return result


def render(
    root_env: pathlib.Path,
    projects_dir: pathlib.Path,
    cert_dir: pathlib.Path | None = None,
) -> str:
    settings = read_env(root_env)
    admission_secret = settings["ACCESS_ADMISSION_SECRET"]
    if not re.fullmatch(r"[a-f0-9]{64}", admission_secret):
        raise ValueError("ACCESS_ADMISSION_SECRET invalido")
    proxy_cidrs = parse_cidr_list(settings["ACCESS_TRUSTED_PROXY_CIDRS"], strict_proxy=True)
    gateway_tokens: dict[str, str] = {}
    api_port = settings.get("PROJECTS_API_PORT", "18000")
    if not api_port.isdigit():
        raise ValueError("PROJECTS_API_PORT deve ser numerica")
    allowed_ranges = [
        item.strip()
        for item in settings.get(
            "PROJECTS_API_ALLOWED_IP_RANGES", "172.50.0.0/16"
        ).split(",")
        if item.strip()
    ]
    tls = resolve_tls_settings(settings, cert_dir)
    enable_tls: bool = tls["enable"]
    tls_block: list[str] = list(tls["tls_block"])  # type: ignore[arg-type]
    entry_points = ["websecure"] if enable_tls else ["web"]

    guard = guard_settings_from_env(settings)
    guard_allowlist: list[str] = list(guard["allowlist"])  # type: ignore[arg-type]

    candidate_projects: list[tuple[str, str, str, str]] = []
    ref_counts: dict[str, int] = {}
    if projects_dir.is_dir():
        for project_dir in sorted(projects_dir.iterdir(), key=lambda path: path.name):
            if not PROJECT_RE.fullmatch(project_dir.name):
                continue
            env_path = project_dir / ".env"
            try:
                if project_dir.is_symlink() or env_path.is_symlink():
                    raise ValueError(f"Symlink de projeto recusado: {project_dir.name}")
                if not project_dir.is_dir() or not env_path.exists():
                    continue
                project_env = read_env(env_path, strict_identity=True)
                project_id = project_env.get("PROJECT_ID", "")
                project_uuid = project_env.get("PROJECT_UUID", "")
                public_ref = project_env.get("PROJECT_PUBLIC_REF", "")
                if project_id != project_dir.name or not PROJECT_RE.fullmatch(project_id):
                    raise ValueError(f"PROJECT_ID invalido: {project_dir.name}")
                try:
                    if str(uuid.UUID(project_uuid)) != project_uuid:
                        raise ValueError("UUID nao canonico")
                except ValueError as exc:
                    raise ValueError(f"PROJECT_UUID invalido: {project_id}") from exc
                if not PUBLIC_REF_RE.fullmatch(public_ref):
                    raise ValueError(f"PROJECT_PUBLIC_REF invalido: {project_id}")
                token = project_env["API_GATEWAY_TOKEN_PROJETO"]
                if not re.fullmatch(r"[a-f0-9]{64}", token):
                    raise ValueError(f"Gateway token invalido: {project_id}")
            except (ValueError, OSError, KeyError) as exc:
                print(
                    f"Projeto ignorado na renderizacao de rotas ({project_dir.name}): {exc}",
                    file=sys.stderr,
                )
                continue
            ref_counts[public_ref] = ref_counts.get(public_ref, 0) + 1
            candidate_projects.append((project_id, project_uuid, public_ref, token))

    projects: list[tuple[str, str, str]] = []
    for project_id, project_uuid, public_ref, token in candidate_projects:
        if ref_counts[public_ref] > 1:
            print(
                f"Projeto ignorado na renderizacao de rotas ({project_id}): "
                f"PROJECT_PUBLIC_REF duplicado ({public_ref})",
                file=sys.stderr,
            )
            continue
        gateway_tokens[project_id] = token
        projects.append((project_id, project_uuid, public_ref))

    lines = [
        "# Gerado por render_dynamic_config.py. Nao edite manualmente.",
        "http:",
        "  routers:",
        "    projects-api:",
        "      rule: " + yaml_quote(
            "PathPrefix(`/api/projects`) || PathPrefix(`/api/jobs`) || "
            "PathPrefix(`/api/admin`) || PathPrefix(`/api/internal/analytics`)"
        ),
        "      entryPoints:",
    ]
    lines.extend(f"        - {item}" for item in entry_points)
    if enable_tls:
        lines.extend(tls_block)
    lines.extend(
        [
            "      priority: 1000",
            "      middlewares:",
            "        - projects-api-allowlist",
            "        - api-security-chain",
            "      service: projects-api",
            "    client-configuration:",
            '      rule: "Path(`/config`) || PathPrefix(`/config/`)"',
            "      entryPoints:",
        ]
    )
    lines.extend(f"        - {item}" for item in entry_points)
    if enable_tls:
        lines.extend(tls_block)
    lines.extend([
        "      priority: 1000",
        "      middlewares:",
        "        - discovery-admission",
        "        - security-headers",
        "      service: client-configuration",
    ])
    for project_id, _, public_ref in projects:
        lines.extend(
            [
                f"    project-{project_id}:",
                f"      rule: \"Path(`/{public_ref}`) || PathPrefix(`/{public_ref}/`)\"",
                "      entryPoints:",
            ]
        )
        lines.extend(f"        - {item}" for item in entry_points)
        if enable_tls:
            lines.extend(tls_block)
        lines.extend(
            [
                "      priority: 500",
                "      middlewares:",
                "        - rate-limit",
                f"        - project-guard-{project_id}",
                f"        - project-admission-{project_id}",
                "        - security-headers",
                f"        - project-strip-{project_id}",
                f"      service: project-{project_id}",
                f"    project-{project_id}-vector-deny:",
                f"      rule: \"Path(`/{public_ref}/vector`) || PathPrefix(`/{public_ref}/vector/`)\"",
                "      entryPoints:",
            ]
        )
        lines.extend(f"        - {item}" for item in entry_points)
        if enable_tls:
            lines.extend(tls_block)
        lines.extend(
            [
                "      priority: 600",
                "      middlewares:",
                "        - hide-deny-headers",
                "        - security-headers",
                "      service: forbidden-service",
            ]
        )

    if enable_tls:
        # Router de redirecionamento: acima do http-catchall (100) para vencer o
        # catch-all, abaixo dos routers de scanner (>=1900) que devem continuar
        # respondendo em HTTP puro antes de qualquer redirecionamento.
        lines.extend(
            [
                "    force-https:",
                "      rule: \"HostRegexp(`{host:.+}`)\"",
                "      entryPoints:",
                "        - web",
                "      priority: 150",
                "      middlewares:",
                "        - force-https-redirect",
                "      service: noop@internal",
            ]
        )

    lines.extend(
        [
            "  middlewares:",
            "    projects-api-allowlist:",
            "      ipAllowList:",
            "        sourceRange:",
        ]
    )
    lines.extend(f"          - {yaml_quote(item)}" for item in allowed_ranges)
    if enable_tls:
        lines.extend(
            [
                "    force-https-redirect:",
                "      redirectScheme:",
                "        scheme: https",
                f"        port: \"{tls['https_port']}\"",
                "        permanent: true",
            ]
        )
    for project_id, project_uuid, public_ref in projects:
        lines.extend(
            [
                f"    project-guard-{project_id}:",
                "      plugin:",
                "        supabaseguard:",
                "          profile: project",
                f"          mode: {yaml_quote(str(guard['mode']))}",
                f"          scope: {yaml_quote(project_uuid)}",
                f"          cleanupInterval: {yaml_quote(str(guard['cleanupInterval']))}",
                f"          authThreshold: {guard['authThreshold']}",
                f"          authWindow: {yaml_quote(str(guard['authWindow']))}",
                f"          authBanTime: {yaml_quote(str(guard['authBanTime']))}",
                f"          scannerThreshold: {guard['scannerThreshold']}",
                f"          scannerWindow: {yaml_quote(str(guard['scannerWindow']))}",
                f"          scannerBanTime: {yaml_quote(str(guard['scannerBanTime']))}",
                f"          daemonSocket: {yaml_quote(str(guard['daemonSocket']))}",
                f"          syncInterval: {yaml_quote(str(guard['syncInterval']))}",
                f"          progressiveMultiplier: {guard['progressiveMultiplier']}",
                f"          maxBanTime: {yaml_quote(str(guard['maxBanTime']))}",
                f"          offenseHistoryTTL: {yaml_quote(str(guard['offenseHistoryTTL']))}",
                f"          ipv6BanPrefix: {guard['ipv6BanPrefix']}",
            ]
        )
        lines.extend(_yaml_list_lines("          ", "trustedProxyCIDRs", proxy_cidrs))
        lines.extend(_yaml_list_lines("          ", "allowlist", guard_allowlist))
        lines.extend(
            [
                f"    project-strip-{project_id}:",
                "      stripPrefix:",
                "        prefixes:",
                f"          - \"/{public_ref}\"",
            ]
        )

    for name, project_id in [("discovery-admission", None)] + [
        (f"project-admission-{project_id}", project_id) for project_id, _, _ in projects
    ]:
        lines.extend([
            f"    {name}:", "      plugin:", "        gatewayadmission:",
            '          evaluatorURL: "http://key-authorizer:18010/v1/admit"',
            f"          secret: {yaml_quote(admission_secret)}",
            f"          projectRef: {yaml_quote(project_id if project_id is not None else '')}",
            f"          gatewayToken: {yaml_quote(gateway_tokens[project_id] if project_id is not None else '')}",
            "          trustedProxyCIDRs:" + ("" if proxy_cidrs else " []"),
        ])
        lines.extend(f"            - {yaml_quote(value)}" for value in proxy_cidrs)

    lines.extend(
        [
            "  services:",
            "    projects-api:",
            "      loadBalancer:",
            "        servers:",
            f"          - url: \"http://projects-api:{api_port}\"",
            "    client-configuration:",
            "      loadBalancer:",
            "        servers:",
            '          - url: "http://client-configuration:18011"',
        ]
    )
    for project_id, _, _ in projects:
        lines.extend(
            [
                f"    project-{project_id}:",
                "      loadBalancer:",
                "        servers:",
                f"          - url: \"http://supabase-nginx-{project_id}:8080\"",
            ]
        )
    if enable_tls:
        # Intentionally omit curvePreferences so Traefik/Go preserves native
        # hybrid PQ key exchange (X25519MLKEM768, SecP256r1MLKEM768) with
        # classical fallback for older clients such as Flutter/Dart.
        lines.append("tls:")
        if tls["mode"] == "file":
            try:
                ipaddress.ip_address(settings.get("SERVER_URL", ""))
                literal_ip = True
            except ValueError:
                literal_ip = False
            lines.extend([
                "  certificates:",
                f"    - certFile: {yaml_quote(f'{CONTAINER_CERT_DIR}/{TLS_CERT_NAME}')}",
                f"      keyFile: {yaml_quote(f'{CONTAINER_CERT_DIR}/{TLS_KEY_NAME}')}",
                "  options:",
                "    default:",
                "      minVersion: VersionTLS12",
                f"      sniStrict: {'false' if literal_ip else 'true'}",
            ])
            if literal_ip:
                lines.extend([
                    "  stores:",
                    "    default:",
                    "      defaultCertificate:",
                    f"        certFile: {yaml_quote(f'{CONTAINER_CERT_DIR}/{TLS_CERT_NAME}')}",
                    f"        keyFile: {yaml_quote(f'{CONTAINER_CERT_DIR}/{TLS_KEY_NAME}')}",
                ])
        else:
            lines.extend([
                "  options:",
                "    default:",
                "      minVersion: VersionTLS12",
            ])
    return "\n".join(lines) + "\n"


def _log_watcher_event(level: str, event: str, **fields: object) -> None:
    payload = {"level": level, "event": event, **fields}
    print(json.dumps(payload, sort_keys=True), file=sys.stderr, flush=True)


def write_atomic(output: pathlib.Path, content: str) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        current = output.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = None
    if current == content:
        return
    fd, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    temporary = pathlib.Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root-env", type=pathlib.Path, required=True)
    parser.add_argument("--projects-dir", type=pathlib.Path, required=True)
    parser.add_argument("--middlewares-file", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--tls-cert-dir", type=pathlib.Path, default=None)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args()

    degraded = False
    while True:
        try:
            content = render(args.root_env, args.projects_dir, args.tls_cert_dir)
            middlewares_content = render_middlewares(
                args.middlewares_file.read_text(encoding="utf-8"),
                args.root_env,
            )
            write_atomic(
                args.output.parent / "00-middlewares.yml",
                middlewares_content,
            )
            write_atomic(args.output, content)
            if degraded:
                _log_watcher_event(
                    "info",
                    "route_render_recovered",
                    output=str(args.output),
                )
                degraded = False
        except (ValueError, OSError, KeyError) as exc:
            if not args.watch:
                write_atomic(args.output, "http:\n  routers: {}\n  middlewares: {}\n  services: {}\n")
                raise SystemExit(f"Configuracao de rotas retirada: {exc}") from exc
            degraded = True
            try:
                preserved_existing = args.output.is_file()
            except OSError:
                preserved_existing = False
            _log_watcher_event(
                "error",
                "route_render_failed",
                output=str(args.output),
                preserved_existing=preserved_existing,
                error=str(exc),
            )
        if not args.watch:
            return 0
        time.sleep(max(args.interval, 0.5))


if __name__ == "__main__":
    raise SystemExit(main())
