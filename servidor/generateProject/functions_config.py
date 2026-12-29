"""Exact Functions credential projection. Linux lifecycle locks are mandatory."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import uuid
from functions_network import (
    allowlist_hostnames,
    ensure_network_hosts_file,
    network_hosts,
    prune_network_hosts_file,
)

REF = re.compile(r"[a-z_][a-z0-9_]{2,39}\Z")
FIELDS = ("PROJECT_ID", "PROJECT_UUID", "PROJECT_PUBLIC_REF", "ANON_KEY_PROJETO", "SERVICE_ROLE_KEY_PROJETO", "JWT_SECRET_PROJETO")


def canonical_ref(ref: str) -> str:
    if not REF.fullmatch(ref):
        raise ValueError("noncanonical project ref")
    return ref


def plain_directory(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("symlink directory refused")
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir():
        raise ValueError("directory required")
    return path


def projection(root: Path, ref: str) -> dict[str, str]:
    directory = root / "projects" / canonical_ref(ref)
    if (root / "projects").is_symlink() or directory.is_symlink():
        raise ValueError("symlink project refused")
    path = directory / ".env"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("regular environment file required")
        values: dict[str, str] = {}
        for line in stream.read().splitlines():
            match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
            if not match or match[1] not in (*FIELDS, "FUNCTIONS_ALLOWED_NETWORK_HOSTS", "API_GATEWAY_TOKEN_PROJETO"):
                continue
            key = match[1]
            value = line[len(key) + 1:]
            if key in values or not line.startswith(key + "=") or (not value and key != "FUNCTIONS_ALLOWED_NETWORK_HOSTS") or value != value.strip() or any(c in value for c in "\"'\x00"):
                raise ValueError("noncanonical Functions credential")
            values[key] = value
    if set(values) - {"FUNCTIONS_ALLOWED_NETWORK_HOSTS", "API_GATEWAY_TOKEN_PROJETO"} != set(FIELDS) or values["PROJECT_ID"] != ref:
        raise ValueError("incomplete or divergent project identity")
    if str(uuid.UUID(values["PROJECT_UUID"])) != values["PROJECT_UUID"]:
        raise ValueError("noncanonical project UUID")
    if not re.fullmatch(r"[a-z]{20}", values["PROJECT_PUBLIC_REF"]):
        raise ValueError("noncanonical public project reference")
    result: dict[str, object] = {
        "project_ref": values["PROJECT_PUBLIC_REF"],
        "technical_name": ref,
        "project_uuid": values["PROJECT_UUID"],
        "anon_key": values["ANON_KEY_PROJETO"],
        "service_role_key": values["SERVICE_ROLE_KEY_PROJETO"],
        "jwt_secret": values["JWT_SECRET_PROJETO"],
        "network_allowlist": network_hosts(values.get("FUNCTIONS_ALLOWED_NETWORK_HOSTS", "")),
    }
    gateway_token = values.get("API_GATEWAY_TOKEN_PROJETO", "")
    if gateway_token:
        if not re.fullmatch(r"[a-f0-9]{64}", gateway_token):
            raise ValueError("noncanonical edge gateway token")
        result["edge_gateway_token"] = gateway_token
    return result


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _collect_projected_hosts(root: Path) -> set[str] | None:
    directory = root / ".functions-tenants"
    if directory.is_symlink() or not directory.is_dir():
        return None
    collected: set[str] = set()
    for path in directory.iterdir():
        if path.suffix != ".json":
            continue
        if path.is_symlink() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            allowlist = network_hosts(data.get("network_allowlist", []))
            collected.update(allowlist_hostnames(allowlist))
        except (OSError, ValueError):
            return None
    return collected


def _prune_network_hosts(root: Path, active_hosts: set[str] | None = None) -> None:
    hosts_path = root / ".functions-hosts"
    if not hosts_path.exists() and not hosts_path.is_symlink():
        return
    if hosts_path.is_symlink():
        prune_network_hosts_file(hosts_path, set())
        return
    if active_hosts is None:
        prune_network_hosts_file(hosts_path, lambda: _collect_projected_hosts(root))
        return
    prune_network_hosts_file(hosts_path, active_hosts)


def withdraw(root: Path, ref: str) -> None:
    directory = plain_directory(root / ".functions-tenants")
    locks = plain_directory(root / ".functions-locks")
    marker = locks / (canonical_ref(ref) + ".withdrawn")
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, b"lifecycle-in-progress\n")
        os.fsync(fd)
    finally:
        os.close(fd)
    fsync_directory(locks)
    path = directory / (ref + ".json")
    path.unlink(missing_ok=True)  # unlink, never follow a symlink
    fsync_directory(directory)
    _prune_network_hosts(root)


def _emit_tenant_warning(ref: str, reason: str, detail: str) -> None:
    payload = json.dumps(
        {
            "event": "functions_projection_isolated",
            "project": ref,
            "reason": reason,
            "detail": detail,
        },
        sort_keys=True,
    )
    sys.stderr.write(f"AVISO: Functions projection isolated {payload}\n")


def _write_projection(directory: Path, ref: str, data: dict[str, object]) -> None:
    fd, name = tempfile.mkstemp(prefix=".publish-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, directory / (ref + ".json"))
        fsync_directory(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def publish(root: Path, ref: str) -> None:
    ensure_network_hosts_file(root / ".functions-hosts")
    data = projection(root, ref)
    directory = plain_directory(root / ".functions-tenants")
    _write_projection(directory, ref, data)
    locks = plain_directory(root / ".functions-locks")
    (locks / (ref + ".withdrawn")).unlink(missing_ok=True)
    fsync_directory(locks)
    _prune_network_hosts(root)


def validate_lock(fd: int | None, path: Path) -> None:
    if fd is None or path.is_symlink():
        raise ValueError("lifecycle lock required")
    held, expected = os.fstat(fd), path.stat()
    if not stat.S_ISREG(held.st_mode) or (held.st_dev, held.st_ino) != (expected.st_dev, expected.st_ino):
        raise ValueError("invalid lifecycle lock descriptor")
    import fcntl
    fcntl.flock(fd, (fcntl.LOCK_SH if path.name == "global" else fcntl.LOCK_EX) | fcntl.LOCK_NB)


def initialize(root: Path) -> None:
    for name in (".functions-runtime", ".functions-runtime/tenants", ".functions-runtime/code",
                 ".functions-studio", ".functions-tenants", ".functions-locks"):
        plain_directory(root / name).chmod(0o700)
    ensure_network_hosts_file(root / ".functions-hosts")


def _inspect_projects(root: Path, locks: Path) -> tuple[list[tuple[str, dict[str, object]]], list[dict[str, str]]]:
    projects = root / "projects"
    if projects.is_symlink() or not projects.is_dir():
        raise ValueError("canonical projects directory required")
    staged: list[tuple[str, dict[str, object]]] = []
    isolated: list[dict[str, str]] = []
    for entry in sorted(projects.iterdir(), key=lambda p: p.name):
        if entry.name == ".gitkeep":
            continue
        try:
            ref = canonical_ref(entry.name)
        except ValueError as error:
            isolated.append({"project": entry.name, "reason": "noncanonical_project_ref", "detail": str(error)})
            continue
        marker = locks / (ref + ".withdrawn")
        if marker.exists() or marker.is_symlink():
            isolated.append(
                {
                    "project": ref,
                    "reason": "unfinished_lifecycle",
                    "detail": "unfinished lifecycle requires explicit physical-state recovery",
                }
            )
            continue
        try:
            data = projection(root, ref)
        except (OSError, ValueError) as error:
            isolated.append({"project": ref, "reason": "invalid_project_state", "detail": str(error)})
            continue
        staged.append((ref, data))
    return staged, isolated


def status(root: Path) -> dict[str, object]:
    directory = root / ".functions-tenants"
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ValueError("invalid Functions projection directory")
    locks = root / ".functions-locks"
    if locks.is_symlink() or (locks.exists() and not locks.is_dir()):
        raise ValueError("invalid Functions lock directory")
    if directory.is_dir():
        for path in directory.iterdir():
            if path.is_dir() and not path.is_symlink():
                raise ValueError("unexpected directory in Functions projection")
    staged, isolated = _inspect_projects(root, locks)
    published = []
    if directory.is_dir():
        published = sorted(
            path.stem
            for path in directory.iterdir()
            if path.suffix == ".json" and not path.is_dir()
        )
    return {
        "healthy": [ref for ref, _ in staged],
        "published": published,
        "isolated": isolated,
    }


def clear_withdrawn(root: Path, ref: str) -> dict[str, object]:
    canonical = canonical_ref(ref)
    initialize(root)
    import fcntl
    locks = plain_directory(root / ".functions-locks")
    global_path = locks / "global"
    tenant_path = locks / canonical
    if global_path.is_symlink() or tenant_path.is_symlink():
        raise ValueError("symlink lifecycle lock refused")
    with os.fdopen(os.open(global_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as global_lock:
        fcntl.flock(global_lock, fcntl.LOCK_SH)
        with os.fdopen(os.open(tenant_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as tenant_lock:
            fcntl.flock(tenant_lock, fcntl.LOCK_EX)
            marker = locks / (canonical + ".withdrawn")
            had_marker = marker.exists() or marker.is_symlink()
            project_dir = root / "projects" / canonical
            if project_dir.exists() or project_dir.is_symlink():
                publish(root, canonical)
                return {"project": canonical, "cleared": had_marker, "published": True}
            directory = plain_directory(root / ".functions-tenants")
            (directory / (canonical + ".json")).unlink(missing_ok=True)
            fsync_directory(directory)
            marker.unlink(missing_ok=True)
            fsync_directory(locks)
            _prune_network_hosts(root)
            return {"project": canonical, "cleared": had_marker, "published": False}


def sync(root: Path) -> dict[str, object]:
    initialize(root)
    import fcntl
    locks = plain_directory(root / ".functions-locks")
    with os.fdopen(os.open(locks / "global", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        directory = plain_directory(root / ".functions-tenants")
        for path in directory.iterdir():
            if path.is_dir() and not path.is_symlink():
                raise ValueError("unexpected directory in Functions projection")
        # Inspect every project before mutating healthy projection files.
        staged, isolated = _inspect_projects(root, locks)
        healthy_refs = {ref for ref, _ in staged}
        expected_files = {f"{ref}.json" for ref in healthy_refs}
        for item in isolated:
            ref = item["project"]
            if REF.fullmatch(ref):
                (directory / (ref + ".json")).unlink(missing_ok=True)
            _emit_tenant_warning(ref, item["reason"], item["detail"])
        for ref, data in staged:
            _write_projection(directory, ref, data)
        removed_stale = False
        for path in list(directory.iterdir()):
            if path.name not in expected_files:
                path.unlink()
                removed_stale = True
        if isolated or removed_stale:
            fsync_directory(directory)
        active_hosts: set[str] = set()
        for _, data in staged:
            active_hosts.update(allowlist_hostnames(data.get("network_allowlist", [])))
        _prune_network_hosts(root, active_hosts)
        return {"published": [ref for ref, _ in staged], "isolated": isolated}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--lock-fd", type=int)
    parser.add_argument("--tenant-lock-fd", type=int)
    parser.add_argument(
        "--clear-withdrawn",
        metavar="PROJECT_REF",
        help="Acquire lifecycle locks and clear a withdrawn marker after validating canonical project state",
    )
    parser.add_argument("action", nargs="?", choices=("init", "sync", "publish", "withdraw", "status"))
    parser.add_argument("ref", nargs="?")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if args.clear_withdrawn is not None:
        if args.action is not None or args.ref is not None:
            parser.error("--clear-withdrawn does not accept a positional action or tenant")
        result = clear_withdrawn(root, args.clear_withdrawn)
        print(json.dumps(result, sort_keys=True))
        return
    if args.action is None:
        parser.error("action or --clear-withdrawn is required")
    if args.action in {"init", "sync", "status"}:
        if args.ref is not None:
            parser.error("initialization does not accept a tenant")
        if args.action == "init":
            initialize(root)
        elif args.action == "sync":
            sync(root)
        else:
            result = status(root)
            print(json.dumps(result, sort_keys=True))
            if result["isolated"]:
                raise SystemExit(1)
    else:
        ref = canonical_ref(args.ref or "")
        validate_lock(args.lock_fd, root / ".functions-locks/global")
        validate_lock(args.tenant_lock_fd, root / f".functions-locks/{ref}")
        {"publish": publish, "withdraw": withdraw}[args.action](root, ref)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(f"Functions projection failed: {error}") from error
