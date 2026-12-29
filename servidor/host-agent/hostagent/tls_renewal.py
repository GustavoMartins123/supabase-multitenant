"""Periodic private TLS renewal and hot-reload signaling for the host-agent."""

from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import AgentConfig

logger = logging.getLogger("hostagent.tls_renewal")


def _load_runtime_tool(tool_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("configure_studio_runtime", tool_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load TLS renewal tool: {tool_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _touch_traefik_dynamic_configs(dynamic_dir: Path) -> list[str]:
    touched: list[str] = []
    if not dynamic_dir.is_dir():
        return touched
    for entry in sorted(dynamic_dir.iterdir()):
        if not entry.is_file() or entry.suffix.lower() not in {".yml", ".yaml"}:
            continue
        try:
            content = entry.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "tls.crt" not in content and "tls.key" not in content:
            continue
        try:
            os.utime(entry, None)
            touched.append(entry.name)
        except OSError as exc:
            logger.warning("Failed to touch Traefik dynamic config %s: %s", entry, exc)
    return touched


def _reload_studio_nginx(*, rebuild_ca_bundle: bool) -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    inspect_proc = subprocess.run(
        [docker_bin, "inspect", "-f", "{{.State.Running}}", "nginx"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if inspect_proc.returncode != 0 or inspect_proc.stdout.strip().lower() != "true":
        return False
    if rebuild_ca_bundle:
        command = (
            "set -eu; "
            'extra="${STUDIO_EXTRA_CA_CERT_FILE:-/config/ssl/ca.pem}"; '
            'bundle="/var/run/studio-ca-bundle.pem"; '
            'tmp="${bundle}.tmp.$$"; '
            'bak="${bundle}.bak.$$"; '
            'trap \'rm -f "$tmp" "$bak"\' EXIT; '
            '[ -s "$extra" ] && grep -q "BEGIN CERTIFICATE" "$extra"; '
            'openssl crl2pkcs7 -nocrl -certfile "$extra" 2>/dev/null | openssl pkcs7 -print_certs -noout >/dev/null 2>&1; '
            'cp -p "$bundle" "$bak" 2>/dev/null || true; '
            'cat /etc/ssl/certs/ca-certificates.crt "$extra" > "$tmp"; '
            'chmod 644 "$tmp"; '
            'mv -f "$tmp" "$bundle"; '
            'if openresty -t >/dev/null 2>&1; then openresty -s reload; '
            'else [ -f "$bak" ] && mv -f "$bak" "$bundle"; exit 1; fi'
        )
        exec_args = [docker_bin, "exec", "nginx", "sh", "-c", command]
    else:
        exec_args = [docker_bin, "exec", "nginx", "openresty", "-s", "reload"]
    reload_proc = subprocess.run(
        exec_args,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if reload_proc.returncode != 0:
        logger.warning("Studio nginx reload failed: %s", reload_proc.stderr.strip())
        return False
    return True


def run_tls_renewal_once(
    config: AgentConfig,
    *,
    leaf_renew_days: int = 30,
    ca_renew_days: int = 180,
    signal_reload: bool = True,
) -> dict[str, Any]:
    repo_root = config.root.parent
    tool_path = repo_root / "tools" / "configure_studio_runtime.py"
    ssl_root = repo_root / "studio" / "authelia" / "ssl"
    secrets_root = repo_root / "studio" / "secrets" / "authelia"
    server_tls_root = config.root / "traefik" / "certs" / "traefik"
    server_ca_target = config.root / "certs" / "ca.pem"

    if not tool_path.is_file():
        return {"status": "skipped", "reason": "tool_missing"}
    if not (ssl_root / "ca.pem").is_file() or not (secrets_root / "ca.key").is_file():
        return {"status": "skipped", "reason": "ca_absent"}

    runtime_tool = _load_runtime_tool(tool_path)
    result = runtime_tool.renew_private_tls_if_needed(
        ssl_root=ssl_root,
        secrets_root=secrets_root,
        server_tls_root=server_tls_root,
        server_ca_target=server_ca_target,
        leaf_renew_days=leaf_renew_days,
        ca_renew_days=ca_renew_days,
    )
    renewed_leaves = list(result.get("renewed_leaves") or [])
    renewed_ca = bool(result.get("renewed_ca"))
    pruned_cas = int(result.get("pruned_expired_cas") or 0)
    reloaded: dict[str, Any] = {}

    if signal_reload and (renewed_ca or pruned_cas > 0 or renewed_leaves):
        if renewed_ca or "traefik" in renewed_leaves:
            reloaded["traefik_touched"] = _touch_traefik_dynamic_configs(
                config.root / "traefik" / "dynamic"
            )
        if renewed_ca or pruned_cas > 0 or "studio" in renewed_leaves:
            reloaded["studio_nginx_reloaded"] = _reload_studio_nginx(
                rebuild_ca_bundle=(renewed_ca or pruned_cas > 0)
            )
        logger.info(
            "Private TLS renewal applied: renewed_ca=%s pruned_expired_cas=%d renewed_leaves=%s reloaded=%s",
            renewed_ca,
            pruned_cas,
            renewed_leaves,
            reloaded,
        )

    return {"status": "ok", **result, "reloaded": reloaded}
