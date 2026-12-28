import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
GEOIP_MAIN = ROOT / "servidor/traefik/geoip/main.py"
REAL_MMDB = ROOT / "servidor/traefik/geoip/GeoLite2-Country.mmdb"


def _ensure_maxminddb_module():
    try:
        import maxminddb  # noqa: F401
        return False
    except ModuleNotFoundError:
        class InvalidDatabaseError(RuntimeError):
            pass

        class FakeReader:
            def __init__(self, payload: bytes):
                if payload == b"VALID-COUNTRY":
                    self._db_type = "GeoLite2-Country"
                    self._record = {"country": {"iso_code": "US"}}
                elif payload == b"VALID-CITY":
                    self._db_type = "GeoLite2-City"
                    self._record = {"country": {"iso_code": "US"}}
                else:
                    raise InvalidDatabaseError("Invalid MaxMind DB")

            def metadata(self):
                return types.SimpleNamespace(database_type=self._db_type)

            def get(self, _ip):
                return self._record

            def close(self):
                pass

        errors_module = types.ModuleType("maxminddb.errors")
        errors_module.InvalidDatabaseError = InvalidDatabaseError
        module = types.ModuleType("maxminddb")
        module.MODE_MMAP_EXT = 1
        module.MODE_MEMORY = 2
        module.errors = errors_module
        module.open_database = lambda path, _mode=0: FakeReader(Path(path).read_bytes())
        sys.modules["maxminddb"] = module
        sys.modules["maxminddb.errors"] = errors_module
        return True


_USING_FAKE_MMDB = _ensure_maxminddb_module()


def _load_geoip():
    spec = importlib.util.spec_from_file_location("geoip_lookup_reload_main", GEOIP_MAIN)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _CountingLock:
    def __init__(self):
        self._inner = threading.Lock()
        self.acquisitions = 0

    def __enter__(self):
        self._inner.acquire()
        self.acquisitions += 1
        return self

    def __exit__(self, *exc):
        self._inner.release()


class GeoIPLookupReloadTests(unittest.TestCase):
    def setUp(self):
        self.mod = _load_geoip()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.db = self.dir / "GeoLite2-Country.mmdb"
        self.lock = _CountingLock()
        self.valid_bytes = b"VALID-COUNTRY" if _USING_FAKE_MMDB else REAL_MMDB.read_bytes()
        self.wrong_type_bytes = b"VALID-CITY"
        self.replace_file(self.valid_bytes)
        patcher_db = mock.patch.object(self.mod, "DATABASE", self.db)
        patcher_lock = mock.patch.object(self.mod, "_reload_lock", self.lock)
        patcher_db.start()
        patcher_lock.start()
        self.addCleanup(patcher_db.stop)
        self.addCleanup(patcher_lock.stop)

    def replace_file(self, payload: bytes):
        tmp = self.dir / "next.mmdb"
        tmp.write_bytes(payload)
        tmp.replace(self.db)

    def test_steady_state_is_lock_free_and_does_not_reopen(self):
        self.mod._reload_database()
        self.assertEqual(self.lock.acquisitions, 1)
        with mock.patch.object(
            self.mod, "_open_snapshot", side_effect=AssertionError("unexpected reload")
        ):
            result = self.mod.lookup("8.8.8.8")
            self.assertEqual(result["country"]["iso_code"], "US")
            self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")
        self.assertEqual(self.lock.acquisitions, 1)

    def test_corrupt_and_restored_database_take_effect_immediately_without_polling(self):
        self.mod._reload_database()
        self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")

        self.replace_file(b"invalid-mmdb")
        with self.assertRaises(HTTPException) as ctx:
            self.mod.lookup("8.8.8.8")
        self.assertEqual(ctx.exception.status_code, 503)
        acquisitions_after_corrupt = self.lock.acquisitions

        with self.assertRaises(HTTPException) as ctx_repeat:
            self.mod.lookup("8.8.8.8")
        self.assertEqual(ctx_repeat.exception.status_code, 503)
        self.assertEqual(self.lock.acquisitions, acquisitions_after_corrupt)

        self.replace_file(self.valid_bytes)
        restored = self.mod.lookup("8.8.8.8")
        self.assertEqual(restored["country"]["iso_code"], "US")
        self.assertEqual(self.lock.acquisitions, acquisitions_after_corrupt + 1)

    def test_deleted_and_restored_database_fail_closed_and_recover_immediately(self):
        self.mod._reload_database()
        self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")

        self.db.unlink()
        with self.assertRaises(HTTPException) as ctx:
            self.mod.lookup("8.8.8.8")
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(self.mod._state, (None, None))

        if _USING_FAKE_MMDB:
            self.replace_file(self.valid_bytes)
        else:
            shutil.copyfile(REAL_MMDB, self.dir / "restored.mmdb")
            (self.dir / "restored.mmdb").replace(self.db)
        self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")

    def test_unexpected_database_type_fails_closed_immediately(self):
        self.mod._reload_database()
        self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")
        real_open = self.mod._open_snapshot

        def wrong_type_reader(_source):
            return types.SimpleNamespace(
                metadata=lambda: types.SimpleNamespace(database_type="GeoLite2-City"),
                close=lambda: None,
            )

        self.replace_file(self.wrong_type_bytes)
        with mock.patch.object(self.mod, "_open_snapshot", side_effect=wrong_type_reader):
            with self.assertRaises(HTTPException) as ctx:
                self.mod.lookup("8.8.8.8")
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertIsNone(self.mod._state[0])

        self.replace_file(self.valid_bytes)
        with mock.patch.object(self.mod, "_open_snapshot", side_effect=real_open):
            self.assertEqual(self.mod.lookup("8.8.8.8")["country"]["iso_code"], "US")

    def test_concurrent_reloads_coalesce_to_a_single_open(self):
        self.mod._reload_database()
        self.replace_file(self.valid_bytes)
        barrier = threading.Barrier(6)
        open_calls = 0
        count_lock = threading.Lock()
        real_open = self.mod._open_snapshot

        def counting_open(source):
            nonlocal open_calls
            with count_lock:
                open_calls += 1
            return real_open(source)

        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(self.mod.lookup("8.8.8.8")["country"]["iso_code"])
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(self.mod, "_open_snapshot", side_effect=counting_open):
            threads = [threading.Thread(target=worker) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)

        self.assertEqual(errors, [])
        self.assertEqual(results, ["US"] * 6)
        self.assertEqual(open_calls, 1)

    def test_explicit_reload_retries_unhealthy_signature(self):
        self.replace_file(b"invalid-mmdb")
        with self.assertRaises(HTTPException):
            self.mod.lookup("8.8.8.8")
        self.assertIsNone(self.mod._state[0])
        attempts = 0
        real_open = self.mod._open_snapshot

        def counting_open(source):
            nonlocal attempts
            attempts += 1
            return real_open(source)

        with mock.patch.object(self.mod, "_open_snapshot", side_effect=counting_open):
            self.mod._reload_database(only_if_changed=True)
            self.assertEqual(attempts, 0)
            self.mod._reload_database()
            self.assertEqual(attempts, 1)


if __name__ == "__main__":
    unittest.main()
