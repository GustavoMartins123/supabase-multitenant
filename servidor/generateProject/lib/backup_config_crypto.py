#!/usr/bin/env python3
"""Authenticated encrypted backup and verification for project config files."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import pathlib
import re
import shutil
import stat
import sys
import tarfile
import tempfile

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


ENVELOPE_FORMAT = 1
ENVELOPE_ALGORITHM = "aes-256-gcm+fernet"
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
ALLOWED_CONFIG_RE = re.compile(
    r"^(\.env|docker-compose\.yml|Dockerfile(\.[A-Za-z0-9._-]+)?|"
    r"(nginx/)?nginx_[A-Za-z0-9._-]+\.conf)$"
)


class ConfigSnapshotError(ValueError):
    """Raised when a project configuration snapshot cannot be sealed or opened."""


def _normalize_uuid(raw: str) -> str:
    value = raw.strip().lower()
    if not UUID_RE.fullmatch(value):
        raise ConfigSnapshotError(f"invalid project uuid: {raw!r}")
    return value


def _aad(project_uuid: str) -> bytes:
    return f"backup-config-v1:{project_uuid}".encode("utf-8")


def _load_primary_fernet() -> Fernet:
    raw_key = os.environ.get("PROJECT_SECRETS_MASTER_KEY", "").strip()
    if not raw_key:
        raise ConfigSnapshotError("PROJECT_SECRETS_MASTER_KEY is required")
    try:
        return Fernet(raw_key.encode("ascii"))
    except (UnicodeEncodeError, ValueError) as exc:
        raise ConfigSnapshotError("invalid PROJECT_SECRETS_MASTER_KEY") from exc


def _load_keyring() -> MultiFernet:
    primary = _load_primary_fernet()
    keys = [primary]
    previous_raw = os.environ.get("PROJECT_SECRETS_PREVIOUS_MASTER_KEYS", "")
    for item in previous_raw.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            keys.append(Fernet(candidate.encode("ascii")))
        except (UnicodeEncodeError, ValueError) as exc:
            raise ConfigSnapshotError(
                "invalid key in PROJECT_SECRETS_PREVIOUS_MASTER_KEYS"
            ) from exc
    return MultiFernet(keys)


def _assert_not_symlink(path: pathlib.Path, label: str) -> None:
    if path.is_symlink():
        raise ConfigSnapshotError(f"{label} must not be a symlink: {path}")


def _collect_project_configs(project_dir: pathlib.Path) -> list[tuple[str, pathlib.Path]]:
    _assert_not_symlink(project_dir, "project directory")
    if not project_dir.is_dir():
        raise ConfigSnapshotError(f"project directory not found: {project_dir}")

    collected: list[tuple[str, pathlib.Path]] = []
    for entry in sorted(project_dir.iterdir(), key=lambda p: p.name):
        name = entry.name
        if name == "nginx":
            continue
        if not ALLOWED_CONFIG_RE.fullmatch(name):
            continue
        _assert_not_symlink(entry, f"config entry {name}")
        if not stat.S_ISREG(entry.lstat().st_mode):
            raise ConfigSnapshotError(f"config entry is not a regular file: {name}")
        collected.append((name, entry))

    nginx_dir = project_dir / "nginx"
    if nginx_dir.exists() or nginx_dir.is_symlink():
        _assert_not_symlink(nginx_dir, "project nginx directory")
        if not nginx_dir.is_dir():
            raise ConfigSnapshotError("project nginx entry is not a directory")
        for entry in sorted(nginx_dir.iterdir(), key=lambda p: p.name):
            rel = f"nginx/{entry.name}"
            if not ALLOWED_CONFIG_RE.fullmatch(rel):
                continue
            _assert_not_symlink(entry, f"config entry {rel}")
            if not stat.S_ISREG(entry.lstat().st_mode):
                raise ConfigSnapshotError(f"config entry is not a regular file: {rel}")
            collected.append((rel, entry))

    if not collected:
        raise ConfigSnapshotError(f"no project config files found in {project_dir}")
    if not any(rel == ".env" for rel, _ in collected):
        raise ConfigSnapshotError(f"project .env not found in {project_dir}")
    return collected


def _build_tar_bytes(entries: list[tuple[str, pathlib.Path]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, path in entries:
            data = path.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mode = 0o600 if rel == ".env" else (stat.S_IMODE(path.lstat().st_mode) & 0o644)
            info.uid = 0
            info.gid = 0
            info.mtime = int(path.lstat().st_mtime)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _write_private_atomic(output_path: pathlib.Path, content: bytes) -> None:
    _assert_not_symlink(output_path, "output snapshot")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".tmp",
        dir=str(output_path.parent),
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, output_path)
        os.chmod(output_path, 0o600)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def capture_snapshot(
    project_dir: pathlib.Path,
    output_path: pathlib.Path,
    project_uuid: str,
    project_ref: str = "",
) -> dict[str, object]:
    normalized_uuid = _normalize_uuid(project_uuid)
    primary = _load_primary_fernet()
    entries = _collect_project_configs(project_dir)
    payload = _build_tar_bytes(entries)

    dek = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ciphertext = AESGCM(dek).encrypt(nonce, payload, _aad(normalized_uuid))
    wrapped_dek = primary.encrypt(dek).decode("ascii")

    envelope = {
        "format": ENVELOPE_FORMAT,
        "algorithm": ENVELOPE_ALGORITHM,
        "project_uuid": normalized_uuid,
        "project_ref": project_ref.strip().lower(),
        "file_count": len(entries),
        "wrapped_dek": wrapped_dek,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    _write_private_atomic(output_path, encoded)
    return {"file_count": len(entries), "project_uuid": normalized_uuid}


def _open_snapshot(
    archive_path: pathlib.Path,
    expected_uuid: str | None,
) -> tuple[str, bytes]:
    _assert_not_symlink(archive_path, "config snapshot archive")
    if not archive_path.is_file():
        raise ConfigSnapshotError(f"config snapshot not found: {archive_path}")
    keyring = _load_keyring()
    try:
        envelope = json.loads(archive_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigSnapshotError("invalid config snapshot envelope") from exc

    if not isinstance(envelope, dict):
        raise ConfigSnapshotError("config snapshot envelope must be an object")
    if envelope.get("format") != ENVELOPE_FORMAT:
        raise ConfigSnapshotError("unsupported config snapshot format")
    if envelope.get("algorithm") != ENVELOPE_ALGORITHM:
        raise ConfigSnapshotError("unsupported config snapshot algorithm")

    snapshot_uuid = _normalize_uuid(str(envelope.get("project_uuid", "")))
    if expected_uuid is not None:
        normalized_expected = _normalize_uuid(expected_uuid)
        if snapshot_uuid != normalized_expected:
            raise ConfigSnapshotError(
                f"config snapshot uuid mismatch ({snapshot_uuid} != {normalized_expected})"
            )

    wrapped_dek = envelope.get("wrapped_dek")
    nonce_b64 = envelope.get("nonce")
    ciphertext_b64 = envelope.get("ciphertext")
    if not all(isinstance(v, str) and v for v in (wrapped_dek, nonce_b64, ciphertext_b64)):
        raise ConfigSnapshotError("config snapshot envelope is incomplete")

    try:
        dek = keyring.decrypt(wrapped_dek.encode("ascii"))
    except (InvalidToken, UnicodeEncodeError) as exc:
        raise ConfigSnapshotError("unable to unwrap config snapshot key") from exc
    if len(dek) != 32:
        raise ConfigSnapshotError("invalid config snapshot data key length")

    try:
        nonce = base64.b64decode(nonce_b64, validate=True)
        ciphertext = base64.b64decode(ciphertext_b64, validate=True)
    except ValueError as exc:
        raise ConfigSnapshotError("invalid base64 payload in config snapshot") from exc
    if len(nonce) != 12 or not ciphertext:
        raise ConfigSnapshotError("invalid encrypted payload in config snapshot")

    try:
        payload = AESGCM(dek).decrypt(nonce, ciphertext, _aad(snapshot_uuid))
    except Exception as exc:
        raise ConfigSnapshotError("config snapshot authentication failed") from exc
    return snapshot_uuid, payload


def _validate_and_read_members(payload: bytes) -> list[tuple[str, bytes]]:
    members_data: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tf:
            for member in tf.getmembers():
                if (
                    member.issym()
                    or member.islnk()
                    or member.isdev()
                    or not member.isreg()
                ):
                    raise ConfigSnapshotError(
                        f"unsupported entry in config snapshot: {member.name}"
                    )
                rel = pathlib.PurePosixPath(member.name)
                if rel.is_absolute() or ".." in rel.parts:
                    raise ConfigSnapshotError(
                        f"unsafe path in config snapshot: {member.name}"
                    )
                normalized = rel.as_posix()
                if not ALLOWED_CONFIG_RE.fullmatch(normalized):
                    raise ConfigSnapshotError(
                        f"disallowed path in config snapshot: {normalized}"
                    )
                if normalized in seen:
                    raise ConfigSnapshotError(
                        f"duplicate entry in config snapshot: {normalized}"
                    )
                seen.add(normalized)
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise ConfigSnapshotError(
                        f"failed to read entry from config snapshot: {normalized}"
                    )
                members_data.append((normalized, extracted.read()))
    except tarfile.TarError as exc:
        raise ConfigSnapshotError("corrupt tar payload in config snapshot") from exc
    if not members_data:
        raise ConfigSnapshotError("config snapshot payload is empty")
    return members_data


def decrypt_snapshot(
    archive_path: pathlib.Path,
    dest_dir: pathlib.Path | None,
    expected_uuid: str | None,
    *,
    verify_only: bool,
) -> dict[str, object]:
    snapshot_uuid, payload = _open_snapshot(archive_path, expected_uuid)
    entries = _validate_and_read_members(payload)
    file_names = [name for name, _ in entries]

    if verify_only:
        return {"verified": True, "project_uuid": snapshot_uuid, "files": file_names}

    assert dest_dir is not None
    _assert_not_symlink(dest_dir, "destination directory")
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)

    stage_dir = pathlib.Path(
        tempfile.mkdtemp(prefix=".config-restore.", dir=str(dest_dir.parent))
    )
    try:
        os.chmod(stage_dir, 0o700)
        for rel, data in entries:
            target = stage_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(target.parent, 0o700)
            target.write_bytes(data)
            os.chmod(target, 0o600)
        for rel, _ in entries:
            src = stage_dir / rel
            dst = dest_dir / rel
            _assert_not_symlink(dst.parent, "destination parent")
            dst.parent.mkdir(parents=True, exist_ok=True)
            if rel.startswith("nginx/"):
                os.chmod(dst.parent, 0o700)
            _assert_not_symlink(dst, f"destination file {rel}")
            os.replace(src, dst)
            os.chmod(dst, 0o600)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    return {"verified": True, "project_uuid": snapshot_uuid, "files": file_names}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Encrypt or decrypt project config snapshots.")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture")
    cap.add_argument("--project-dir", required=True, type=pathlib.Path)
    cap.add_argument("--output", required=True, type=pathlib.Path)
    cap.add_argument("--project-uuid", required=True)
    cap.add_argument("--project-ref", default="")

    dec = sub.add_parser("decrypt")
    dec.add_argument("--archive", required=True, type=pathlib.Path)
    dec.add_argument("--dest")
    dec.add_argument("--project-uuid")
    dec.add_argument("--verify-only", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "capture":
            result = capture_snapshot(
                args.project_dir,
                args.output,
                args.project_uuid,
                args.project_ref,
            )
        else:
            if not args.verify_only and (args.dest is None or not args.dest.strip()):
                raise ConfigSnapshotError(
                    "--dest must be a non-empty path unless --verify-only is set"
                )
            dest_path = pathlib.Path(args.dest) if not args.verify_only else None
            result = decrypt_snapshot(
                args.archive,
                dest_path,
                args.project_uuid,
                verify_only=args.verify_only,
            )
    except ConfigSnapshotError as exc:
        print(f"backup_config_crypto: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
