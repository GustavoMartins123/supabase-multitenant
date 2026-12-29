"""Behavioral tests for non-blocking template validation, unified timeouts, and adaptive cache."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import importlib.util
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_ROOT = ROOT / "servidor" / "template-service"


def _load_template_service():
    previous_policy = sys.modules.get("policy")
    policy_spec = importlib.util.spec_from_file_location(
        "template_service_policy", TEMPLATE_ROOT / "policy.py"
    )
    assert policy_spec is not None and policy_spec.loader is not None
    policy_mod = importlib.util.module_from_spec(policy_spec)
    service_spec = importlib.util.spec_from_file_location(
        "template_service_module", TEMPLATE_ROOT / "service.py"
    )
    assert service_spec is not None and service_spec.loader is not None
    service_mod = importlib.util.module_from_spec(service_spec)
    try:
        sys.modules["policy"] = policy_mod
        policy_spec.loader.exec_module(policy_mod)
        service_spec.loader.exec_module(service_mod)
    finally:
        if previous_policy is None:
            sys.modules.pop("policy", None)
        else:
            sys.modules["policy"] = previous_policy
    return service_mod


service = _load_template_service()


class TemplateServiceScaleTests(unittest.IsolatedAsyncioTestCase):
    async def test_engine_runs_policy_validation_off_event_loop_and_uses_cpu_concurrency(self) -> None:
        engine = service.Engine(binary="/bin/false", render_timeout=2.0)
        expected_slots = max(1, os.cpu_count() or 1)
        self.assertEqual(engine.slots._value, expected_slots)

        loop_tid = threading.get_ident()
        validator_tid: list[int] = []
        ticks = 0

        def slow_validate(_body, _approved, _kind):
            validator_tid.append(threading.get_ident())
            time.sleep(0.15)

        async def fake_run(*_args, **_kwargs):
            return {"html": "<p>ok</p>"}

        async def ticker():
            nonlocal ticks
            for _ in range(5):
                await asyncio.sleep(0.02)
                ticks += 1

        with (
            patch.object(service, "validate", slow_validate),
            patch.object(engine, "run", fake_run),
        ):
            html, _ = await asyncio.gather(
                engine.render(
                    "confirmation",
                    "<a href='{{ .ConfirmationURL }}'>go</a>",
                    approved=["https://example.test"],
                    enforce_policy=True,
                ),
                ticker(),
            )
        self.assertEqual(html, "<p>ok</p>")
        self.assertEqual(len(validator_tid), 1)
        self.assertNotEqual(validator_tid[0], loop_tid)
        self.assertGreaterEqual(ticks, 3)

    async def test_resolve_bounds_engine_preview_inside_unified_timeout(self) -> None:
        tenant = str(uuid.uuid4())
        row = {
            "body": "<a href='{{ .ConfirmationURL }}'>custom</a>",
            "allowed_origins": '["https://example.test"]',
            "policy_version": service.POLICY_VERSION,
            "published_version": 1,
            "migration_signature": None,
            "default_body": None,
            "default_version": None,
            "default_signature": None,
        }

        class FakeConn:
            async def fetchrow(self, *_args):
                return row

        class FakePool:
            @asynccontextmanager
            async def acquire(self):
                yield FakeConn()

        class SlowEngine:
            async def preview(self, *_args, **_kwargs):
                await asyncio.sleep(2.0)
                return "<p>late</p>"

        templates = service.Templates(
            FakePool(),
            {"confirmation": "<p>default</p>"},
            SlowEngine(),
            "a" * 64,
            resolve_timeout=0.1,
            memory_pressure_fn=lambda _incoming: False,
        )
        started = time.monotonic()
        body, source = await templates.resolve(tenant, "confirmation")
        elapsed = time.monotonic() - started
        self.assertEqual((body, source), ("<p>default</p>", "default"))
        self.assertLess(elapsed, 0.8)

    def test_adaptive_cache_prunes_expired_and_evicts_lru_on_memory_pressure(self) -> None:
        pressure = {"high": False}
        templates = service.Templates(
            None,
            {"confirmation": "<p>default</p>"},
            object(),
            "a" * 64,
            ttl=60,
            memory_pressure_fn=lambda _incoming: pressure["high"],
        )
        self.assertIsNone(templates.capacity)
        self.assertIsNone(templates.max_cache_bytes)

        # Exceeding old fixed 1024 item count works without thrashing when memory allows.
        for idx in range(1100):
            templates.cache_put((f"t{idx}", "confirmation"), f"<p>{idx}</p>", "override")
        self.assertEqual(len(templates.cache), 1100)

        # Expired entries are purged before evicting live entries.
        templates.cache_put(("expired", "confirmation"), "<p>old</p>", "override", ttl=-1)
        templates.cache_put(("fresh", "confirmation"), "<p>new</p>", "override")
        self.assertNotIn(("expired", "confirmation"), templates.cache)
        self.assertIn(("fresh", "confirmation"), templates.cache)

        # Real memory pressure signal evicts least-recently-used entries cleanly.
        pressure["high"] = True
        templates.cache_put(("final", "confirmation"), "<p>final</p>", "override")
        self.assertEqual(list(templates.cache.keys()), [("final", "confirmation")])

    def test_throttle_never_drops_active_windows_and_prunes_only_expired(self) -> None:
        templates = service.Templates(
            None,
            {"confirmation": "<p>default</p>"},
            object(),
            "a" * 64,
            memory_pressure_fn=lambda _incoming: False,
        )
        for _ in range(12):
            templates.throttle("tenant-hot", "actor-hot", "mutation")
        for idx in range(4200):
            templates.throttle(f"tenant-{idx}", f"actor-{idx}", "mutation")

        with self.assertRaises(HTTPException) as ctx:
            templates.throttle("tenant-hot", "actor-hot", "mutation")
        self.assertEqual(ctx.exception.status_code, 429)

        # Backdate one expired entry at the head; next call prunes it without dropping active windows.
        templates.requests[("tenant-hot", "actor-hot", "mutation")] = (time.monotonic() - 120.0, 12)
        templates.throttle("tenant-new", "actor-new", "mutation")
        self.assertNotIn(("tenant-hot", "actor-hot", "mutation"), templates.requests)
        self.assertGreater(len(templates.requests), 4100)


if __name__ == "__main__":
    unittest.main()
