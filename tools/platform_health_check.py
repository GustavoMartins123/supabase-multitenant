#!/usr/bin/env python3
"""Check disk utilization, TLS certificate expiry, guard-daemon, Vector, and key rotation health."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_CERT_PATHS = (
    "studio/authelia/ssl/ca.pem",
    "studio/authelia/ssl/server.pem",
    "servidor/traefik/certs/traefik/tls.crt",
    "studio/secrets/assistant/tls/server.pem",
    "servidor/certs/ca.pem",
)

DEFAULT_DISK_SUBPATHS = (
    ".",
    "servidor/volumes/db/data",
    "servidor/volumes/storage/objects",
)

STATUS_ORDER = {
    "skipped": 0,
    "ok": 0,
    "warning": 1,
    "critical": 2,
}


def _worst_status(statuses: list[str]) -> str:
    worst = "ok"
    for status in statuses:
        if STATUS_ORDER.get(status, 0) > STATUS_ORDER.get(worst, 0):
            worst = status
    return worst


def _format_ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def check_disks(
    root: Path,
    disk_paths: list[Path] | None,
    *,
    warn_pct: float,
    crit_pct: float,
) -> list[dict[str, Any]]:
    candidates: list[Path]
    explicit = disk_paths is not None and len(disk_paths) > 0
    if explicit:
        candidates = [p for p in disk_paths or ()]
    else:
        candidates = [root / rel for rel in DEFAULT_DISK_SUBPATHS]

    results: list[dict[str, Any]] = []
    seen_mounts: set[Any] = set()
    for path in candidates:
        resolved = path.resolve()
        if not resolved.exists():
            if explicit:
                results.append(
                    {
                        "check": "disk",
                        "target": str(resolved),
                        "status": "critical",
                        "message": "Disk path does not exist",
                    }
                )
            continue
        stat_info = os.stat(resolved)
        mount_key = stat_info.st_dev if os.name != "nt" else str(resolved.drive or resolved.anchor).lower()
        if not explicit and mount_key in seen_mounts:
            continue
        seen_mounts.add(mount_key)
        try:
            usage = shutil.disk_usage(resolved)
        except OSError as exc:
            results.append(
                {
                    "check": "disk",
                    "target": str(resolved),
                    "status": "critical",
                    "message": f"Failed to read disk usage: {exc}",
                }
            )
            continue
        if usage.total <= 0:
            results.append(
                {
                    "check": "disk",
                    "target": str(resolved),
                    "status": "warning",
                    "message": "Disk reported zero total bytes",
                }
            )
            continue
        used_pct = round((usage.used / usage.total) * 100.0, 2)
        if used_pct >= crit_pct:
            status = "critical"
            message = f"Disk usage {used_pct}% >= critical threshold {crit_pct}%"
        elif used_pct >= warn_pct:
            status = "warning"
            message = f"Disk usage {used_pct}% >= warning threshold {warn_pct}%"
        else:
            status = "ok"
            message = f"Disk usage {used_pct}% is healthy"
        results.append(
            {
                "check": "disk",
                "target": str(resolved),
                "status": status,
                "used_pct": used_pct,
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "message": message,
            }
        )
    return results


def _parse_openssl_enddate(output: str) -> datetime:
    for line in output.splitlines():
        if line.startswith("notAfter="):
            raw = line.split("=", 1)[1].strip()
            parsed = parsedate_to_datetime(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
    raise ValueError("openssl output missing notAfter field")


def check_certificates(
    root: Path,
    cert_paths: list[Path] | None,
    *,
    warn_days: int,
    crit_days: int,
) -> list[dict[str, Any]]:
    explicit = cert_paths is not None and len(cert_paths) > 0
    targets = list(cert_paths or ()) if explicit else [root / rel for rel in DEFAULT_CERT_PATHS]
    openssl_bin = shutil.which("openssl")
    now = datetime.now(timezone.utc)
    results: list[dict[str, Any]] = []

    for cert in targets:
        if not cert.is_file():
            results.append(
                {
                    "check": "certificate",
                    "target": str(cert),
                    "status": "critical" if explicit else "skipped",
                    "message": "Certificate file missing" if explicit else "Certificate not present",
                }
            )
            continue
        if not openssl_bin:
            results.append(
                {
                    "check": "certificate",
                    "target": str(cert),
                    "status": "critical",
                    "message": "openssl executable not found in PATH",
                }
            )
            continue
        proc = subprocess.run(
            [openssl_bin, "x509", "-in", str(cert), "-noout", "-enddate"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "openssl failed").strip()
            results.append(
                {
                    "check": "certificate",
                    "target": str(cert),
                    "status": "critical",
                    "message": f"Failed to parse certificate: {err_msg}",
                }
            )
            continue
        try:
            expires_at = _parse_openssl_enddate(proc.stdout)
        except ValueError as exc:
            results.append(
                {
                    "check": "certificate",
                    "target": str(cert),
                    "status": "critical",
                    "message": f"Invalid certificate expiry output: {exc}",
                }
            )
            continue
        days_remaining = round((expires_at - now).total_seconds() / 86400.0, 2)
        if days_remaining <= 0:
            status = "critical"
            message = f"Certificate expired {abs(days_remaining):.2f} day(s) ago"
        elif days_remaining <= crit_days:
            status = "critical"
            message = f"Certificate expires in {days_remaining:.2f} day(s) (<= critical {crit_days}d)"
        elif days_remaining <= warn_days:
            status = "warning"
            message = f"Certificate expires in {days_remaining:.2f} day(s) (<= warning {warn_days}d)"
        else:
            status = "ok"
            message = f"Certificate valid for {days_remaining:.2f} day(s)"
        results.append(
            {
                "check": "certificate",
                "target": str(cert),
                "status": status,
                "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
                "days_remaining": days_remaining,
                "message": message,
            }
        )
    return results


def _unix_http_get(socket_path: str, path: str) -> tuple[int, str]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(socket_path)
        request = f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
        sock.sendall(request.encode("ascii"))
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        sock.close()

    raw = b"".join(chunks)
    header_blob, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise ValueError("Malformed HTTP response from Unix socket")
    status_line = header_blob.splitlines()[0].decode("latin-1")
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        raise ValueError(f"Malformed HTTP status line: {status_line}")
    return int(parts[1]), body.decode("utf-8", errors="replace")


def check_guard_socket(socket_path: str | None) -> dict[str, Any]:
    if not socket_path:
        return {
            "check": "guard_daemon",
            "target": None,
            "status": "skipped",
            "message": "Guard socket not configured",
        }
    path = Path(socket_path)
    if not path.exists():
        return {
            "check": "guard_daemon",
            "target": socket_path,
            "status": "skipped",
            "message": "Guard socket not present",
        }
    if not hasattr(socket, "AF_UNIX"):
        return {
            "check": "guard_daemon",
            "target": socket_path,
            "status": "skipped",
            "message": "Unix domain sockets are not supported on this platform",
        }
    try:
        health_code, health_body = _unix_http_get(socket_path, "/healthz")
    except (OSError, ValueError) as exc:
        return {
            "check": "guard_daemon",
            "target": socket_path,
            "status": "critical",
            "message": f"Guard daemon health check failed: {exc}",
        }
    if health_code != 200:
        return {
            "check": "guard_daemon",
            "target": socket_path,
            "status": "critical",
            "http_status": health_code,
            "message": f"Guard daemon /healthz returned HTTP {health_code}",
        }
    try:
        health_payload = json.loads(health_body)
    except json.JSONDecodeError:
        return {
            "check": "guard_daemon",
            "target": socket_path,
            "status": "warning",
            "http_status": health_code,
            "message": "Guard daemon /healthz returned non-JSON payload",
        }

    details: dict[str, Any] = {
        "check": "guard_daemon",
        "target": socket_path,
        "status": "ok",
        "health": health_payload,
        "message": "Guard daemon is healthy",
    }
    try:
        metrics_code, metrics_body = _unix_http_get(socket_path, "/metrics")
        if metrics_code == 200:
            metrics: dict[str, float] = {}
            for line in metrics_body.splitlines():
                if not line or line.startswith("#") or "{" in line:
                    continue
                parts = line.split()
                if len(parts) == 2:
                    try:
                        metrics[parts[0]] = float(parts[1])
                    except ValueError:
                        continue
            details["metrics"] = metrics
            if metrics.get("guard_wal_sync_errors_total", 0.0) > 0:
                details["status"] = "warning"
                details["message"] = "Guard daemon reported WAL sync errors"
        elif metrics_code in (401, 403):
            details["metrics_status"] = "auth_required"
    except (OSError, ValueError):
        details["metrics_status"] = "unavailable"
    return details


def check_vector_health(url: str | None) -> dict[str, Any]:
    if not url:
        return {
            "check": "vector",
            "target": None,
            "status": "skipped",
            "message": "Vector health URL not configured",
        }
    try:
        with urllib.request.urlopen(url) as response:
            status_code = int(getattr(response, "status", 200))
            body = response.read().decode("utf-8", errors="replace").strip()
    except urllib.error.HTTPError as exc:
        status = "critical" if exc.code >= 500 else "warning"
        return {
            "check": "vector",
            "target": url,
            "status": status,
            "http_status": exc.code,
            "message": f"Vector health endpoint returned HTTP {exc.code}",
        }
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {
            "check": "vector",
            "target": url,
            "status": "warning",
            "message": f"Vector health endpoint unreachable: {exc}",
        }
    if status_code == 200:
        return {
            "check": "vector",
            "target": url,
            "status": "ok",
            "http_status": status_code,
            "body": body,
            "message": "Vector health endpoint is healthy",
        }
    return {
        "check": "vector",
        "target": url,
        "status": "critical" if status_code >= 500 else "warning",
        "http_status": status_code,
        "body": body,
        "message": f"Vector health endpoint returned HTTP {status_code}",
    }


_LIBPQ_ENV_MAP = {
    "host": "PGHOST",
    "hostaddr": "PGHOSTADDR",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "dbname": "PGDATABASE",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "sslcrl": "PGSSLCRL",
    "passfile": "PGPASSFILE",
    "service": "PGSERVICE",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "application_name": "PGAPPNAME",
    "options": "PGOPTIONS",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
    "gssencmode": "PGGSSENCMODE",
    "channel_binding": "PGCHANNELBINDING",
}


def _parse_libpq_conninfo(conninfo: str) -> dict[str, str]:
    params: dict[str, str] = {}
    idx = 0
    length = len(conninfo)
    while idx < length:
        while idx < length and conninfo[idx].isspace():
            idx += 1
        if idx >= length:
            break
        key_start = idx
        while idx < length and conninfo[idx] != "=" and not conninfo[idx].isspace():
            idx += 1
        key = conninfo[key_start:idx]
        while idx < length and conninfo[idx].isspace():
            idx += 1
        if not key or idx >= length or conninfo[idx] != "=":
            raise ValueError("Invalid libpq keyword/value DSN syntax")
        idx += 1
        while idx < length and conninfo[idx].isspace():
            idx += 1
        if idx < length and conninfo[idx] == "'":
            idx += 1
            chars: list[str] = []
            closed = False
            while idx < length:
                ch = conninfo[idx]
                if ch == "\\":
                    idx += 1
                    if idx >= length:
                        raise ValueError("Unterminated escape in libpq DSN")
                    chars.append(conninfo[idx])
                    idx += 1
                    continue
                if ch == "'":
                    idx += 1
                    closed = True
                    break
                chars.append(ch)
                idx += 1
            if not closed:
                raise ValueError("Unterminated single-quoted value in libpq DSN")
            value = "".join(chars)
        else:
            val_start = idx
            while idx < length and not conninfo[idx].isspace():
                if conninfo[idx] == "\\":
                    idx += 2
                    continue
                idx += 1
            raw_val = conninfo[val_start:idx]
            chars = []
            pos = 0
            while pos < len(raw_val):
                if raw_val[pos] == "\\" and pos + 1 < len(raw_val):
                    chars.append(raw_val[pos + 1])
                    pos += 2
                else:
                    chars.append(raw_val[pos])
                    pos += 1
            value = "".join(chars)
        params[key] = value
    return params


def _build_psql_env(db_dsn: str) -> dict[str, str]:
    env = os.environ.copy()
    parsed = urllib.parse.urlsplit(db_dsn)
    if parsed.scheme in {"postgres", "postgresql"}:
        if parsed.hostname:
            env["PGHOST"] = parsed.hostname
        if parsed.port:
            env["PGPORT"] = str(parsed.port)
        if parsed.username:
            env["PGUSER"] = urllib.parse.unquote(parsed.username)
        if parsed.password is not None:
            env["PGPASSWORD"] = urllib.parse.unquote(parsed.password)
        db_name = parsed.path.lstrip("/")
        if db_name:
            env["PGDATABASE"] = urllib.parse.unquote(db_name)
        for key, values in urllib.parse.parse_qs(parsed.query).items():
            env_name = _LIBPQ_ENV_MAP.get(key)
            if not env_name:
                raise ValueError(f"Unsupported PostgreSQL DSN parameter: {key}")
            if values:
                env[env_name] = values[-1]
        return env
    if "=" in db_dsn:
        params = _parse_libpq_conninfo(db_dsn)
        if not params:
            raise ValueError("Empty libpq DSN")
        for key, value in params.items():
            env_name = _LIBPQ_ENV_MAP.get(key)
            if not env_name:
                raise ValueError(f"Unsupported PostgreSQL DSN parameter: {key}")
            env[env_name] = value
        return env
    if db_dsn.strip():
        env["PGDATABASE"] = db_dsn.strip()
        return env
    raise ValueError("Empty PostgreSQL DSN")


def _query_blocked_rotations_with_psql(db_dsn: str) -> list[dict[str, str]]:
    psql_bin = shutil.which("psql")
    if not psql_bin:
        raise FileNotFoundError("psql executable not found in PATH")
    query = (
        "SELECT name, COALESCE(public_ref, ''), automatic_key_rotation_blocked_at::text, "
        "COALESCE(replace(replace(automatic_key_rotation_last_error, E'\\n', ' '), E'\\t', ' '), '') "
        "FROM projects "
        "WHERE automatic_key_rotation_blocked_at IS NOT NULL "
        "ORDER BY automatic_key_rotation_blocked_at ASC;"
    )
    cmd = [psql_bin, "-X", "-A", "-t", "-F", "\t", "-c", query]
    env = _build_psql_env(db_dsn)
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql exited with code {proc.returncode}")
    rows: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 3)
        while len(parts) < 4:
            parts.append("")
        rows.append(
            {
                "name": parts[0],
                "public_ref": parts[1],
                "blocked_at": parts[2],
                "last_error": parts[3],
            }
        )
    return rows


def check_blocked_rotations(db_dsn: str | None) -> dict[str, Any]:
    if not db_dsn:
        return {
            "check": "blocked_key_rotations",
            "target": None,
            "status": "skipped",
            "message": "Database DSN not configured",
        }
    try:
        rows = _query_blocked_rotations_with_psql(db_dsn)
    except FileNotFoundError:
        return {
            "check": "blocked_key_rotations",
            "target": "postgres",
            "status": "warning",
            "message": "psql is required to inspect blocked automatic key rotations",
        }
    except (RuntimeError, ValueError) as exc:
        return {
            "check": "blocked_key_rotations",
            "target": "postgres",
            "status": "critical",
            "message": f"Failed to query blocked automatic key rotations: {exc}",
        }
    if rows:
        return {
            "check": "blocked_key_rotations",
            "target": "postgres",
            "status": "warning",
            "blocked_count": len(rows),
            "projects": rows,
            "message": f"{len(rows)} project(s) have blocked automatic key rotation",
        }
    return {
        "check": "blocked_key_rotations",
        "target": "postgres",
        "status": "ok",
        "blocked_count": 0,
        "projects": [],
        "message": "No blocked automatic key rotations",
    }


def run_checks(args: argparse.Namespace) -> dict[str, Any]:
    root = args.root.resolve()
    checks: list[dict[str, Any]] = []
    checks.extend(
        check_disks(
            root,
            args.disk_path,
            warn_pct=args.warn_disk_pct,
            crit_pct=args.crit_disk_pct,
        )
    )
    checks.extend(
        check_certificates(
            root,
            args.cert,
            warn_days=args.warn_cert_days,
            crit_days=args.crit_cert_days,
        )
    )
    checks.append(check_guard_socket(args.guard_socket))
    checks.append(check_vector_health(args.vector_health_url))
    checks.append(check_blocked_rotations(args.db_dsn))

    overall = _worst_status([entry["status"] for entry in checks])
    return {
        "ts": _format_ts(),
        "status": overall,
        "exit_code": STATUS_ORDER[overall],
        "checks": checks,
    }


def _render_human(report: dict[str, Any]) -> str:
    lines = [f"Platform health: {report['status'].upper()} ({report['ts']})"]
    for item in report["checks"]:
        target = f" [{item['target']}]" if item.get("target") else ""
        lines.append(f"- {item['status'].upper():8s} {item['check']}{target}: {item['message']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory",
    )
    parser.add_argument("--warn-disk-pct", type=float, default=80.0)
    parser.add_argument("--crit-disk-pct", type=float, default=90.0)
    parser.add_argument("--warn-cert-days", type=int, default=30)
    parser.add_argument("--crit-cert-days", type=int, default=14)
    parser.add_argument("--disk-path", type=Path, action="append")
    parser.add_argument("--cert", type=Path, action="append")
    parser.add_argument("--guard-socket")
    parser.add_argument("--vector-health-url")
    parser.add_argument("--db-dsn")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (0.0 <= args.warn_disk_pct < args.crit_disk_pct <= 100.0):
        print("Invalid disk thresholds: require 0 <= warn-disk-pct < crit-disk-pct <= 100", file=sys.stderr)
        return 2
    if not (0 <= args.crit_cert_days < args.warn_cert_days):
        print("Invalid certificate thresholds: require 0 <= crit-cert-days < warn-cert-days", file=sys.stderr)
        return 2

    report = run_checks(args)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(_render_human(report))
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
