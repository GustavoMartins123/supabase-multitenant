"""Unit and behavior tests for Redis-backed internal HMAC replay protection."""

from __future__ import annotations

import asyncio
import errno
import json
import os
import pathlib
import secrets
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor" / "api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ.setdefault("DB_DSN", "postgresql://u:p@localhost:5432/db")
os.environ.setdefault("HOST_AGENT_HMAC_SECRET", "x" * 32)
try:
    from cryptography.fernet import Fernet

    _keys = [Fernet.generate_key().decode() for _ in range(3)]
except Exception:
    _keys = ["x" * 44, "y" * 44, "z" * 44]
os.environ.setdefault("PROJECT_SECRETS_MASTER_KEY", _keys[0])
os.environ.setdefault("PG_META_CRYPTO_KEY", _keys[1])
os.environ.setdefault("STUDIO_SERVICE_KEY_ENCRYPTION_KEY", _keys[2])
os.environ.setdefault("NGINX_HMAC_SECRET", "v" * 32)
os.environ.setdefault("STUDIO_GATEWAY_HMAC_SECRET", "u" * 32)
os.environ.setdefault("PROJECTS_API_HMAC_SECRET", "t" * 32)
os.environ.setdefault("ASSISTANT_EXECUTION_HMAC_SECRET", "5" * 64)
os.environ.setdefault("INTERNAL_HMAC_REDIS_PASSWORD", "4" * 64)
os.environ.setdefault("LOGFLARE_PRIVATE_ACCESS_TOKEN", "s" * 16)

from redis import exceptions as redis_exceptions  # noqa: E402

from app import internal_service_auth as isa  # noqa: E402
from app import runtime_config  # noqa: E402
from app.internal_hmac import build_internal_hmac_headers  # noqa: E402


class FakeRedisNonceClient:
    def __init__(self, *, yield_before_set: bool = False) -> None:
        self.keys: dict[str, tuple[str, int | None]] = {}
        self.calls: list[tuple[str, str, bool, int | None]] = []
        self.error: Exception | None = None
        self.yield_before_set = yield_before_set
        self.closed = False

    async def set(
        self,
        key: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool | None:
        self.calls.append((key, value, nx, ex))
        if self.yield_before_set:
            await asyncio.sleep(0)
        if self.error is not None:
            raise self.error
        if nx and key in self.keys:
            return None
        self.keys[key] = (value, ex)
        return True

    async def aclose(self) -> None:
        self.closed = True


async def _call_middleware(
    middleware: isa.InternalServiceAuthenticationMiddleware,
    *,
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes = b"{}",
) -> tuple[int, dict]:
    raw_headers = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in headers.items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "headers": raw_headers,
    }
    delivered = False
    status_code = 0
    response_chunks: list[bytes] = []

    async def receive() -> dict:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            response_chunks.append(message.get("body", b""))

    await middleware(scope, receive, send)
    payload = json.loads(b"".join(response_chunks).decode("utf-8"))
    return status_code, payload


async def _ok_app(scope, receive, send) -> None:
    body = b'{"ok":true}'
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


def _signed_headers(nonce: str, *, path: str = "/projects", body: bytes = b"{}") -> dict[str, str]:
    return build_internal_hmac_headers(
        runtime_config.STUDIO_GATEWAY_HMAC_SECRET,
        "POST",
        f"http://projects-api:8000{path}",
        body,
        service="studio-nginx",
        nonce=nonce,
    )


class InternalHmacRedisNoncesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        isa._nonce_expirations.clear()
        await isa.close_internal_nonce_client()
        self.redis = FakeRedisNonceClient()
        self.client_patcher = mock.patch.object(
            isa, "_get_nonce_redis_client", return_value=self.redis
        )
        self.client_patcher.start()
        self.middleware = isa.InternalServiceAuthenticationMiddleware(_ok_app)

    async def asyncTearDown(self) -> None:
        self.client_patcher.stop()
        isa._nonce_expirations.clear()
        await isa.close_internal_nonce_client()

    async def test_atomic_set_nx_ex_uses_lowercase_namespaced_key(self) -> None:
        nonce = "AB" * 16
        expected_ttl = runtime_config.INTERNAL_HMAC_MAX_SKEW_SECONDS * 2 + 5
        claimed = await isa._claim_nonce_in_redis(
            "studio-nginx", nonce, ttl=expected_ttl
        )
        self.assertTrue(claimed)
        self.assertEqual(
            self.redis.calls,
            [
                (
                    f"internal:hmac:studio-nginx:{nonce.lower()}",
                    "1",
                    True,
                    expected_ttl,
                )
            ],
        )

    async def test_same_worker_replay_short_circuits_before_redis(self) -> None:
        nonce = secrets.token_hex(16)
        headers = _signed_headers(nonce)
        first_status, first_body = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        second_status, second_body = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        self.assertEqual((first_status, first_body), (200, {"ok": True}))
        self.assertEqual(second_status, 401)
        self.assertEqual(
            second_body["detail"], "Unauthorized: Replayed internal HMAC signature"
        )
        self.assertEqual(len(self.redis.calls), 1)

    async def test_cross_worker_replay_rejected_via_redis(self) -> None:
        nonce = secrets.token_hex(16)
        headers = _signed_headers(nonce)
        first_status, _ = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        isa._nonce_expirations.clear()
        second_status, second_body = await _call_middleware(
            self.middleware, method="POST", path="/projects", headers=headers
        )
        self.assertEqual(first_status, 200)
        self.assertEqual(second_status, 401)
        self.assertEqual(
            second_body["detail"], "Unauthorized: Replayed internal HMAC signature"
        )
        self.assertEqual(len(self.redis.calls), 2)

    async def test_concurrent_same_nonce_allows_only_one_claim(self) -> None:
        self.redis.yield_before_set = True
        nonce = secrets.token_hex(16)
        now = float(int(time.time()))
        results = await asyncio.gather(
            isa._claim_nonce("studio-nginx", nonce, now=now),
            isa._claim_nonce("studio-nginx", nonce, now=now),
        )
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.redis.calls), 2)

    async def test_redis_failures_fail_closed_503_without_polluting_memory(self) -> None:
        for exc in (
            redis_exceptions.ConnectionError("redis down"),
            redis_exceptions.TimeoutError("redis timeout"),
            redis_exceptions.NoPermissionError("NOPERM"),
        ):
            with self.subTest(exc=type(exc).__name__):
                nonce = secrets.token_hex(16)
                headers = _signed_headers(nonce)
                self.redis.error = exc
                status, payload = await _call_middleware(
                    self.middleware, method="POST", path="/projects", headers=headers
                )
                self.assertEqual(status, 503)
                self.assertEqual(
                    payload["detail"], "Internal replay protection is unavailable"
                )
                self.assertNotIn(f"studio-nginx:{nonce}", isa._nonce_expirations)

                self.redis.error = None
                retry_status, retry_payload = await _call_middleware(
                    self.middleware, method="POST", path="/projects", headers=headers
                )
                self.assertEqual((retry_status, retry_payload), (200, {"ok": True}))

                replay_status, _ = await _call_middleware(
                    self.middleware, method="POST", path="/projects", headers=headers
                )
                self.assertEqual(replay_status, 401)

    def test_pruning_removes_expired_only_without_count_cap(self) -> None:
        self.assertFalse(hasattr(isa, "_MAX_TRACKED_NONCES"))
        now = float(int(time.time()))
        isa._nonce_expirations.clear()
        for idx in range(50):
            isa._nonce_expirations[f"studio-nginx:expired-{idx}"] = now - 1
        active_count = 20_005
        for idx in range(active_count):
            isa._nonce_expirations[f"studio-nginx:active-{idx}"] = now + 60
        isa._prune_expired_nonces_locked(now)
        self.assertEqual(len(isa._nonce_expirations), active_count)
        self.assertNotIn("studio-nginx:expired-0", isa._nonce_expirations)
        self.assertIn("studio-nginx:active-0", isa._nonce_expirations)
        self.assertIn(f"studio-nginx:active-{active_count - 1}", isa._nonce_expirations)

    async def test_client_pool_options_and_close_lifecycle(self) -> None:
        self.client_patcher.stop()
        try:
            client = isa._get_nonce_redis_client()
            pool_kwargs = client.connection_pool.connection_kwargs
            self.assertEqual(pool_kwargs["host"], runtime_config.INTERNAL_HMAC_REDIS_HOST)
            self.assertEqual(pool_kwargs["port"], runtime_config.INTERNAL_HMAC_REDIS_PORT)
            self.assertEqual(
                pool_kwargs["username"], runtime_config.INTERNAL_HMAC_REDIS_USERNAME
            )
            self.assertEqual(
                pool_kwargs["password"], runtime_config.INTERNAL_HMAC_REDIS_PASSWORD
            )
            self.assertTrue(pool_kwargs["decode_responses"])
            self.assertEqual(pool_kwargs["socket_timeout"], 2)
            self.assertEqual(pool_kwargs["socket_connect_timeout"], 2)
            self.assertFalse(pool_kwargs["retry_on_timeout"])
            self.assertIsNone(pool_kwargs["lib_name"])
            self.assertIsNone(pool_kwargs["lib_version"])
            self.assertEqual(
                client.connection_pool.connection_class.__name__,
                "_PreResolvedRedisConnection",
            )

            await isa.close_internal_nonce_client()
            self.assertIsNone(isa._nonce_redis_client)
            self.assertIsNone(isa._nonce_redis_loop)

            fake = FakeRedisNonceClient()
            isa._nonce_redis_client = fake
            isa._nonce_redis_loop = asyncio.get_running_loop()
            await isa.close_internal_nonce_client()
            self.assertTrue(fake.closed)
            self.assertIsNone(isa._nonce_redis_client)
            await isa.close_internal_nonce_client()

            other_loop_fake = FakeRedisNonceClient()
            isa._nonce_redis_client = other_loop_fake
            isa._nonce_redis_loop = object()  # type: ignore[assignment]
            await isa.close_internal_nonce_client()
            self.assertFalse(other_loop_fake.closed)
            self.assertIsNone(isa._nonce_redis_client)
        finally:
            self.client_patcher.start()

    async def test_preresolved_connection_fallback_and_socket_cleanup(self) -> None:
        self.client_patcher.stop()
        try:
            client = isa._get_nonce_redis_client()
            conn_cls = client.connection_pool.connection_class
            conn = conn_cls(
                host="traffic-redis",
                port=6379,
                socket_connect_timeout=2,
            )
            created_socks: list[mock.MagicMock] = []
            ipv6_info = (10, 1, 6, "", ("::1", 6379, 0, 0))
            ipv4_info = (2, 1, 6, "", ("127.0.0.1", 6379))

            def make_sock(*_args, **_kwargs):
                sock = mock.MagicMock()
                created_socks.append(sock)
                return sock

            async def fake_sock_connect(sock, sockaddr):
                if sockaddr[0] == "::1":
                    raise OSError(errno.EAFNOSUPPORT, "Address family not supported")

            fake_writer = mock.MagicMock()
            fake_writer.transport.get_extra_info.return_value = mock.MagicMock()
            loop = asyncio.get_running_loop()
            with (
                mock.patch.object(
                    loop,
                    "getaddrinfo",
                    new=mock.AsyncMock(return_value=[ipv6_info, ipv4_info]),
                ),
                mock.patch.object(isa.socket, "socket", side_effect=make_sock),
                mock.patch.object(loop, "sock_connect", side_effect=fake_sock_connect),
                mock.patch.object(
                    isa.asyncio,
                    "open_connection",
                    new=mock.AsyncMock(return_value=(mock.MagicMock(), fake_writer)),
                ),
            ):
                await conn._connect()
            conn._writer = None
            conn._reader = None
            self.assertEqual(len(created_socks), 2)
            created_socks[0].close.assert_called_once()
            created_socks[1].close.assert_not_called()

            cancel_socks: list[mock.MagicMock] = []

            def make_cancel_sock(*_args, **_kwargs):
                sock = mock.MagicMock()
                cancel_socks.append(sock)
                return sock

            async def cancel_connect(_sock, _sockaddr):
                raise asyncio.CancelledError()

            conn2 = conn_cls(
                host="traffic-redis",
                port=6379,
                socket_connect_timeout=2,
            )
            with (
                mock.patch.object(
                    loop,
                    "getaddrinfo",
                    new=mock.AsyncMock(return_value=[ipv4_info]),
                ),
                mock.patch.object(isa.socket, "socket", side_effect=make_cancel_sock),
                mock.patch.object(loop, "sock_connect", side_effect=cancel_connect),
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await conn2._connect()
            self.assertEqual(len(cancel_socks), 1)
            cancel_socks[0].close.assert_called_once()
        finally:
            await isa.close_internal_nonce_client()
            self.client_patcher.start()

    def test_runtime_config_validation(self) -> None:
        from cryptography.fernet import Fernet as LocalFernet

        base_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(API_ROOT),
            "DB_DSN": "postgresql://u:p@localhost:5432/db",
            "HOST_AGENT_HMAC_SECRET": "h" * 32,
            "PROJECT_SECRETS_MASTER_KEY": LocalFernet.generate_key().decode(),
            "PG_META_CRYPTO_KEY": LocalFernet.generate_key().decode(),
            "STUDIO_SERVICE_KEY_ENCRYPTION_KEY": LocalFernet.generate_key().decode(),
            "NGINX_HMAC_SECRET": "n" * 32,
            "STUDIO_GATEWAY_HMAC_SECRET": "g" * 32,
            "PROJECTS_API_HMAC_SECRET": "p" * 32,
            "ASSISTANT_EXECUTION_HMAC_SECRET": "5" * 64,
            "INTERNAL_HMAC_REDIS_PASSWORD": "4" * 64,
            "LOGFLARE_PRIVATE_ACCESS_TOKEN": "l" * 16,
        }

        ok_proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import app.runtime_config as cfg; "
                "assert cfg.INTERNAL_HMAC_REDIS_HOST == 'traffic-redis'; "
                "assert cfg.INTERNAL_HMAC_REDIS_PORT == 6379; "
                "assert cfg.INTERNAL_HMAC_REDIS_USERNAME == 'internal_hmac'",
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)

        invalid_cases = (
            ("missing_password", {"INTERNAL_HMAC_REDIS_PASSWORD": None}),
            ("port_zero", {"INTERNAL_HMAC_REDIS_PORT": "0"}),
            ("port_overflow", {"INTERNAL_HMAC_REDIS_PORT": "65536"}),
            ("port_non_int", {"INTERNAL_HMAC_REDIS_PORT": "abc"}),
            (
                "matches_studio_hmac",
                {"INTERNAL_HMAC_REDIS_PASSWORD": base_env["STUDIO_GATEWAY_HMAC_SECRET"]},
            ),
            (
                "matches_projects_hmac",
                {"INTERNAL_HMAC_REDIS_PASSWORD": base_env["PROJECTS_API_HMAC_SECRET"]},
            ),
            ("missing_assistant_exec_secret", {"ASSISTANT_EXECUTION_HMAC_SECRET": None}),
            ("invalid_assistant_exec_secret", {"ASSISTANT_EXECUTION_HMAC_SECRET": "A" * 64}),
            (
                "assistant_exec_matches_gateway_hmac",
                {
                    "STUDIO_GATEWAY_HMAC_SECRET": "a" * 64,
                    "ASSISTANT_EXECUTION_HMAC_SECRET": "a" * 64,
                },
            ),
            (
                "assistant_exec_matches_redis_password",
                {"ASSISTANT_EXECUTION_HMAC_SECRET": base_env["INTERNAL_HMAC_REDIS_PASSWORD"]},
            ),
        )
        for label, overrides in invalid_cases:
            with self.subTest(case=label):
                env = dict(base_env)
                for key, value in overrides.items():
                    if value is None:
                        env.pop(key, None)
                    else:
                        env[key] = value
                proc = subprocess.run(
                    [sys.executable, "-c", "import app.runtime_config"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0, f"{label} unexpectedly succeeded")
                self.assertIn("RuntimeError", proc.stderr)


if __name__ == "__main__":
    unittest.main()
