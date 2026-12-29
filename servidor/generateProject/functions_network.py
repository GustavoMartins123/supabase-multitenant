"""Canonical, explicit outbound host:port grants for one project's workers."""
from __future__ import annotations

from collections.abc import Callable, Iterable
import ipaddress
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

MANAGED_HOSTS_BEGIN = "# BEGIN SUPABASE_FUNCTIONS_DNS"
MANAGED_HOSTS_END = "# END SUPABASE_FUNCTIONS_DNS"
_MANAGED_META_PATTERN = re.compile(r"^#\s*expires=(\d+)\s+host=([a-z0-9.-]+)\s*$")
_FQDN_PATTERN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def network_hosts(value: str | list[str] = "") -> list[str]:
    if isinstance(value, str):
        entries = value.split(",") if value.strip() else []
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        entries = value
    else:
        raise ValueError("Functions network grants must be explicit host:port entries")
    if len(entries) > 32:
        raise ValueError("At most 32 external Functions network grants are allowed")
    result = []
    for entry in entries:
        entry = entry.strip().lower()
        parsed = urlsplit("//" + entry)
        try:
            host, port = parsed.hostname, parsed.port
        except ValueError as error:
            raise ValueError("Invalid Functions network destination") from error
        if (not host or not port or parsed.username or parsed.password or parsed.path
                or parsed.query or parsed.fragment or any(char in entry for char in "*%\\\r\n\t")):
            raise ValueError("Functions destinations require an exact host and port, without URLs or wildcards")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if (len(host) > 253 or not _FQDN_PATTERN.fullmatch(host)
                    or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))):
                raise ValueError("Only explicit external API domains are allowed")
        else:
            if not address.is_global:
                raise ValueError("Private, local and reserved network destinations are not external APIs")
        canonical = ("[" + host + "]" if ":" in host else host) + ":" + str(port)
        if canonical != entry:
            raise ValueError("Noncanonical Functions network destination")
        if canonical not in result:
            result.append(canonical)
    return sorted(result)


def allowlist_hostnames(entries: Iterable[str]) -> set[str]:
    result: set[str] = set()
    for entry in entries:
        parsed = urlsplit("//" + entry.strip().lower())
        host = parsed.hostname
        if not host:
            continue
        try:
            ipaddress.ip_address(host)
        except ValueError:
            result.add(host)
    return result


def _is_external_domain(host: str) -> bool:
    return bool(
        _FQDN_PATTERN.fullmatch(host)
        and not host.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
    )


def _is_global_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_global
    except ValueError:
        return False


def _ensure_no_symlinks(path: Path) -> None:
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError("Refusing a symlinked Functions DNS map")


def ensure_network_hosts_file(path: Path) -> None:
    """Initialize only the supervisor's DNS map with readable permissions; never replace live pins."""
    _ensure_no_symlinks(path)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Invalid Functions DNS map")
            mode = stat.S_IMODE(info.st_mode)
            if (mode & 0o444) != 0o444 and hasattr(os, "fchmod"):
                os.fchmod(descriptor, mode | 0o444)
        finally:
            os.close(descriptor)
    else:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(descriptor, 0o644)
            data = b"127.0.0.1 localhost\n::1 localhost ip6-localhost\n"
            view = memoryview(data)
            written = 0
            while written < len(view):
                step = os.write(descriptor, view[written:])
                if step <= 0:
                    raise OSError("Short write initializing Functions DNS map")
                written += step
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def prune_network_hosts_file(
    path: Path,
    active_hosts: Iterable[str] | Callable[[], Iterable[str] | None],
) -> bool:
    """Prune removed allowlist hosts in place so single-file Docker bind mounts keep the same inode."""
    _ensure_no_symlinks(path)
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Invalid Functions DNS map")
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        resolved = active_hosts() if callable(active_hosts) else active_hosts
        if resolved is None:
            return False
        active_set = {host.strip().lower() for host in resolved if host.strip()}
        os.lseek(descriptor, 0, os.SEEK_SET)
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        original = b"".join(chunks).decode("utf-8", errors="surrogateescape")
        lines = original.replace("\r\n", "\n").split("\n")

        base_lines: list[str] = []
        seen_base: set[str] = set()
        managed: dict[str, tuple[int, list[str]]] = {}
        in_managed = False
        current_meta: tuple[str, int] | None = None

        for raw_line in lines:
            trimmed = raw_line.strip()
            if trimmed == MANAGED_HOSTS_BEGIN:
                in_managed = True
                current_meta = None
                continue
            if trimmed == MANAGED_HOSTS_END:
                in_managed = False
                current_meta = None
                continue
            if in_managed:
                if not trimmed:
                    continue
                if trimmed.startswith("#"):
                    meta = _MANAGED_META_PATTERN.match(trimmed)
                    current_meta = (meta.group(2).lower(), int(meta.group(1))) if meta else None
                    continue
                parts = trimmed.split("#", 1)[0].strip().split()
                if len(parts) < 2:
                    continue
                address = parts[0].lower()
                for raw_host in parts[1:]:
                    host = raw_host.lower()
                    if host not in active_set:
                        continue
                    expires_at = current_meta[1] if current_meta and current_meta[0] == host else 0
                    if host not in managed:
                        managed[host] = (expires_at, [address])
                    else:
                        prev_expiry, addrs = managed[host]
                        if address not in addrs:
                            addrs.append(address)
                        if expires_at < prev_expiry:
                            managed[host] = (expires_at, addrs)
                continue

            if not trimmed:
                if base_lines and base_lines[-1] != "":
                    base_lines.append("")
                continue
            if trimmed.startswith("#"):
                base_lines.append(raw_line)
                continue
            hash_idx = raw_line.find("#")
            body = raw_line[:hash_idx] if hash_idx >= 0 else raw_line
            comment = raw_line[hash_idx:].strip() if hash_idx >= 0 else ""
            parts = body.strip().split()
            if len(parts) < 2:
                base_lines.append(raw_line)
                continue
            address = parts[0]
            if _is_global_ip(address.lower()):
                kept = [
                    name for name in parts[1:]
                    if not _is_external_domain(name.lower()) or name.lower() in active_set
                ]
                if not kept:
                    continue
                if len(kept) != len(parts) - 1:
                    raw_line = f"{address} {' '.join(kept)}" + (f" {comment}" if comment else "")
                normalized_key = f"{address.lower()} {' '.join(name.lower() for name in kept)}"
            else:
                normalized_key = f"{address.lower()} {' '.join(name.lower() for name in parts[1:])}"
            if normalized_key in seen_base:
                continue
            seen_base.add(normalized_key)
            base_lines.append(raw_line)

        while base_lines and base_lines[-1] == "":
            base_lines.pop()

        output_lines = list(base_lines)
        if managed:
            output_lines.append(MANAGED_HOSTS_BEGIN)
            for host in sorted(managed):
                expires_at, addrs = managed[host]
                output_lines.append(f"# expires={expires_at} host={host}")
                for address in sorted(set(addrs)):
                    output_lines.append(f"{address} {host}")
            output_lines.append(MANAGED_HOSTS_END)

        updated = ("\n".join(output_lines) + "\n") if output_lines else ""
        if updated == original:
            return False
        payload = updated.encode("utf-8", errors="surrogateescape")
        os.lseek(descriptor, 0, os.SEEK_SET)
        view = memoryview(payload)
        written = 0
        while written < len(view):
            step = os.write(descriptor, view[written:])
            if step <= 0:
                raise OSError("Short write updating Functions DNS map")
            written += step
        os.ftruncate(descriptor, len(payload))
        os.fsync(descriptor)
        return True
    finally:
        os.close(descriptor)
