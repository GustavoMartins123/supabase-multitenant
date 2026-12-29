#!/usr/bin/env python3
"""Render local Studio runtime files without placing secrets in tracked YAML."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


REPO_ROOT = Path(__file__).resolve().parents[1]
STUDIO_ROOT = REPO_ROOT / "studio"
SERVER_ENV = REPO_ROOT / "servidor" / ".env"
STUDIO_ENV = STUDIO_ROOT / ".env"
CONFIG_TEMPLATE = STUDIO_ROOT / "authelia" / "configuration.yml.template"
CONFIG_TARGET = STUDIO_ROOT / "authelia" / "configuration.runtime.yml"
SECRETS_ROOT = STUDIO_ROOT / "secrets" / "authelia"
SSL_ROOT = STUDIO_ROOT / "authelia" / "ssl"

AUTHELIA_RUNTIME_SEEDS = (
    ("users_database.yml", 0o644),
    ("ids.yml", 0o644),
)
AUTHELIA_RUNTIME_EMPTY = (
    ("notifications.txt", 0o644),
    ("db.sqlite3", 0o644),
)

# A chave da CA fica no diretorio de secrets, que nao e bind-mounted em /config:
# so os arquivos declarados como docker secrets entram nos containers.
CA_KEY_NAME = "ca.key"

SECRET_FILES = ("JWT_SECRET", "SESSION_SECRET", "STORAGE_ENCRYPTION_KEY", "STUDIO_BOOTSTRAP_TOKEN", "REDIS_SESSION_PASSWORD")
INTERNAL_SERVICE_HMAC_KEYS = (
    "STUDIO_GATEWAY_HMAC_SECRET",
    "PROJECTS_API_HMAC_SECRET",
)
STUDIO_ANALYTICS_HMAC_KEY = "STUDIO_ANALYTICS_HMAC_SECRET"


class RuntimeConfigError(RuntimeError):
    pass


def parse_origin(origin: str) -> tuple[str, str]:
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path not in {"", "/"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeConfigError("--studio-origin deve usar https://host[:porta]")
    try:
        parsed.port
    except ValueError as exc:
        raise RuntimeConfigError("porta invalida em --studio-origin") from exc
    host = parsed.hostname.lower()
    authority = f"[{host}]" if ":" in host else host
    if parsed.port is not None and parsed.port != 443:
        authority += f":{parsed.port}"
    return "https://" + authority, host


def render_configuration(template: str, *, origin: str, host: str) -> str:
    if "__STUDIO_ORIGIN__" not in template or "__STUDIO_HOST__" not in template:
        raise RuntimeConfigError("template do Authelia nao contem os marcadores esperados")
    rendered = template.replace("__STUDIO_ORIGIN__", origin)
    rendered = rendered.replace("__STUDIO_HOST__", host)
    if "__STUDIO_" in rendered:
        raise RuntimeConfigError("marcador do Authelia nao foi renderizado")
    return rendered


def _fsync_dir(directory: Path) -> None:
    if os.name == "nt" or not hasattr(os, "O_DIRECTORY"):
        return
    try:
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def atomic_write_bytes(path: Path, data: bytes, *, mode: int, replace: bool) -> None:
    if path.exists() and not replace:
        raise RuntimeConfigError(f"destino ja existe: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
        _fsync_dir(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def atomic_write(path: Path, content: str, *, mode: int, replace: bool) -> None:
    payload = content if content.endswith("\n") else f"{content}\n"
    atomic_write_bytes(path, payload.encode("utf-8"), mode=mode, replace=replace)


def seed_authelia_runtime_files(config_root: Path) -> tuple[str, ...]:
    """Materializa o runtime do Authelia a partir dos .example versionados.

    Nunca sobrescreve um arquivo existente: o conteudo vivo pertence ao
    Authelia, nao ao repositorio.
    """
    created: list[str] = []
    for name, mode in AUTHELIA_RUNTIME_SEEDS:
        target = config_root / name
        if target.exists():
            continue
        example = config_root / f"{name}.example"
        if not example.is_file():
            raise RuntimeConfigError(f"seed ausente: {example}")
        atomic_write(
            target,
            example.read_text(encoding="utf-8"),
            mode=mode,
            replace=False,
        )
        created.append(name)

    for name, mode in AUTHELIA_RUNTIME_EMPTY:
        target = config_root / name
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
        target.chmod(mode)
        created.append(name)

    return tuple(created)


def _read_env_value(content: str, key: str) -> str | None:
    match = re.search(rf"(?m)^{re.escape(key)}=(.*)$", content)
    if match is None:
        return None
    return match.group(1).strip()


def _set_env_value(content: str, key: str, value: str) -> str:
    pattern = re.compile(rf"(?m)^{re.escape(key)}=.*$")
    replacement = f"{key}={value}"
    if pattern.search(content):
        return pattern.sub(lambda _: replacement, content, count=1)
    separator = "" if not content or content.endswith("\n") else "\n"
    return f"{content}{separator}{replacement}\n"


def ensure_internal_service_hmac_secrets(
    server_env: Path = SERVER_ENV,
    studio_env: Path = STUDIO_ENV,
) -> bool:
    """Sincroniza chaves HMAC internas e mantém Analytics isolado no Studio.

    Instalacoes novas recebem segredos aleatorios distintos. Instalacoes
    existentes devem executar os scripts de migracao antes de subir uma versao
    que exija os novos valores; segredos explicitos nunca sao rotacionados aqui.
    """

    if not server_env.exists() and not studio_env.exists():
        return False
    if not server_env.is_file() or not studio_env.is_file():
        # O utilitario tambem pode ser usado isoladamente apenas para renderizar
        # Authelia/TLS; nesse caso nao transformamos ausencia de um .env em erro.
        return False

    server_content = server_env.read_text(encoding="utf-8")
    studio_content = studio_env.read_text(encoding="utf-8")
    retired_assistant_keys = {"OPENAI_API_KEY", "OPENAI_API_BASE_URL", "OPENAI_MODEL", "POSTGRES_USER", "POSTGRES_NGINX_PASSWORD", "POSTGRES_DB", "DATABASE_URL"}
    studio_content = "\n".join(
        line for line in studio_content.splitlines()
        if line.split("=", 1)[0].strip() not in retired_assistant_keys
    ) + "\n"
    resolved: dict[str, str] = {}

    for key in INTERNAL_SERVICE_HMAC_KEYS:
        server_value = _read_env_value(server_content, key) or ""
        studio_value = _read_env_value(studio_content, key) or ""
        if server_value and studio_value and server_value != studio_value:
            raise RuntimeConfigError(
                f"{key} diverge entre servidor/.env e studio/.env"
            )
        value = server_value or studio_value or secrets.token_hex(32)
        resolved[key] = value
        server_content = _set_env_value(server_content, key, value)
        studio_content = _set_env_value(studio_content, key, value)

    if resolved[INTERNAL_SERVICE_HMAC_KEYS[0]] == resolved[INTERNAL_SERVICE_HMAC_KEYS[1]]:
        raise RuntimeConfigError("segredos HMAC de servicos distintos nao podem ser iguais")

    analytics_secret = _read_env_value(studio_content, STUDIO_ANALYTICS_HMAC_KEY) or ""
    if not analytics_secret:
        analytics_secret = secrets.token_hex(32)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", analytics_secret):
        raise RuntimeConfigError("STUDIO_ANALYTICS_HMAC_SECRET deve conter 32 bytes em hexadecimal")
    if analytics_secret in resolved.values():
        raise RuntimeConfigError(
            "STUDIO_ANALYTICS_HMAC_SECRET deve ser distinto dos segredos de outros servicos"
        )
    studio_content = _set_env_value(
        studio_content,
        STUDIO_ANALYTICS_HMAC_KEY,
        analytics_secret,
    )

    server_mode = server_env.stat().st_mode & 0o777
    studio_mode = studio_env.stat().st_mode & 0o777
    atomic_write(
        server_env,
        server_content,
        mode=server_mode or 0o600,
        replace=True,
    )
    atomic_write(
        studio_env,
        studio_content,
        mode=studio_mode or 0o600,
        replace=True,
    )
    return True


def ensure_secret_files(root: Path, *, rotate: bool) -> tuple[Path, ...]:
    written: list[Path] = []
    for name in SECRET_FILES:
        path = root / name
        if path.exists() and not rotate:
            if not path.is_file() or not path.read_text(encoding="utf-8").strip():
                raise RuntimeConfigError(f"arquivo de segredo invalido: {path}")
            path.chmod(0o600)
            continue
        atomic_write(
            path,
            secrets.token_urlsafe(48),
            mode=0o600,
            replace=rotate,
        )
        written.append(path)
    return tuple(written)


def certificate_sans(host: str, dns_host: str | None = None, *, only_host: bool = False) -> str:
    entries = [] if only_host else ["DNS:authelia", "DNS:nginx", "DNS:localhost", "IP:127.0.0.1"]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        item = f"DNS:{host}"
    else:
        item = f"IP:{address.compressed}"
    if item not in entries:
        entries.append(item)
    if dns_host is not None:
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]*(?:\.[a-zA-Z0-9][a-zA-Z0-9-]*)+", dns_host):
            raise RuntimeConfigError("identidade DNS interna invalida")
        entries.append(f"DNS:{dns_host.lower()}")
    return ",".join(entries)


def _run_openssl(arguments: list[str], failure: str) -> str:
    process = subprocess.run(
        ["openssl", *arguments],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if process.returncode != 0:
        raise RuntimeConfigError(f"{failure}: {process.stderr.strip()}")
    return process.stdout


def _run_openssl_stdin(arguments: list[str], input_text: str, failure: str) -> str:
    process = subprocess.run(
        ["openssl", *arguments],
        input=input_text,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if process.returncode != 0:
        raise RuntimeConfigError(f"{failure}: {process.stderr.strip()}")
    return process.stdout


_PEM_CERT_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
    flags=re.DOTALL,
)
_CN_RE = re.compile(r"(?:^|[,\s/])CN\s*=\s*([^,/\n]+)")


def _split_pem_certificates(pem_text: str) -> list[str]:
    return [block.strip() + "\n" for block in _PEM_CERT_RE.findall(pem_text)]


def _parse_openssl_date(value: str) -> datetime:
    normalized = " ".join(value.strip().split())
    for fmt in ("%b %d %H:%M:%S %Y %Z", "%b %d %H:%M:%S %Y GMT"):
        try:
            return datetime.strptime(normalized, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise RuntimeConfigError(f"data OpenSSL invalida: {value!r}")


def _extract_subject_cn(subject_line: str) -> str | None:
    match = _CN_RE.search(subject_line)
    if not match:
        return None
    cn = match.group(1).strip()
    return cn or None


def _normalize_san_extension(output: str) -> str | None:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if "Subject Alternative Name" in line and index + 1 < len(lines):
            raw_entries = lines[index + 1]
            entries: list[str] = []
            for part in raw_entries.split(","):
                item = part.strip()
                if not item:
                    continue
                if item.startswith("IP Address:"):
                    entries.append("IP:" + item[len("IP Address:"):].strip())
                else:
                    entries.append(item)
            return ",".join(entries) if entries else None
    return None


def _cert_pubkey_fingerprint(pem_block: str) -> str:
    import hashlib

    pubkey = _run_openssl_stdin(
        ["x509", "-noout", "-pubkey"],
        pem_block,
        "openssl nao conseguiu ler a chave publica do certificado",
    )
    return hashlib.sha256(pubkey.encode("utf-8")).hexdigest()


def _private_key_pubkey_fingerprint(key_path: Path) -> str:
    import hashlib

    pubkey = _run_openssl(
        ["pkey", "-in", str(key_path), "-pubout"],
        "openssl nao conseguiu derivar a chave publica da chave privada",
    )
    return hashlib.sha256(pubkey.encode("utf-8")).hexdigest()


def _inspect_pem_certificate(pem_block: str, *, now: datetime) -> dict[str, object]:
    output = _run_openssl_stdin(
        ["x509", "-noout", "-dates", "-subject", "-serial", "-ext", "subjectAltName"],
        pem_block,
        "openssl nao conseguiu inspecionar o certificado",
    )
    not_before: datetime | None = None
    not_after: datetime | None = None
    subject = ""
    serial = ""
    for line in output.splitlines():
        if line.startswith("notBefore="):
            not_before = _parse_openssl_date(line.split("=", 1)[1])
        elif line.startswith("notAfter="):
            not_after = _parse_openssl_date(line.split("=", 1)[1])
        elif line.startswith("subject="):
            subject = line.split("=", 1)[1].strip()
        elif line.startswith("serial="):
            serial = line.split("=", 1)[1].strip()
    if not_before is None or not_after is None:
        raise RuntimeConfigError("openssl nao retornou datas de validade do certificado")
    remaining_days = (not_after - now).total_seconds() / 86400.0
    return {
        "pem": pem_block,
        "subject": subject,
        "cn": _extract_subject_cn(subject),
        "serial": serial,
        "san": _normalize_san_extension(output),
        "not_before": not_before,
        "not_after": not_after,
        "remaining_days": remaining_days,
        "expired": not_after <= now,
    }


def _leaf_signed_by_ca(leaf_path: Path, ca_pem: str, *, now: datetime) -> bool:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".pem", delete=False) as handle:
        handle.write(ca_pem)
        ca_tmp = Path(handle.name)
    try:
        args = ["verify", "-attime", str(int(now.timestamp())), "-CAfile", str(ca_tmp), str(leaf_path)]
        process = subprocess.run(
            ["openssl", *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return process.returncode == 0
    finally:
        if ca_tmp.exists():
            ca_tmp.unlink()


def _generate_ca_files(
    temporary_certificate: Path,
    temporary_key: Path,
    *,
    host: str,
    days: int = 1825,
) -> None:
    _run_openssl(
        [
            "req", "-x509", "-nodes",
            "-newkey", "rsa:3072",
            "-sha256",
            "-days", str(days),
            "-subj", f"/CN=Supabase Multitenant Internal CA ({host})",
            "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", str(temporary_key),
            "-out", str(temporary_certificate),
        ],
        "openssl nao conseguiu gerar a CA interna",
    )
    _fsync_file(temporary_key)
    _fsync_file(temporary_certificate)
    temporary_key.chmod(0o600)
    temporary_certificate.chmod(0o644)


def generate_ca(certificate: Path, private_key: Path, *, host: str, days: int = 1825) -> None:
    """Emite a ancora de confianca. A chave nunca entra no bind mount /config."""
    certificate.parent.mkdir(parents=True, exist_ok=True)
    private_key.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ca.", dir=certificate.parent) as name:
        temporary = Path(name)
        temporary_certificate = temporary / "ca.pem"
        temporary_key = temporary / "ca.key"
        _generate_ca_files(temporary_certificate, temporary_key, host=host, days=days)
        os.replace(temporary_certificate, certificate)
        _fsync_dir(certificate.parent)
        os.replace(temporary_key, private_key)
        _fsync_dir(private_key.parent)


def issue_server_certificate(
    root: Path,
    *,
    host: str,
    ca_certificate: Path,
    ca_key: Path,
    dns_host: str | None = None,
    only_host: bool = False,
    days: int = 825,
    san_override: str | None = None,
    cert_filename: str = "server.pem",
    key_filename: str = "server.key",
) -> None:
    """Emite a folha servida por nginx e Authelia, assinada pela CA.

    A folha nao pode assinar outros certificados (CA:FALSE, sem keyCertSign),
    entao comprometer o processo web nao permite forjar hosts internos.
    """
    certificate = root / cert_filename
    private_key = root / key_filename
    root.mkdir(parents=True, exist_ok=True)
    san_value = san_override if san_override else certificate_sans(host, dns_host, only_host=only_host)
    with tempfile.TemporaryDirectory(prefix=".tls.", dir=root) as name:
        temporary = Path(name)
        temporary_key = temporary / "server.key"
        temporary_csr = temporary / "server.csr"
        temporary_certificate = temporary / "server.pem"
        extensions = temporary / "server.ext"
        extensions.write_text(
            "\n".join(
                (
                    "basicConstraints=critical,CA:FALSE",
                    "keyUsage=critical,digitalSignature,keyEncipherment",
                    "extendedKeyUsage=serverAuth",
                    f"subjectAltName={san_value}",
                    "",
                )
            ),
            encoding="utf-8",
        )
        _run_openssl(
            [
                "req", "-nodes", "-new",
                "-newkey", "rsa:3072",
                "-sha256",
                "-subj", f"/CN={host}",
                "-keyout", str(temporary_key),
                "-out", str(temporary_csr),
            ],
            "openssl nao conseguiu gerar a CSR do servidor",
        )
        _run_openssl(
            [
                "x509", "-req",
                "-in", str(temporary_csr),
                "-CA", str(ca_certificate),
                "-CAkey", str(ca_key),
                "-CAcreateserial",
                "-CAserial", str(temporary / "ca.srl"),
                "-days", str(days),
                "-sha256",
                "-extfile", str(extensions),
                "-out", str(temporary_certificate),
            ],
            "openssl nao conseguiu assinar o certificado do servidor",
        )
        _fsync_file(temporary_key)
        _fsync_file(temporary_certificate)
        temporary_key.chmod(0o600)
        temporary_certificate.chmod(0o644)
        # Replace key before cert so watchers triggering on cert changes read the matching key.
        os.replace(temporary_key, private_key)
        os.replace(temporary_certificate, certificate)
        _fsync_dir(root)


def _tls_leaf_targets(
    *,
    ssl_root: Path,
    secrets_root: Path,
    server_tls_root: Path,
) -> dict[str, tuple[Path, Path, str, bool]]:
    return {
        "studio": (ssl_root / "server.pem", ssl_root / "server.key", "localhost", False),
        "traefik": (server_tls_root / "tls.crt", server_tls_root / "tls.key", "localhost", False),
        "assistant": (
            secrets_root.parent / "assistant" / "tls" / "server.pem",
            secrets_root.parent / "assistant" / "tls" / "server.key",
            "studio-assistant",
            True,
        ),
    }


def inspect_tls_certificates(
    *,
    ssl_root: Path = SSL_ROOT,
    secrets_root: Path = SECRETS_ROOT,
    server_tls_root: Path = REPO_ROOT / "servidor/traefik/certs/traefik",
    now: datetime | None = None,
) -> dict[str, object]:
    """Inspeciona validade e vinculo com a CA ativa dos certificados privados."""
    checked_at = datetime.now(timezone.utc) if now is None else now
    ca_cert_path = ssl_root / "ca.pem"
    ca_key_path = secrets_root / CA_KEY_NAME
    ca_info: dict[str, object] = {
        "cert_path": str(ca_cert_path),
        "key_path": str(ca_key_path),
        "present": ca_cert_path.is_file(),
        "key_present": ca_key_path.is_file(),
        "certs": [],
        "active_index": None,
        "active_remaining_days": None,
        "expired_count": 0,
        "valid_count": 0,
    }
    active_ca_pem: str | None = None
    if ca_cert_path.is_file():
        blocks = _split_pem_certificates(ca_cert_path.read_text(encoding="utf-8"))
        if not blocks:
            raise RuntimeConfigError(f"bundle de CA invalido ou vazio: {ca_cert_path}")
        certs = [_inspect_pem_certificate(block, now=checked_at) for block in blocks]
        key_fp = _private_key_pubkey_fingerprint(ca_key_path) if ca_key_path.is_file() else None
        active_index: int | None = None
        if key_fp is not None:
            for idx, block in enumerate(blocks):
                if _cert_pubkey_fingerprint(block) == key_fp:
                    active_index = idx
                    break
            if active_index is None:
                raise RuntimeConfigError(f"chave da CA nao corresponde a nenhum certificado em {ca_cert_path}")
        else:
            active_index = 0
        active_ca_pem = str(certs[active_index]["pem"])
        ca_info["certs"] = certs
        ca_info["active_index"] = active_index
        ca_info["active_remaining_days"] = certs[active_index]["remaining_days"]
        ca_info["expired_count"] = sum(1 for cert in certs if cert["expired"])
        ca_info["valid_count"] = sum(1 for cert in certs if not cert["expired"])

    leaves: dict[str, dict[str, object]] = {}
    targets = _tls_leaf_targets(
        ssl_root=ssl_root,
        secrets_root=secrets_root,
        server_tls_root=server_tls_root,
    )
    for name, (cert_path, key_path, default_host, only_host) in targets.items():
        if not cert_path.is_file():
            leaves[name] = {
                "cert_path": str(cert_path),
                "key_path": str(key_path),
                "present": False,
                "default_host": default_host,
                "only_host": only_host,
            }
            continue
        blocks = _split_pem_certificates(cert_path.read_text(encoding="utf-8"))
        if not blocks:
            raise RuntimeConfigError(f"certificado de servidor invalido: {cert_path}")
        details = _inspect_pem_certificate(blocks[0], now=checked_at)
        signed_by_active = (
            _leaf_signed_by_ca(cert_path, active_ca_pem, now=checked_at)
            if active_ca_pem is not None
            else False
        )
        leaves[name] = {
            "cert_path": str(cert_path),
            "key_path": str(key_path),
            "present": True,
            "default_host": default_host,
            "only_host": only_host,
            "subject": details["subject"],
            "cn": details["cn"],
            "serial": details["serial"],
            "san": details["san"],
            "not_before": details["not_before"],
            "not_after": details["not_after"],
            "remaining_days": details["remaining_days"],
            "expired": details["expired"],
            "signed_by_active_ca": signed_by_active,
        }

    return {
        "checked_at": checked_at,
        "ca": ca_info,
        "leaves": leaves,
    }


def _ca_host_label(subject: str) -> str:
    cn = _extract_subject_cn(subject) or ""
    match = re.fullmatch(r"Supabase Multitenant Internal CA \((.+)\)", cn)
    if match:
        return match.group(1).strip() or "localhost"
    return cn or "localhost"


def renew_private_tls_if_needed(
    *,
    ssl_root: Path = SSL_ROOT,
    secrets_root: Path = SECRETS_ROOT,
    server_tls_root: Path = REPO_ROOT / "servidor/traefik/certs/traefik",
    server_ca_target: Path | None = REPO_ROOT / "servidor/certs/ca.pem",
    leaf_renew_days: int = 30,
    ca_renew_days: int = 180,
    leaf_days: int = 825,
    ca_days: int = 1825,
    now: datetime | None = None,
) -> dict[str, object]:
    """Renova CA e folhas privadas proximo ao vencimento com overlap dual-CA."""
    if leaf_renew_days < 1 or ca_renew_days < 1 or leaf_days < 1 or ca_days < 1:
        raise RuntimeConfigError("prazos de renovacao e validade TLS devem ser positivos")

    checked_at = datetime.now(timezone.utc) if now is None else now
    before = inspect_tls_certificates(
        ssl_root=ssl_root,
        secrets_root=secrets_root,
        server_tls_root=server_tls_root,
        now=checked_at,
    )
    ca_info = before["ca"]
    assert isinstance(ca_info, dict)
    ca_cert_path = Path(str(ca_info["cert_path"]))
    ca_key_path = Path(str(ca_info["key_path"]))
    if not ca_info["present"] or not ca_info["key_present"]:
        raise RuntimeConfigError("CA ou chave da CA ausente para renovacao automatica")

    ca_certs = ca_info["certs"]
    assert isinstance(ca_certs, list)
    active_index = int(ca_info["active_index"])
    active_ca = ca_certs[active_index]
    active_remaining = float(active_ca["remaining_days"])

    renewed_ca = False
    pruned_expired_cas = 0
    synced_server_ca = False
    ca_bundle_changed = False
    active_ca_pem = str(active_ca["pem"])
    new_ca_bundle_bytes: bytes | None = None

    if active_remaining < ca_renew_days:
        ca_host = _ca_host_label(str(active_ca["subject"]))
        ca_key_path.parent.mkdir(parents=True, exist_ok=True)
        with (
            tempfile.TemporaryDirectory(prefix=".ca-renew.", dir=ssl_root) as cert_dir,
            tempfile.TemporaryDirectory(prefix=".ca-key-renew.", dir=ca_key_path.parent) as key_dir,
        ):
            new_cert_path = Path(cert_dir) / "ca.pem"
            new_key_path = Path(key_dir) / "ca.key"
            _generate_ca_files(new_cert_path, new_key_path, host=ca_host, days=ca_days)
            new_ca_pem = new_cert_path.read_text(encoding="utf-8").strip() + "\n"
            new_fp = _cert_pubkey_fingerprint(new_ca_pem)
            retained_pems = [new_ca_pem]
            for cert in ca_certs:
                if cert["expired"]:
                    pruned_expired_cas += 1
                    continue
                cert_pem = str(cert["pem"])
                if _cert_pubkey_fingerprint(cert_pem) != new_fp:
                    retained_pems.append(cert_pem)
            new_ca_bundle_bytes = "".join(retained_pems).encode("utf-8")
            atomic_write_bytes(ca_cert_path, new_ca_bundle_bytes, mode=0o644, replace=True)
            if server_ca_target is not None and server_ca_target.parent.is_dir():
                atomic_write_bytes(server_ca_target, new_ca_bundle_bytes, mode=0o644, replace=True)
                synced_server_ca = True
            os.replace(new_key_path, ca_key_path)
            _fsync_dir(ca_key_path.parent)
            active_ca_pem = new_ca_pem
            renewed_ca = True
            ca_bundle_changed = True
    else:
        retained_pems = []
        for idx, cert in enumerate(ca_certs):
            if cert["expired"] and idx != active_index:
                pruned_expired_cas += 1
                continue
            retained_pems.append(str(cert["pem"]))
        if pruned_expired_cas > 0:
            new_ca_bundle_bytes = "".join(retained_pems).encode("utf-8")
            atomic_write_bytes(ca_cert_path, new_ca_bundle_bytes, mode=0o644, replace=True)
            ca_bundle_changed = True

    if server_ca_target is not None and server_ca_target.parent.is_dir() and not synced_server_ca:
        current_ca_bytes = ca_cert_path.read_bytes()
        needs_sync = (
            ca_bundle_changed
            or not server_ca_target.is_file()
            or server_ca_target.read_bytes() != current_ca_bytes
        )
        if needs_sync:
            atomic_write_bytes(server_ca_target, current_ca_bytes, mode=0o644, replace=True)
            synced_server_ca = True

    renewed_leaves: list[str] = []
    leaves = before["leaves"]
    assert isinstance(leaves, dict)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".pem", delete=False) as handle:
        handle.write(active_ca_pem)
        signing_ca_path = Path(handle.name)
    try:
        for leaf_name, leaf in leaves.items():
            if not leaf["present"]:
                continue
            remaining = float(leaf["remaining_days"])
            needs_leaf = renewed_ca or remaining < leaf_renew_days or not bool(leaf["signed_by_active_ca"])
            if not needs_leaf:
                continue
            cert_path = Path(str(leaf["cert_path"]))
            key_path = Path(str(leaf["key_path"]))
            host = str(leaf.get("cn") or leaf["default_host"])
            san_override = str(leaf["san"]) if leaf.get("san") else None
            issue_server_certificate(
                cert_path.parent,
                host=host,
                ca_certificate=signing_ca_path,
                ca_key=ca_key_path,
                only_host=bool(leaf["only_host"]),
                days=leaf_days,
                san_override=san_override,
                cert_filename=cert_path.name,
                key_filename=key_path.name,
            )
            renewed_leaves.append(leaf_name)
    finally:
        if signing_ca_path.exists():
            signing_ca_path.unlink()

    after = inspect_tls_certificates(
        ssl_root=ssl_root,
        secrets_root=secrets_root,
        server_tls_root=server_tls_root,
        now=checked_at,
    )
    after_ca = after["ca"]
    assert isinstance(after_ca, dict)
    after_ca_certs = after_ca["certs"]
    assert isinstance(after_ca_certs, list)
    return {
        "renewed_ca": renewed_ca,
        "pruned_expired_cas": pruned_expired_cas,
        "ca_cert_count": len(after_ca_certs),
        "renewed_leaves": renewed_leaves,
        "synced_server_ca": synced_server_ca,
    }


def generate_certificate(
    root: Path,
    *,
    host: str,
    replace: bool,
    ca_key: Path,
    rotate_ca: bool = False,
) -> bool:
    """Garante CA + folha; devolve True quando a CA foi (re)criada.

    Rotacionar a CA obriga a redistribuir ca.pem para todos os servicos, por
    isso e explicito: o padrao preserva a ancora existente e so reemite a folha.
    """
    ca_certificate = root / "ca.pem"
    legacy_ca_key = root / "ca.key"
    server_certificate = root / "server.pem"

    if not rotate_ca and ca_certificate.exists() and not ca_key.exists():
        # Deploy anterior ao split: a chave da CA ainda vivia dentro de /config.
        if legacy_ca_key.is_file():
            ca_key.parent.mkdir(parents=True, exist_ok=True)
            os.replace(legacy_ca_key, ca_key)
            ca_key.chmod(0o600)

    have_ca = ca_certificate.is_file() and ca_key.is_file()
    if have_ca and not rotate_ca:
        if server_certificate.exists() and not replace:
            raise RuntimeConfigError(
                f"certificado local ja existe em {root}; use --force para troca-lo"
            )
        created_ca = False
    else:
        if have_ca and not replace:
            raise RuntimeConfigError(
                f"CA local ja existe em {root}; use --force para troca-la"
            )
        generate_ca(ca_certificate, ca_key, host=host)
        created_ca = True

    issue_server_certificate(
        root, host=host, ca_certificate=ca_certificate, ca_key=ca_key
    )
    # A chave da CA nao pode permanecer no diretorio montado em /config.
    if legacy_ca_key.exists():
        legacy_ca_key.unlink()
    return created_ca


def configure_assistant_runtime(
    secrets_root: Path = SECRETS_ROOT,
    ssl_root: Path = SSL_ROOT,
    *,
    server_env: Path = SERVER_ENV,
) -> None:
    assistant_root = secrets_root.parent / "assistant"
    assistant_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    local_keys: dict[str, str] = {}
    for name in ("MASTER_KEY", "GATEWAY_KEY"):
        path = assistant_root / name
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", value):
                raise RuntimeConfigError(f"secret do assistente invalido: {path}")
            path.chmod(0o600)
            local_keys[name] = value
        else:
            value = secrets.token_hex(32)
            atomic_write(path, value + "\n", mode=0o600, replace=False)
            local_keys[name] = value
    if local_keys["MASTER_KEY"] == local_keys["GATEWAY_KEY"]:
        raise RuntimeConfigError("MASTER_KEY e GATEWAY_KEY do assistente devem ser distintos")

    exec_path = assistant_root / "EXECUTION_HMAC_SECRET"
    exec_file_value = ""
    if exec_path.exists():
        exec_file_value = exec_path.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", exec_file_value):
            raise RuntimeConfigError(f"secret do assistente invalido: {exec_path}")

    server_content = server_env.read_text(encoding="utf-8") if server_env.is_file() else None
    exec_env_value = (
        (_read_env_value(server_content, "ASSISTANT_EXECUTION_HMAC_SECRET") or "")
        if server_content is not None
        else ""
    )
    if exec_env_value and not re.fullmatch(r"[0-9a-f]{64}", exec_env_value):
        raise RuntimeConfigError(
            "ASSISTANT_EXECUTION_HMAC_SECRET deve conter 64 caracteres hexadecimais minusculos"
        )
    if exec_file_value and exec_env_value and exec_file_value != exec_env_value:
        raise RuntimeConfigError(
            "ASSISTANT_EXECUTION_HMAC_SECRET diverge entre servidor/.env e studio/secrets/assistant/EXECUTION_HMAC_SECRET"
        )
    exec_secret = exec_file_value or exec_env_value or secrets.token_hex(32)
    while exec_secret in local_keys.values():
        if exec_file_value or exec_env_value:
            raise RuntimeConfigError(
                "ASSISTANT_EXECUTION_HMAC_SECRET deve ser distinto de MASTER_KEY e GATEWAY_KEY"
            )
        exec_secret = secrets.token_hex(32)
    if server_content is not None:
        other_server_keys = (
            "NGINX_HMAC_SECRET",
            "INTERNAL_HMAC_SECRET",
            "HOST_AGENT_HMAC_SECRET",
            "STUDIO_GATEWAY_HMAC_SECRET",
            "PROJECTS_API_HMAC_SECRET",
            "EDGE_BUNDLER_HMAC_SECRET",
            "ACCESS_RATE_REDIS_PASSWORD",
            "ACCESS_ADMISSION_SECRET",
        )
        for key in other_server_keys:
            other_value = _read_env_value(server_content, key) or ""
            if other_value and exec_secret == other_value:
                raise RuntimeConfigError(
                    f"ASSISTANT_EXECUTION_HMAC_SECRET deve ser distinto de {key}"
                )
    if not exec_path.exists():
        atomic_write(exec_path, exec_secret + "\n", mode=0o600, replace=False)
    else:
        exec_path.chmod(0o600)
    if server_content is not None and exec_env_value != exec_secret:
        server_mode = server_env.stat().st_mode & 0o777
        atomic_write(
            server_env,
            _set_env_value(server_content, "ASSISTANT_EXECUTION_HMAC_SECRET", exec_secret),
            mode=server_mode or 0o600,
            replace=True,
        )

    issue_server_certificate(
        assistant_root / "tls", host="studio-assistant",
        ca_certificate=ssl_root / "ca.pem", ca_key=secrets_root / CA_KEY_NAME, only_host=True,
    )


def configure_runtime(
    *,
    studio_origin: str,
    template: Path = CONFIG_TEMPLATE,
    target: Path = CONFIG_TARGET,
    secrets_root: Path = SECRETS_ROOT,
    ssl_root: Path = SSL_ROOT,
    force: bool = False,
    rotate_secrets: bool = False,
    rotate_ca: bool = False,
    server_env: Path = SERVER_ENV,
    studio_env: Path = STUDIO_ENV,
    server_host: str | None = None,
    server_tls_root: Path = REPO_ROOT / "servidor/traefik/certs/traefik",
    server_dns_host: str | None = None,
) -> None:
    if server_dns_host is not None:
        if server_host is None:
            raise RuntimeConfigError("identidade DNS interna exige --server-host")
        certificate_sans(server_host, server_dns_host)
    origin, host = parse_origin(studio_origin)
    try:
        template_text = template.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise RuntimeConfigError(f"template ausente: {template}") from exc
    rendered = render_configuration(template_text, origin=origin, host=host)

    if target.exists() and not force:
        raise RuntimeConfigError(f"configuracao local ja existe: {target}")
    hmac_configured = ensure_internal_service_hmac_secrets(server_env, studio_env)
    seeded = seed_authelia_runtime_files(target.parent)
    ensure_secret_files(secrets_root, rotate=rotate_secrets)
    rotated_ca = generate_certificate(
        ssl_root,
        host=host,
        replace=force,
        ca_key=secrets_root / CA_KEY_NAME,
        rotate_ca=rotate_ca,
    )
    configure_assistant_runtime(secrets_root, ssl_root, server_env=server_env)
    if server_host is not None:
        _, validated_host = parse_origin(f"https://{server_host}")
        issue_server_certificate(
            server_tls_root,
            host=validated_host,
            ca_certificate=ssl_root / "ca.pem",
            ca_key=secrets_root / CA_KEY_NAME,
            dns_host=server_dns_host,
            cert_filename="tls.crt",
            key_filename="tls.key",
        )
    # This file contains only non-secret Authelia settings. Both the Authelia
    # process and the OpenResty worker need to read it from the shared bind
    # mount; secrets remain in the dedicated mode-0600 files below.
    atomic_write(target, rendered, mode=0o644, replace=force)
    atomic_write(target.parent / ".studio-origin", origin, mode=0o644, replace=True)
    sequence_path = target.parent / ".studio-directory-sequence"
    if not sequence_path.exists():
        atomic_write(sequence_path, "0", mode=0o660, replace=False)
    if server_env.is_file():
        server_content = server_env.read_text(encoding="utf-8")
        atomic_write(server_env, _set_env_value(server_content, "STUDIO_CACHE_INVALIDATION_URL", origin), mode=0o600, replace=True)

    print(f"Authelia renderizado para {host}; valores de segredo omitidos")
    print(f"Configuracao: {target}")
    print(f"Segredos: {secrets_root} (mode 0600)")
    print(f"Prova de instalacao: {secrets_root / 'STUDIO_BOOTSTRAP_TOKEN'} (nao exposta via HTTP)")
    print(f"TLS: {ssl_root} (folha server.pem; ancora ca.pem)")
    print(f"Chave da CA: {secrets_root / CA_KEY_NAME} (fora de /config)")
    if rotated_ca:
        print(
            "ATENCAO: a CA foi (re)criada. Redistribua studio/authelia/ssl/ca.pem "
            "para os servicos que a usam como ancora (setup.sh copia para "
            "servidor/certs/ca.pem)."
        )
    if seeded:
        print(f"Runtime do Authelia criado a partir dos seeds: {', '.join(seeded)}")
    if hmac_configured:
        print("HMAC interno por servico e Studio Analytics configurado")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Gera configuracao, secrets e TLS locais do Studio."
    )
    parser.add_argument("--studio-origin", help="origem HTTPS do Studio (ex.: https://host:9091)")
    parser.add_argument("--server-host", help="emite TLS do Traefik com a mesma CA interna")
    parser.add_argument("--server-dns-host", help="identidade DNS canonica do backend administrativo")
    parser.add_argument(
        "--force",
        action="store_true",
        help="atualiza configuracao e certificado existentes sem rotacionar secrets",
    )
    parser.add_argument(
        "--rotate-secrets",
        action="store_true",
        help="rotaciona explicitamente os secrets do Authelia",
    )
    parser.add_argument(
        "--rotate-ca",
        action="store_true",
        help=(
            "recria a CA interna; exige redistribuir ca.pem para todos os "
            "servicos que a usam como ancora de confianca"
        ),
    )
    parser.add_argument(
        "--renew-if-needed",
        action="store_true",
        help="inspeciona validade da CA/folhas privadas e renova apenas o necessario",
    )
    parser.add_argument(
        "--leaf-renew-days",
        type=int,
        default=30,
        help="renova folhas TLS quando restarem menos de N dias (padrao: 30)",
    )
    parser.add_argument(
        "--ca-renew-days",
        type=int,
        default=180,
        help="renova CA com overlap dual-CA quando restarem menos de N dias (padrao: 180)",
    )
    parser.add_argument("--ssl-root", type=Path, default=SSL_ROOT)
    parser.add_argument("--secrets-root", type=Path, default=SECRETS_ROOT)
    parser.add_argument(
        "--server-tls-root",
        type=Path,
        default=REPO_ROOT / "servidor/traefik/certs/traefik",
    )
    parser.add_argument(
        "--server-ca-target",
        type=Path,
        default=REPO_ROOT / "servidor/certs/ca.pem",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.renew_if_needed:
            result = renew_private_tls_if_needed(
                ssl_root=args.ssl_root,
                secrets_root=args.secrets_root,
                server_tls_root=args.server_tls_root,
                server_ca_target=args.server_ca_target,
                leaf_renew_days=args.leaf_renew_days,
                ca_renew_days=args.ca_renew_days,
            )
            print(json.dumps(result, sort_keys=True))
            return 0
        if not args.studio_origin:
            raise RuntimeConfigError("--studio-origin e obrigatorio sem --renew-if-needed")
        configure_runtime(
            studio_origin=args.studio_origin,
            force=args.force,
            rotate_secrets=args.rotate_secrets,
            rotate_ca=args.rotate_ca,
            server_host=args.server_host,
            server_dns_host=args.server_dns_host,
            ssl_root=args.ssl_root,
            secrets_root=args.secrets_root,
            server_tls_root=args.server_tls_root,
        )
        return 0
    except (RuntimeConfigError, OSError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
