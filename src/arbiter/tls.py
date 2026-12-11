"""A self-signed TLS certificate for the hub and the node's pinned trust store."""

from __future__ import annotations

import ipaddress
import shutil
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

TLS_KEY_FILE = "hub-tls.key"
TLS_CERT_FILE = "hub-tls.crt"


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def _san(name: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        return x509.DNSName(name.encode("idna").decode("ascii"))


def create_hub_cert(
    data_dir: str | Path, names: list[str], days: int = 365, *, overwrite: bool = False,
) -> Path:
    if not names or any(not name.strip() for name in names):
        raise ValueError("provide at least one DNS name or IP address")
    if days <= 0:
        raise ValueError("certificate lifetime must be positive")
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "arbiter-hub")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(public)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName([_san(name) for name in names]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=False,
            encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(public), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    data = Path(data_dir)
    _write_pair(data, key_pem, cert.public_bytes(serialization.Encoding.PEM), overwrite=overwrite)
    return data / TLS_CERT_FILE


def _write_pair(data: Path, key_pem: bytes, cert_pem: bytes, *, overwrite: bool) -> None:
    data.mkdir(parents=True, exist_ok=True)
    key, cert = data / TLS_KEY_FILE, data / TLS_CERT_FILE
    # An exclusive staging directory prevents concurrent Arbiter setup commands from mixing pairs.
    staging = data / ".hub-tls-setup"
    try:
        staging.mkdir(mode=0o700)
    except FileExistsError:
        raise OSError(f"TLS setup is already active or was interrupted at {staging}") from None
    new_key, new_cert, old_cert = staging / key.name, staging / cert.name, staging / "previous.crt"
    try:
        for path in (key, cert):
            if not overwrite and (path.exists() or path.is_symlink()):
                raise FileExistsError(path)
        new_key.touch(mode=0o600, exist_ok=False)
        new_key.write_bytes(key_pem)
        new_cert.write_bytes(cert_pem)
        if cert.exists() or cert.is_symlink():
            shutil.copy2(cert, old_cert, follow_symlinks=False)
        new_cert.replace(cert)
        try:
            new_key.replace(key)
        except OSError:
            if old_cert.exists() or old_cert.is_symlink():
                old_cert.replace(cert)
            else:
                cert.unlink()
            raise
    finally:
        for path in (new_key, new_cert, old_cert):
            path.unlink(missing_ok=True)
        staging.rmdir()


def hub_ssl_context(data_dir: str | Path) -> ssl.SSLContext:
    data = Path(data_dir)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    try:
        context.load_cert_chain(data / TLS_CERT_FILE, data / TLS_KEY_FILE)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"Missing TLS certificate or key in {data}; run arbiter hub-tls --name NAME."
        ) from None
    return context


def client_ssl_context(cert_path: str | Path) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=str(cert_path))
    if context.cert_store_stats()["x509"] != 1 or len(context.get_ca_certs()) != 1:
        raise ValueError("expected exactly one pinned hub certificate as the trust anchor")
    context.check_hostname = True
    context.hostname_checks_common_name = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    return context


def check_pinned_client_context(context: ssl.SSLContext) -> None:
    """Refuse a client context that does not pin exactly one hub cert with full checks."""
    if (
        context.verify_mode != ssl.CERT_REQUIRED
        or not context.check_hostname
        or context.minimum_version < ssl.TLSVersion.TLSv1_3
        or len(context.get_ca_certs()) != 1
    ):
        raise ValueError(
            "SSL context must pin exactly one hub certificate, require it, check the "
            "hostname and use TLS 1.3 (use arbiter.tls.client_ssl_context)"
        )


def cert_fingerprint(cert_path: str | Path) -> str:
    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    return cert.fingerprint(hashes.SHA256()).hex(":")
