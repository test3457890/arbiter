"""Public enrollment files carried between the hub and a node."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri

from arbiter.hub.auth import HUB_IDENTITY_FILE, HUB_PUBLIC_FILE, node_key_path, validate_node_id
from arbiter.keys import (
    new_private_key,
    public_from_hex,
    public_hex,
    read_private_key,
    sign_bytes,
    verify_bytes,
    write_private_key,
)
from arbiter.protocol import canonical, now_rfc3339, parse_ts
from arbiter.tls import TLS_CERT_FILE, TLS_KEY_FILE

_INVITE_FIELDS = {"hub_url", "hub_public", "tls_cert", "tls_fingerprint"}
_JOIN_FIELDS = {"node", "node_public", "key_fingerprint"}
_INVITE_CONTEXT = b"Arbiter hub invite v1\0"
_JOIN_CONTEXT = b"Arbiter node join request v1\0"
_MAX_FILE_BYTES = 64 * 1024


def secure_websocket_host(url: str) -> str:
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        raise ValueError("hub URL contains whitespace or control characters")
    try:
        parts = urlsplit(url)
        if parts.scheme != "wss":
            raise ValueError("hub URL must use wss://")
        if "@" in parts.netloc or "#" in url or parts.port == 0:
            raise ValueError("hub URL must have a valid port and no credentials or fragment")
        return parse_uri(url).host
    except InvalidURI:
        raise ValueError("expected a valid wss:// hub URL with a host") from None


SAFETY_CODE_BYTES = 10  # 80 bits, too many to grind a matching cert or key offline


def safety_code(fingerprint: str) -> str:
    return ":".join(fingerprint.split(":")[:SAFETY_CODE_BYTES])


def _cert_for_host(pem: str, host: str) -> x509.Certificate:
    try:
        cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
        if cert.public_bytes(serialization.Encoding.PEM).decode().strip() != pem.strip():
            raise ValueError("expected exactly one PEM certificate")
    except ValueError:
        raise ValueError("expected exactly one PEM hub TLS certificate") from None
    try:
        cert.verify_directly_issued_by(cert)
    except (ValueError, TypeError, InvalidSignature):
        raise ValueError("hub TLS certificate must be self-signed") from None

    try:
        address = ipaddress.ip_address(host)
        name = x509.IPAddress(address)
    except ValueError:
        name = x509.DNSName(host.lower())
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        raise ValueError("hub TLS certificate has no subject alternative names") from None
    names = [
        x509.DNSName(entry.value.lower()) if isinstance(entry, x509.DNSName) else entry
        for entry in san
    ]
    if name not in names:
        raise ValueError("hub TLS certificate has no SAN for the hub URL host")
    return cert


def _load_file(path: Path, fields: set[str]) -> dict:
    def unique_object(pairs: list[tuple]) -> dict:
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("duplicate JSON field")
            result[name] = value
        return result

    try:
        with path.open("rb") as file:
            raw = file.read(_MAX_FILE_BYTES + 1)
        if len(raw) > _MAX_FILE_BYTES:
            raise ValueError("file is too large")
        payload = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ValueError("expected a valid enrollment JSON file under 64 KiB") from None
    strings = fields | {"created_at", "signature"}
    if not isinstance(payload, dict) or payload.keys() != strings | {"version"}:
        raise ValueError("unexpected enrollment file fields")
    if type(payload["version"]) is not int or payload["version"] != 1:
        raise ValueError("unsupported enrollment file version")
    if any(not isinstance(payload[field], str) for field in strings):
        raise ValueError("expected string fields in enrollment file")
    try:
        parse_ts(payload["created_at"])
    except ValueError:
        raise ValueError("invalid enrollment creation time") from None
    return payload


def _public_key(value: str, owner: str) -> Ed25519PublicKey:
    try:
        return public_from_hex(value)
    except ValueError:
        raise ValueError(f"invalid {owner} Ed25519 public key") from None


def _json_text(payload: dict) -> str:
    return json.dumps(payload, indent=2) + "\n"


def write_invite(data: Path, url: str, out: Path) -> str:
    host = secure_websocket_host(url)
    try:
        pem = (data / TLS_CERT_FILE).read_text(encoding="ascii")
        tls_pem = (data / TLS_KEY_FILE).read_bytes()
    except FileNotFoundError:
        raise ValueError("missing hub TLS files. Run arbiter hub-tls --name NAME first") from None
    try:
        hub_key = read_private_key(data / HUB_IDENTITY_FILE)
    except FileNotFoundError:
        raise ValueError("missing hub signing identity. Run arbiter hub-key first") from None
    cert = _cert_for_host(pem, host)
    tls_key = serialization.load_pem_private_key(tls_pem, password=None)
    tls_public = cert.public_key()
    if (
        not isinstance(tls_key, ec.EllipticCurvePrivateKey)
        or not isinstance(tls_public, ec.EllipticCurvePublicKey)
        or tls_key.public_key().public_numbers() != tls_public.public_numbers()
    ):
        raise ValueError("hub TLS key does not match the certificate")
    fingerprint = cert.fingerprint(hashes.SHA256()).hex(":")
    payload = {
        "version": 1,
        "created_at": now_rfc3339(),
        "hub_url": url,
        "hub_public": public_hex(hub_key),
        "tls_cert": pem,
        "tls_fingerprint": fingerprint,
    }
    payload["signature"] = tls_key.sign(
        _INVITE_CONTEXT + canonical(payload), ec.ECDSA(hashes.SHA256()),
    ).hex()
    try:
        file = out.open("x", encoding="utf-8")
    except FileExistsError:
        raise ValueError(f"output already exists at {out}. Choose a new --out FILE") from None
    try:
        with file:
            file.write(_json_text(payload))
    except OSError:
        out.unlink(missing_ok=True)
        raise
    return fingerprint


def load_invite(path: Path) -> dict:
    payload = _load_file(path, _INVITE_FIELDS)
    sig = payload.pop("signature")
    host = secure_websocket_host(payload["hub_url"])
    _public_key(payload["hub_public"], "hub")
    cert = _cert_for_host(payload["tls_cert"], host)
    if payload["tls_fingerprint"] != cert.fingerprint(hashes.SHA256()).hex(":"):
        raise ValueError("hub TLS certificate fingerprint does not match the invite")
    public = cert.public_key()
    if not isinstance(public, ec.EllipticCurvePublicKey):
        raise TypeError("expected an EC hub TLS certificate")
    try:
        public.verify(bytes.fromhex(sig), _INVITE_CONTEXT + canonical(payload),
                      ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        raise ValueError("hub invite signature is invalid") from None
    return payload


def _key_fingerprint(public: str) -> str:
    return hashlib.sha256(bytes.fromhex(public)).digest().hex(":")


def load_join_request(path: Path) -> dict:
    payload = _load_file(path, _JOIN_FIELDS)
    sig = payload.pop("signature")
    public = _public_key(payload["node_public"], "node")
    validate_node_id(payload["node"])
    if payload["key_fingerprint"] != _key_fingerprint(payload["node_public"]):
        raise ValueError("node public key fingerprint does not match the join request")
    if not verify_bytes(public, _JOIN_CONTEXT + canonical(payload), sig):
        raise ValueError("join request signature is invalid")
    return payload


def check_join_paths(
    data: Path, node: str, invite: dict, *, replace_hub: bool, force: bool,
) -> None:
    if any(path.exists() or path.is_symlink() for path in (
        data / HUB_IDENTITY_FILE, data / TLS_KEY_FILE,
    )):
        raise ValueError("this data folder belongs to a hub. Run join in the node's data folder")
    key = node_key_path(data, node)
    pins = (data / HUB_PUBLIC_FILE, data / TLS_CERT_FILE)
    request = data / f"join-{node}.json"
    if key.parent.resolve().parent != data.resolve() or any(
        path.is_symlink() for path in (key, request, *pins)
    ):
        raise ValueError("join files must be regular files under the node data folder")
    if key.exists() and not force:
        raise ValueError(f"private key already exists at {key}. Use --force to replace it")
    if replace_hub:
        return
    try:
        if pins[0].exists():
            pinned = public_from_hex(pins[0].read_text(encoding="ascii").strip())
            if public_hex(pinned) != invite["hub_public"].lower():
                raise ValueError
        if pins[1].exists():
            cert = x509.load_pem_x509_certificates(pins[1].read_bytes())
            if len(cert) != 1 or cert[0].fingerprint(hashes.SHA256()).hex(":") != (
                invite["tls_fingerprint"]
            ):
                raise ValueError
    except ValueError:
        raise ValueError("a different or invalid hub pin already exists. Use --replace-hub") from None


def write_join_request(
    data: Path, node: str, invite: dict, *, replace_hub: bool, force: bool,
) -> tuple[Path, str]:
    data.mkdir(parents=True, exist_ok=True)
    staging = data / ".join-setup"
    try:
        staging.mkdir(mode=0o700)
    except FileExistsError:
        raise ValueError(f"join is already active or was interrupted at {staging}") from None

    try:
        check_join_paths(data, node, invite, replace_hub=replace_hub, force=force)
        key = new_private_key()
        public = public_hex(key)
        fingerprint = _key_fingerprint(public)
        payload = {
            "version": 1, "created_at": now_rfc3339(), "node": node,
            "node_public": public, "key_fingerprint": fingerprint,
        }
        payload["signature"] = sign_bytes(key, _JOIN_CONTEXT + canonical(payload))
        request = data / f"join-{node}.json"
        files = {
            data / HUB_PUBLIC_FILE: invite["hub_public"].lower() + "\n",
            data / TLS_CERT_FILE: invite["tls_cert"],
            request: _json_text(payload),
        }
        backups = {}
        for path, content in files.items():
            (staging / path.name).write_text(content, encoding="ascii", newline="\n")
            if path.exists():
                backups[path] = shutil.copy2(path, staging / f"{path.name}.previous")
        published = []
        try:
            for path in files:
                (staging / path.name).replace(path)
                published.append(path)
            write_private_key(node_key_path(data, node), key, overwrite=force)
        except OSError:
            for path in reversed(published):
                if path in backups:
                    Path(backups[path]).replace(path)
                else:
                    path.unlink()
            raise
        return request, fingerprint
    finally:
        shutil.rmtree(staging)
