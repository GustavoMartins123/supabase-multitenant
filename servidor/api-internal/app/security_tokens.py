from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
import uuid
from typing import Any

from fastapi import HTTPException, Request

USER_TOKEN_AUDIENCE = "projects-api"
_JTI_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")


def _decode_base64url_json(raw: str) -> dict[str, Any] | None:
    try:
        padded = raw + ("=" * (-len(raw) % 4))
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError, binascii.Error):
        return None
    return payload if isinstance(payload, dict) else None


def resolve_user_claims_from_hmac_token(
    request: Request,
    *,
    secret: str,
    max_clock_skew_seconds: int,
    now: int | None = None,
    previous_secrets: tuple[str, ...] | list[str] = (),
) -> tuple[uuid.UUID, dict[str, Any]]:
    user_id = resolve_user_id_from_hmac_token(
        request,
        secret=secret,
        max_clock_skew_seconds=max_clock_skew_seconds,
        now=now,
        previous_secrets=previous_secrets,
    )
    token = (request.headers.get("X-User-Token") or "").strip()
    payload = _decode_base64url_json(token.split(".", 2)[1])
    if payload is None:
        raise HTTPException(401, "Invalid X-User-Token payload")
    return user_id, payload


def resolve_user_id_from_hmac_token(
    request: Request,
    *,
    secret: str,
    max_clock_skew_seconds: int,
    now: int | None = None,
    previous_secrets: tuple[str, ...] | list[str] = (),
) -> uuid.UUID:
    token = (request.headers.get("X-User-Token") or "").strip()
    if not token:
        raise HTTPException(401, "X-User-Token ausente")

    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        raise HTTPException(401, "X-User-Token inválido")

    _, encoded_payload, signature = parts
    candidates: list[str] = [secret]
    for item in previous_secrets:
        if item and item not in candidates:
            candidates.append(item)
    try:
        encoded_bytes = encoded_payload.encode("ascii")
        signature_valid = False
        for candidate in candidates:
            expected_signature = hmac.new(
                candidate.encode("utf-8"),
                encoded_bytes,
                hashlib.sha256,
            ).hexdigest()
            if hmac.compare_digest(signature, expected_signature):
                signature_valid = True
    except UnicodeEncodeError as exc:
        raise HTTPException(401, "X-User-Token inválido") from exc

    if not signature_valid:
        raise HTTPException(401, "X-User-Token com assinatura inválida")

    payload = _decode_base64url_json(encoded_payload)
    if payload is None:
        raise HTTPException(401, "X-User-Token com payload inválido")

    current_time = int(time.time()) if now is None else now
    try:
        expires_at = int(payload.get("exp", 0))
        issued_at = int(payload.get("iat", 0))
    except (TypeError, ValueError) as exc:
        raise HTTPException(401, "X-User-Token com datas inválidas") from exc

    if expires_at <= current_time - max_clock_skew_seconds:
        raise HTTPException(401, "X-User-Token expirado")
    if issued_at > current_time + max_clock_skew_seconds:
        raise HTTPException(401, "X-User-Token emitido no futuro")

    audience = payload.get("aud")
    if audience is not None and audience != USER_TOKEN_AUDIENCE:
        raise HTTPException(401, "X-User-Token destinado a outro servico")

    jti = payload.get("jti")
    if jti is not None and not _JTI_RE.fullmatch(str(jti)):
        raise HTTPException(401, "X-User-Token com jti inválido")

    try:
        return uuid.UUID(str(payload.get("sub") or ""))
    except ValueError as exc:
        raise HTTPException(401, "X-User-Token sem usuário válido") from exc
