"""Autenticacao HMAC de chamadas Studio Gateway -> Projects API.

A identidade do servico e vinculada ao metodo, request-target, timestamp,
nonce e hash do body. A identidade/autorizacao do usuario permanece uma
camada separada por X-User-Token nas rotas que representam acoes humanas.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import contextmanager
import errno
import hashlib
import json
import math
import os
import pathlib
import re
import tempfile
import threading
import time
from typing import Any, Iterator

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
import zstandard

from app import runtime_config
from app.internal_hmac import (
    INTERNAL_HMAC_VERSION,
    request_target_from_scope,
    verify_internal_hmac_digest,
    verify_internal_hmac_signature,
)
from app.runtime_config import (
    INTERNAL_HMAC_MAX_SKEW_SECONDS,
    STUDIO_GATEWAY_HMAC_SECRET,
)

fcntl: Any
msvcrt: Any
if os.name == "nt":
    import msvcrt as _msvcrt

    msvcrt = _msvcrt
    fcntl = None
else:
    import fcntl as _fcntl

    fcntl = _fcntl
    msvcrt = None

_NONCE_RE = re.compile(r"^[0-9a-fA-F]{32,128}$")
_SIGNATURE_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_ZSTD_COMPRESS_LEVEL = 1
_BODY_SPOOL_MEMORY_BYTES = max(1, int(os.getenv("INTERNAL_HMAC_BODY_SPOOL_BYTES", str(1024 * 1024))))
_BODY_REPLAY_CHUNK_BYTES = 65536

_store_thread_lock = threading.Lock()
_nonce_expirations: OrderedDict[str, float] = OrderedDict()
_loaded_store_path: str | None = None
_loaded_store_sig: tuple[int, int, int] | None = None
_loaded_offset: int = 0
_journal_records: int = 0


def _json_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _resolve_store_path() -> pathlib.Path:
    raw = str(runtime_config.INTERNAL_HMAC_NONCE_STORE_PATH or "").strip()
    if not raw or raw.endswith(("/", "\\")):
        raise RuntimeError("INTERNAL_HMAC_NONCE_STORE_PATH must point to a file")
    path = pathlib.Path(raw)
    if path.exists() and path.is_dir():
        raise RuntimeError("INTERNAL_HMAC_NONCE_STORE_PATH must not be a directory")
    return path


def _reset_store_state_locked(store_path: str | None) -> None:
    global _loaded_store_path, _loaded_store_sig, _loaded_offset, _journal_records
    _nonce_expirations.clear()
    _loaded_store_path = store_path
    _loaded_store_sig = None
    _loaded_offset = 0
    _journal_records = 0


def _prune_expired_nonces_locked(now: float) -> None:
    while _nonce_expirations:
        first_key, expires_at = next(iter(_nonce_expirations.items()))
        if expires_at > now:
            break
        _nonce_expirations.pop(first_key, None)


def _record_nonce_in_memory_locked(cache_key: str, expires_at: float) -> None:
    existing = _nonce_expirations.get(cache_key)
    if existing is not None and existing >= expires_at:
        return
    _nonce_expirations[cache_key] = expires_at
    _nonce_expirations.move_to_end(cache_key)


@contextmanager
def _exclusive_file_lock(lock_path: pathlib.Path) -> Iterator[None]:
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\x00")
            os.lseek(fd, 0, os.SEEK_SET)
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EDEADLK):
                        raise
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
            else:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        os.close(fd)


def _compress_payload(payload: bytes) -> bytes:
    compressor = zstandard.ZstdCompressor(
        level=_ZSTD_COMPRESS_LEVEL,
        write_checksum=True,
    )
    return compressor.compress(payload)


def _decompress_zstd_frames(raw: bytes) -> list[bytes]:
    if not raw:
        raise ValueError("Empty internal HMAC nonce store")
    decompressor = zstandard.ZstdDecompressor()
    frames: list[bytes] = []
    view = memoryview(raw)
    pos = 0
    total = len(raw)
    while pos < total:
        if total - pos < 4 or bytes(view[pos : pos + 4]) != _ZSTD_MAGIC:
            raise ValueError("Invalid Zstd RFC 8878 frame magic")
        decomp = decompressor.decompressobj()
        out = decomp.decompress(view[pos:])
        if not decomp.eof:
            raise ValueError("Truncated Zstd frame")
        consumed = (total - pos) - len(decomp.unused_data)
        if consumed <= 0:
            raise ValueError("Malformed Zstd frame")
        frames.append(out)
        pos += consumed
    return frames


def _parse_frame_records(frames: list[bytes]) -> list[tuple[str, float]]:
    records: list[tuple[str, float]] = []
    for frame_bytes in frames:
        text = frame_bytes.decode("utf-8")
        for line in text.splitlines():
            if not line:
                raise ValueError("Empty record in internal HMAC nonce store")
            entry = json.loads(line)
            if not isinstance(entry, dict) or set(entry.keys()) != {"k", "e"}:
                raise ValueError("Invalid entry schema in internal HMAC nonce store")
            key = entry["k"]
            expires_at = entry["e"]
            if not isinstance(key, str) or ":" not in key:
                raise ValueError("Invalid nonce key in internal HMAC nonce store")
            if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
                raise ValueError("Invalid nonce expiry in internal HMAC nonce store")
            expires_float = float(expires_at)
            if not math.isfinite(expires_float):
                raise ValueError("Non-finite nonce expiry in internal HMAC nonce store")
            records.append((key, expires_float))
    if not records:
        raise ValueError("Internal HMAC nonce store frame contained no records")
    return records


def _encode_record(cache_key: str, expires_at: float) -> bytes:
    return (
        json.dumps({"k": cache_key, "e": expires_at}, separators=(",", ":")).encode(
            "utf-8"
        )
        + b"\n"
    )


def _stat_signature(st: os.stat_result) -> tuple[int, int, int]:
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _fsync_parent_dir(parent: pathlib.Path) -> None:
    if os.name == "nt" or not hasattr(os, "O_DIRECTORY"):
        return
    dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EBADF):
            raise
    finally:
        os.close(dir_fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    total = len(data)
    while written < total:
        count = os.write(fd, view[written:])
        if count <= 0:
            raise OSError("Short write to internal HMAC nonce store")
        written += count


def _atomic_write_snapshot(store_path: pathlib.Path, entries: list[tuple[str, float]]) -> os.stat_result:
    ordered = sorted(entries, key=lambda item: item[1])
    raw_payload = b"".join(_encode_record(key, exp) for key, exp in ordered)
    compressed = _compress_payload(raw_payload)
    fd, tmp_name = tempfile.mkstemp(
        dir=store_path.parent,
        prefix=f".{store_path.name}.",
        suffix=".tmp",
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        if os.name != "nt":
            os.fchmod(fd, 0o600)
        _write_all(fd, compressed)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp_path, store_path)
        _fsync_parent_dir(store_path.parent)
        return os.stat(store_path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def _append_journal_frame(store_path: pathlib.Path, cache_key: str, expires_at: float) -> os.stat_result:
    compressed = _compress_payload(_encode_record(cache_key, expires_at))
    fd = os.open(store_path, os.O_RDWR | os.O_APPEND, 0o600)
    try:
        prev_size = os.fstat(fd).st_size
        try:
            _write_all(fd, compressed)
            os.fsync(fd)
        except OSError:
            try:
                os.ftruncate(fd, prev_size)
                os.fsync(fd)
            except OSError:
                pass
            raise
        return os.fstat(fd)
    finally:
        os.close(fd)


def _sync_store_locked(store_path: pathlib.Path, *, now: float) -> bool:
    global _loaded_store_sig, _loaded_offset, _journal_records
    try:
        st = os.stat(store_path)
    except FileNotFoundError:
        return False

    sig = _stat_signature(st)
    if sig == _loaded_store_sig and _nonce_expirations:
        return True

    can_tail = (
        _loaded_store_sig is not None
        and st.st_ino == _loaded_store_sig[0]
        and st.st_size > _loaded_offset
        and st.st_mtime_ns >= _loaded_store_sig[1]
    )
    if can_tail:
        with store_path.open("rb") as handle:
            handle.seek(_loaded_offset)
            raw = handle.read()
        records = _parse_frame_records(_decompress_zstd_frames(raw))
        for key, exp in records:
            if exp > now:
                _record_nonce_in_memory_locked(key, exp)
        _journal_records += len(records)
        _loaded_offset += len(raw)
        _loaded_store_sig = sig
        return True

    with store_path.open("rb") as handle:
        raw = handle.read()
    records = _parse_frame_records(_decompress_zstd_frames(raw))
    merged: dict[str, float] = {}
    for key, exp in _nonce_expirations.items():
        if exp > now:
            merged[key] = exp
    for key, exp in records:
        if exp > now and exp > merged.get(key, float("-inf")):
            merged[key] = exp
    _nonce_expirations.clear()
    for key, exp in sorted(merged.items(), key=lambda item: item[1]):
        _nonce_expirations[key] = exp
    _journal_records = len(records)
    _loaded_offset = len(raw)
    _loaded_store_sig = sig
    return True


def _claim_nonce_sync(
    service: str,
    nonce: str,
    *,
    now: float,
    ttl: int,
    store_path: pathlib.Path,
) -> bool:
    global _loaded_store_sig, _loaded_offset, _journal_records
    cache_key = f"{service}:{nonce.lower()}"
    path_str = str(store_path)
    with _store_thread_lock:
        if _loaded_store_path != path_str:
            _reset_store_state_locked(path_str)
        _prune_expired_nonces_locked(now)
        current_expiry = _nonce_expirations.get(cache_key)
        if current_expiry is not None and current_expiry > now:
            return False

        store_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = store_path.with_name(store_path.name + ".lock")
        with _exclusive_file_lock(lock_path):
            exists = _sync_store_locked(store_path, now=now)
            _prune_expired_nonces_locked(now)
            current_expiry = _nonce_expirations.get(cache_key)
            if current_expiry is not None and current_expiry > now:
                return False

            expires_at = now + ttl
            active_items = [
                (key, exp) for key, exp in _nonce_expirations.items() if exp > now
            ]
            projected_active = len(active_items) + 1
            projected_total = _journal_records + 1
            projected_expired = projected_total - projected_active

            if not exists or (
                projected_expired > 0 and projected_expired >= projected_active
            ):
                active_items.append((cache_key, expires_at))
                new_stat = _atomic_write_snapshot(store_path, active_items)
                _journal_records = projected_active
            else:
                new_stat = _append_journal_frame(store_path, cache_key, expires_at)
                _journal_records = projected_total

            _record_nonce_in_memory_locked(cache_key, expires_at)
            _loaded_offset = new_stat.st_size
            _loaded_store_sig = _stat_signature(new_stat)
            return True


async def close_internal_nonce_client() -> None:
    with _store_thread_lock:
        _reset_store_state_locked(None)


async def _claim_nonce(service: str, nonce: str, *, now: float) -> bool:
    """Registra nonce por toda a janela na qual o timestamp seria aceito.

    O dicionario em RAM rejeita replays locais em O(1); novos nonces sao
    serializados entre workers via flock e persistidos em frames Zstd RFC 8878.
    Falhas de E/S ou corrupcao do arquivo falham fechado (503) sem poluir RAM.
    """
    ttl = INTERNAL_HMAC_MAX_SKEW_SECONDS * 2 + 5
    store_path = _resolve_store_path()
    return await asyncio.to_thread(
        _claim_nonce_sync,
        service,
        nonce,
        now=now,
        ttl=ttl,
        store_path=store_path,
    )


def _validate_internal_headers(
    request: Request,
) -> tuple[str, int, str, str, str] | JSONResponse:
    headers = request.headers
    version = headers.get("X-Internal-Version") or ""
    service = headers.get("X-Internal-Service") or ""
    raw_timestamp = headers.get("X-Internal-Timestamp") or ""
    nonce = headers.get("X-Internal-Nonce") or ""
    signature = headers.get("X-Internal-Signature") or ""

    if version != INTERNAL_HMAC_VERSION:
        return _json_error(401, "Unauthorized: Missing or unsupported internal HMAC version")
    if service != "studio-nginx":
        return _json_error(403, "Forbidden: Internal service is not allowed")
    if not _NONCE_RE.fullmatch(nonce):
        return _json_error(401, "Unauthorized: Invalid internal HMAC nonce")
    if not _SIGNATURE_RE.fullmatch(signature):
        return _json_error(401, "Unauthorized: Invalid internal HMAC signature")

    try:
        timestamp = int(raw_timestamp)
    except ValueError:
        return _json_error(401, "Unauthorized: Invalid internal HMAC timestamp")

    now = int(time.time())
    if abs(now - timestamp) > INTERNAL_HMAC_MAX_SKEW_SECONDS:
        return _json_error(401, "Unauthorized: Expired internal HMAC signature")

    return service, timestamp, nonce, signature, version


async def _verify_internal_body_hash_and_nonce(
    request: Request,
    body_hash: str,
    parsed: tuple[str, int, str, str, str],
) -> JSONResponse | None:
    service, timestamp, nonce, signature, version = parsed
    target = request_target_from_scope(request.scope)
    candidates: list[str] = [runtime_config.STUDIO_GATEWAY_HMAC_SECRET or STUDIO_GATEWAY_HMAC_SECRET]
    for previous_secret in getattr(runtime_config, "STUDIO_GATEWAY_HMAC_SECRET_PREVIOUS", ()):
        if previous_secret and previous_secret not in candidates:
            candidates.append(previous_secret)
    signature_valid = False
    for candidate_secret in candidates:
        if verify_internal_hmac_digest(
            candidate_secret,
            service=service,
            method=request.method,
            target=target,
            body_hash=body_hash,
            timestamp=timestamp,
            nonce=nonce,
            signature=signature,
            version=version,
        ):
            signature_valid = True
    if not signature_valid:
        return _json_error(403, "Forbidden: Invalid internal HMAC signature")

    now = int(time.time())
    try:
        claimed = await _claim_nonce(service, nonce, now=float(now))
    except Exception:  # noqa: BLE001
        return _json_error(503, "Internal replay protection is unavailable")
    if not claimed:
        return _json_error(401, "Unauthorized: Replayed internal HMAC signature")

    request.state.internal_service = service
    return None


async def _verify_internal_body_and_nonce(
    request: Request,
    body: bytes,
    parsed: tuple[str, int, str, str, str],
) -> JSONResponse | None:
    return await _verify_internal_body_hash_and_nonce(
        request,
        hashlib.sha256(body).hexdigest(),
        parsed,
    )


def _hash_and_spool_chunk(spool: tempfile.SpooledTemporaryFile[bytes], hasher, chunk: bytes) -> None:
    hasher.update(chunk)
    spool.write(chunk)


async def authenticate_internal_request(request: Request) -> JSONResponse | None:
    """Exige internal-hmac-v1 em toda a Projects API, exceto healthz."""
    if request.url.path == "/healthz":
        return None

    parsed = _validate_internal_headers(request)
    if isinstance(parsed, JSONResponse):
        return parsed

    hasher = hashlib.sha256()
    async for chunk in request.stream():
        if chunk:
            hasher.update(chunk)
    return await _verify_internal_body_hash_and_nonce(request, hasher.hexdigest(), parsed)


class InternalServiceAuthenticationMiddleware:
    """Camada externa ASGI pura que valida a identidade criptografica do caller."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        spool_max_memory_bytes: int | None = None,
        replay_chunk_bytes: int = _BODY_REPLAY_CHUNK_BYTES,
    ) -> None:
        self.app = app
        self._spool_max_memory_bytes = (
            _BODY_SPOOL_MEMORY_BYTES
            if spool_max_memory_bytes is None
            else max(1, spool_max_memory_bytes)
        )
        self._replay_chunk_bytes = max(1, replay_chunk_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        if request.url.path == "/healthz":
            await self.app(scope, receive, send)
            return

        parsed = _validate_internal_headers(request)
        if isinstance(parsed, JSONResponse):
            await parsed(scope, receive, send)
            return

        hasher = hashlib.sha256()
        spool = tempfile.SpooledTemporaryFile(max_size=self._spool_max_memory_bytes)
        total_bytes = 0
        spilled = False
        try:
            more_body = True
            while more_body:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                if chunk:
                    next_total = total_bytes + len(chunk)
                    if spilled or next_total > self._spool_max_memory_bytes:
                        await asyncio.to_thread(_hash_and_spool_chunk, spool, hasher, chunk)
                        spilled = True
                    else:
                        hasher.update(chunk)
                        spool.write(chunk)
                    total_bytes = next_total
                more_body = bool(message.get("more_body", False))

            auth_error = await _verify_internal_body_hash_and_nonce(
                request, hasher.hexdigest(), parsed
            )
            if auth_error is not None:
                await auth_error(scope, receive, send)
                return

            if spilled:
                await asyncio.to_thread(spool.seek, 0)
            else:
                spool.seek(0)

            offset = 0
            replay_done = False

            async def replay_receive() -> Message:
                nonlocal offset, replay_done
                if replay_done:
                    return await receive()
                if total_bytes == 0:
                    replay_done = True
                    spool.close()
                    return {"type": "http.request", "body": b"", "more_body": False}
                if spilled:
                    chunk = await asyncio.to_thread(spool.read, self._replay_chunk_bytes)
                else:
                    chunk = spool.read(self._replay_chunk_bytes)
                offset += len(chunk)
                has_more = offset < total_bytes and bool(chunk)
                if not has_more:
                    replay_done = True
                    if spilled:
                        await asyncio.to_thread(spool.close)
                    else:
                        spool.close()
                return {"type": "http.request", "body": chunk, "more_body": has_more}

            await self.app(scope, replay_receive, send)
        finally:
            if not spool.closed:
                if spilled:
                    await asyncio.to_thread(spool.close)
                else:
                    spool.close()
