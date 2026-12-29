from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from collections.abc import Iterable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def parse_previous_crypto_keys(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    seen: set[str] = set()
    keys: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            keys.append(cleaned)
    return tuple(keys)


def _derive_evp_key_iv(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    data = passphrase.encode("utf-8") + salt
    key_iv = b""
    last_hash = b""
    while len(key_iv) < 48:
        last_hash = hashlib.md5(last_hash + data).digest()
        key_iv += last_hash
    return key_iv[:32], key_iv[32:48]


def _candidate_passphrases(
    passphrase: str,
    previous_passphrases: Iterable[str] | None,
) -> tuple[str, ...]:
    raw_previous = (
        parse_previous_crypto_keys(os.getenv("PG_META_PREVIOUS_CRYPTO_KEYS"))
        if previous_passphrases is None
        else tuple(key.strip() for key in previous_passphrases if key and key.strip())
    )
    candidates: list[str] = [passphrase]
    for item in raw_previous:
        if item not in candidates:
            candidates.append(item)
    return tuple(candidates)


def postgres_meta_authorization(passphrase: str) -> str:
    """Derive the private metadata HTTP credential without exposing its cipher key."""
    if not isinstance(passphrase, str) or len(passphrase.encode()) < 16:
        raise RuntimeError("A private metadata transport key of at least 16 bytes is required")
    token = hmac.new(passphrase.encode(), b"postgres-meta-http-auth-v1", hashlib.sha256).hexdigest()
    return "Bearer " + token


def verify_postgres_meta_authorization(
    authorization_header: str,
    passphrase: str,
    *,
    previous_passphrases: Iterable[str] | None = None,
) -> bool:
    """Verify the metadata bearer credential against primary and previous keys."""
    if not isinstance(authorization_header, str) or not authorization_header:
        return False
    matched = False
    for candidate in _candidate_passphrases(passphrase, previous_passphrases):
        if len(candidate.encode("utf-8")) < 16:
            continue
        expected = postgres_meta_authorization(candidate)
        if hmac.compare_digest(authorization_header, expected):
            matched = True
    return matched


def encrypt_postgres_meta_uri(uri: str, passphrase: str) -> str:
    """Produce the OpenSSL/CryptoJS-compatible value expected by postgres-meta."""
    salt = os.urandom(8)
    key, iv = _derive_evp_key_iv(passphrase, salt)

    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    raw_uri = uri.encode("utf-8")
    pad_len = 16 - (len(raw_uri) % 16)
    padded_uri = raw_uri + bytes([pad_len] * pad_len)
    ciphertext = encryptor.update(padded_uri) + encryptor.finalize()
    return base64.b64encode(b"Salted__" + salt + ciphertext).decode("utf-8")


def decrypt_postgres_meta_uri(
    ciphertext: str,
    passphrase: str,
    *,
    previous_passphrases: Iterable[str] | None = None,
) -> str:
    """Decrypt an OpenSSL/CryptoJS payload trying primary then previous keys."""
    try:
        raw = base64.b64decode(ciphertext, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid base64 postgres-meta payload") from exc
    if len(raw) < 32 or not raw.startswith(b"Salted__"):
        raise ValueError("Invalid OpenSSL salted postgres-meta payload")
    salt = raw[8:16]
    encrypted = raw[16:]
    if len(encrypted) == 0 or len(encrypted) % 16 != 0:
        raise ValueError("Invalid AES block length in postgres-meta payload")

    for candidate in _candidate_passphrases(passphrase, previous_passphrases):
        key, iv = _derive_evp_key_iv(candidate, salt)
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        padded = decryptor.update(encrypted) + decryptor.finalize()
        pad_len = padded[-1]
        if pad_len < 1 or pad_len > 16 or padded[-pad_len:] != bytes([pad_len]) * pad_len:
            continue
        try:
            return padded[:-pad_len].decode("utf-8")
        except UnicodeDecodeError:
            continue
    raise ValueError("Unable to decrypt postgres-meta payload with configured keys")
