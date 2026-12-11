"""Raw Ed25519 key serialization, signatures and private key files."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

SIG_PREFIX = "ed25519:"


def new_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def private_to_hex(key: Ed25519PrivateKey) -> str:
    return key.private_bytes_raw().hex()


def private_from_hex(value: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(_key_bytes(value))


def public_hex(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    if isinstance(key, Ed25519PrivateKey):
        key = key.public_key()
    return key.public_bytes_raw().hex()


def public_from_hex(value: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(_key_bytes(value))


def _key_bytes(value: str) -> bytes:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError("expected a 32-byte Ed25519 key in hex")
    return bytes.fromhex(value)


def sign_bytes(private: Ed25519PrivateKey, data: bytes) -> str:
    return SIG_PREFIX + private.sign(data).hex()


def verify_bytes(public: Ed25519PublicKey, data: bytes, sig: str) -> bool:
    if not isinstance(sig, str) or not sig.startswith(SIG_PREFIX):
        return False
    hex_sig = sig[len(SIG_PREFIX):]
    if len(hex_sig) != 128:
        return False
    try:
        signature = bytes.fromhex(hex_sig)
        if len(signature) != 64:
            return False
        public.verify(signature, data)
    except (ValueError, InvalidSignature):
        return False
    return True


def write_private_key(
    path: str | Path, key: Ed25519PrivateKey, *, overwrite: bool = False,
) -> None:
    """Publish a complete private key file, exclusively unless overwrite is requested."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="ascii", delete=False) as file:
            tmp = Path(file.name)
            try:
                tmp.chmod(0o600)  # best effort; this does not set Windows ACLs
            except OSError:
                pass
            file.write(private_to_hex(key) + "\n")
        if overwrite:
            tmp.replace(path)
        else:
            try:
                path.hardlink_to(tmp)
            except FileExistsError:
                raise
            except OSError:
                # No hard links here (for example FAT or some network shares):
                # create exclusively instead.
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="ascii") as out:
                    out.write(private_to_hex(key) + "\n")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def read_private_key(path: str | Path) -> Ed25519PrivateKey:
    return private_from_hex(Path(path).read_text(encoding="ascii").strip())
