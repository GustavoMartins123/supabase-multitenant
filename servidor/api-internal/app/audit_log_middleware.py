"""Lightweight pure-ASGI audit logging middleware for control-plane requests."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import re
import sys
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
_PROJECT_PATH_PATTERNS = (
    re.compile(r"^/api/projects/(?!duplicate(?:/|$)|internal(?:/|$))([a-zA-Z0-9][a-zA-Z0-9_-]*)(?:/|$)"),
    re.compile(r"^/api/platform/(?:projects|pg-meta|props/project)/([a-z]{20})(?:/|$)"),
    re.compile(r"^/api/internal/projects/([a-zA-Z0-9][a-zA-Z0-9_-]*)(?:/|$)"),
)
_PROJECT_PARAM_KEYS = ("project_ref", "slug", "mailer_project", "ref")
_AUDIT_LOGGER_NAME = "control_plane.audit"


class _DynamicStdoutHandler(logging.Handler):
    """Emit each formatted line to the active sys.stdout without blocking state."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stdout.write(self.format(record) + "\n")
            sys.stdout.flush()
        except Exception:
            self.handleError(record)


def _get_audit_logger() -> logging.Logger:
    logger = logging.getLogger(_AUDIT_LOGGER_NAME)
    if not logger.handlers:
        handler = _DynamicStdoutHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def _format_utc_ts() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _classify_outcome(status: int) -> str:
    if 200 <= status < 400:
        return "success"
    if status in (401, 403, 429):
        return "denied"
    if 400 <= status < 500:
        return "client_error"
    if status >= 500:
        return "error"
    return "unknown"


def _header_value(scope: Scope, target_name: bytes) -> str:
    for name, value in scope.get("headers") or ():
        if name.lower() == target_name:
            try:
                return value.decode("latin-1").strip()
            except Exception:
                return ""
    return ""


def _resolve_request_id(scope: Scope) -> str:
    raw = _header_value(scope, b"x-request-id")
    if raw and _SAFE_REQUEST_ID_RE.fullmatch(raw):
        return raw
    return uuid.uuid4().hex


def _extract_verified_token_actor(token: str, secret: str) -> str | None:
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return None
    _, encoded_payload, signature = parts
    try:
        encoded_bytes = encoded_payload.encode("ascii")
        signature_bytes = signature.encode("ascii")
        expected_bytes = hmac.new(
            secret.encode("utf-8"),
            encoded_bytes,
            hashlib.sha256,
        ).hexdigest().encode("ascii")
    except UnicodeEncodeError:
        return None
    if not hmac.compare_digest(signature_bytes, expected_bytes):
        return None
    try:
        padded = encoded_payload + ("=" * (-len(encoded_payload) % 4))
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError, binascii.Error):
        return None
    if not isinstance(payload, dict):
        return None
    raw_sub = payload.get("sub")
    if not raw_sub:
        return None
    try:
        return str(uuid.UUID(str(raw_sub)))
    except ValueError:
        return None


def _resolve_actor_id(
    scope: Scope,
    state: dict[str, Any],
    *,
    internal_service: str | None,
    user_token_secret: str | None,
) -> str | None:
    for key in ("actor_id", "user_id", "edge_actor_label"):
        value = state.get(key)
        if value:
            return str(value)
    studio_identity = state.get("studio_identity")
    if isinstance(studio_identity, dict):
        for key in ("user_id", "sub", "id"):
            value = studio_identity.get(key)
            if value:
                return str(value)
    if internal_service == "studio-nginx" and user_token_secret:
        token = _header_value(scope, b"x-user-token")
        if token:
            return _extract_verified_token_actor(token, user_token_secret)
    return None


def _resolve_project_ref(scope: Scope, state: dict[str, Any], path: str) -> str | None:
    state_ref = state.get("project_ref")
    if state_ref:
        return str(state_ref)
    path_params = scope.get("path_params")
    if isinstance(path_params, dict):
        for key in _PROJECT_PARAM_KEYS:
            value = path_params.get(key)
            if value:
                return str(value)
    for pattern in _PROJECT_PATH_PATTERNS:
        match = pattern.match(path)
        if match:
            return match.group(1)
    return None


class AuditLogMiddleware:
    """Emit one structured JSON audit event per HTTP request without I/O overhead."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        logger: logging.Logger | None = None,
        user_token_secret: str | None = None,
    ) -> None:
        self.app = app
        self._logger = logger if logger is not None else _get_audit_logger()
        self._user_token_secret = user_token_secret

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "")
        request_id = _resolve_request_id(scope)
        client = scope.get("client")
        client_ip = str(client[0]) if client and client[0] else None
        status_code: int | None = None
        raised = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException:
            raised = True
            if status_code is None:
                status_code = 500
            raise
        finally:
            final_status = status_code if status_code is not None else (500 if raised else 499)
            if not (path == "/healthz" and final_status == 200):
                try:
                    state = scope.get("state")
                    state_map = state if isinstance(state, dict) else {}
                    raw_service = state_map.get("internal_service")
                    internal_service = str(raw_service) if raw_service else None
                    entry = {
                        "event": "control_plane_access",
                        "ts": _format_utc_ts(),
                        "request_id": request_id,
                        "method": method,
                        "path": path,
                        "status": final_status,
                        "outcome": _classify_outcome(final_status),
                        "internal_service": internal_service,
                        "actor_id": _resolve_actor_id(
                            scope,
                            state_map,
                            internal_service=internal_service,
                            user_token_secret=self._user_token_secret,
                        ),
                        "project_ref": _resolve_project_ref(scope, state_map, path),
                        "duration_ms": round((time.perf_counter() - start) * 1000.0, 3),
                        "client_ip": client_ip,
                    }
                    self._logger.info(json.dumps(entry, separators=(",", ":"), ensure_ascii=False))
                except Exception:
                    # Audit emission failures must never replace the HTTP response.
                    pass
