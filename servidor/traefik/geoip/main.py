"""Local country lookup with lock-free atomic reader swap and reload triggers."""

from contextlib import asynccontextmanager
import ctypes
import ipaddress
import os
from pathlib import Path
import re
import select
import signal
import struct
import tempfile
import threading

from fastapi import FastAPI, HTTPException, Response
import maxminddb

DATABASE = Path('/data/GeoLite2-Country.mmdb')
_IN_ATTRIB = 0x00000004
_IN_CLOSE_WRITE = 0x00000008
_IN_MOVED_FROM = 0x00000040
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_DELETE = 0x00000200
_IN_DELETE_SELF = 0x00000400
_IN_MOVE_SELF = 0x00000800
_WATCH_MASK = (
    _IN_ATTRIB
    | _IN_CLOSE_WRITE
    | _IN_MOVED_FROM
    | _IN_MOVED_TO
    | _IN_CREATE
    | _IN_DELETE
    | _IN_DELETE_SELF
    | _IN_MOVE_SELF
)
_INOTIFY_EVENT_HEADER = struct.Struct('iIII')
_VALID_TYPES = frozenset({'GeoLite2-Country', 'GeoIP2-Country'})

_state: tuple[object | None, tuple[int, int, int] | None] = (None, None)
_reload_lock = threading.Lock()
_stop_event = threading.Event()
_reload_event = threading.Event()
_watcher_thread: threading.Thread | None = None


def _open_snapshot(source: Path):
    data = source.read_bytes()
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix='geoip-', suffix='.mmdb')
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
            return maxminddb.open_database(temp_path, maxminddb.MODE_MMAP_EXT)
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
    except (OSError, AttributeError, ValueError):
        return maxminddb.open_database(str(source), maxminddb.MODE_MEMORY)


def _file_signature(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def _reload_database(*, only_if_changed: bool = False) -> None:
    global _state
    with _reload_lock:
        current_reader, current_generation = _state
        generation = _file_signature(DATABASE)
        if generation is None:
            _state = (None, None)
            return
        if generation == current_generation and (only_if_changed or current_reader is not None):
            return
        try:
            opened = _open_snapshot(DATABASE)
            if opened.metadata().database_type not in _VALID_TYPES:
                opened.close()
                raise ValueError('Invalid country database')
            _state = (opened, generation)
        except OSError:
            _state = (None, None)
        except (ValueError, maxminddb.errors.InvalidDatabaseError):
            _state = (None, generation)


def _open_inotify_fd(directory: Path) -> int | None:
    try:
        libc = ctypes.CDLL('libc.so.6', use_errno=True)
        inotify_init1 = libc.inotify_init1
        inotify_init1.argtypes = [ctypes.c_int]
        inotify_init1.restype = ctypes.c_int
        inotify_add_watch = libc.inotify_add_watch
        inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        inotify_add_watch.restype = ctypes.c_int
        fd = inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            return None
        wd = inotify_add_watch(fd, os.fsencode(directory), _WATCH_MASK)
        if wd < 0:
            os.close(fd)
            return None
        return fd
    except (OSError, AttributeError):
        return None


def _drain_inotify(fd: int) -> bool:
    relevant = False
    target_name = os.fsencode(DATABASE.name)
    while True:
        try:
            data = os.read(fd, 4096)
        except BlockingIOError:
            break
        except OSError:
            return True
        if not data:
            break
        offset = 0
        length = len(data)
        while offset + _INOTIFY_EVENT_HEADER.size <= length:
            _, mask, _, name_len = _INOTIFY_EVENT_HEADER.unpack_from(data, offset)
            offset += _INOTIFY_EVENT_HEADER.size
            name = data[offset : offset + name_len].rstrip(b'\x00')
            offset += name_len
            if not name or name == target_name or (mask & (_IN_DELETE_SELF | _IN_MOVE_SELF)):
                relevant = True
    return relevant


def _watch_loop() -> None:
    fd = _open_inotify_fd(DATABASE.parent)
    try:
        while not _stop_event.is_set():
            if _reload_event.is_set():
                _reload_event.clear()
                _reload_database()
                continue
            if fd is None:
                _stop_event.wait(0.5)
                _reload_database()
                continue
            readable, _, _ = select.select([fd], [], [], 0.5)
            if readable and _drain_inotify(fd):
                _reload_database()
            else:
                _reload_database()
    finally:
        if fd is not None:
            os.close(fd)


def _handle_sighup(_signum, _frame) -> None:
    _reload_event.set()


@asynccontextmanager
async def lifespan(_app):
    global _watcher_thread
    _stop_event.clear()
    _reload_event.clear()
    _reload_database()
    previous_handler = signal.signal(signal.SIGHUP, _handle_sighup)
    _watcher_thread = threading.Thread(target=_watch_loop, name='geoip-reloader', daemon=True)
    _watcher_thread.start()
    try:
        yield
    finally:
        _stop_event.set()
        if _watcher_thread is not None:
            _watcher_thread.join(timeout=2)
            _watcher_thread = None
        signal.signal(signal.SIGHUP, previous_handler)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def lookup(ip=None):
    reader, generation = _state
    current = _file_signature(DATABASE)
    if current is None:
        if reader is not None or generation is not None:
            _reload_database(only_if_changed=True)
        raise HTTPException(503, 'Country database unavailable')
    if current != generation:
        _reload_database(only_if_changed=True)
        reader, _ = _state
    if reader is None:
        raise HTTPException(503, 'Country database unavailable')
    try:
        return reader.get(ip) if ip is not None else None
    except (OSError, ValueError, maxminddb.errors.InvalidDatabaseError):
        raise HTTPException(503, 'Country database unavailable') from None


@app.get('/healthz')
def healthz():
    _reload_database()
    lookup()
    return {'status': 'ok'}


@app.get('/v1/ip/country/{ip}')
def get_country(ip: str):
    try:
        address = ipaddress.ip_address(ip)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
    except ValueError:
        raise HTTPException(400, 'Invalid IP address') from None
    record = lookup(str(address))
    if not record or 'country' not in record or 'iso_code' not in record['country']:
        raise HTTPException(404, 'Country unknown')
    country = record['country']['iso_code']
    if not isinstance(country, str) or not re.fullmatch('[A-Z]{2}', country):
        raise HTTPException(503, 'Invalid country record')
    return Response(content=country, media_type='text/plain', headers={'Cache-Control': 'no-store'})
