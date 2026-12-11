"""Hub enrollment and local Ed25519 identity files under the data folder."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from arbiter.keys import (
    new_private_key,
    private_from_hex,
    public_from_hex,
    public_hex,
    read_private_key,
    write_private_key,
)

NODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
ROLE_RE = re.compile(r"^[a-z0-9-]{1,32}$")
RESERVED = {"hub", "broadcast"}
HUB_IDENTITY_FILE = "hub-identity.key"
HUB_PUBLIC_FILE = "hub.pub"


def validate_node_id(node: str) -> None:
    if not NODE_RE.fullmatch(node) or node in RESERVED:
        raise ValueError(f"bad node id {node!r} (lowercase letters, digits, dashes)")


def validate_role(role: str) -> None:
    if not ROLE_RE.fullmatch(role):
        raise ValueError(f"bad role {role!r}")


class KeyStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.nodes: dict[str, dict[str, str]] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            nodes = data.get("nodes", {}) if isinstance(data, dict) else None
            if not isinstance(nodes, dict) or not all(isinstance(e, dict) for e in nodes.values()):
                raise ValueError(f"{self.path} is not a valid enrollment file")
            if any("key" in entry for entry in nodes.values()):
                raise ValueError(
                    f"{self.path} holds old shared secrets. Move it aside and re-enroll the nodes."
                )
            for node, entry in nodes.items():
                if set(entry) != {"public", "role"}:
                    raise ValueError(f"invalid public key enrollment for '{node}' in {self.path}")
                validate_node_id(node)
                validate_role(entry["role"])
                public_from_hex(entry["public"])
            self.nodes = nodes

    @contextmanager
    def _edit(self) -> Iterator[dict[str, dict[str, str]]]:
        """Serialize local edits and reload after taking the lock."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.with_suffix(".lock")
        try:
            lock.mkdir()
        except FileExistsError:
            raise ValueError(f"enrollment edit is active or was interrupted at {lock}") from None
        try:
            nodes = KeyStore(self.path).nodes
            yield nodes
            self._save(nodes)
        finally:
            lock.rmdir()

    def _save(self, nodes: dict[str, dict[str, str]]) -> None:
        tmp = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, mode="w", encoding="utf-8", delete=False,
            ) as file:
                tmp = Path(file.name)
                json.dump({"nodes": nodes}, file, indent=2)
            tmp.replace(self.path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        self.nodes = nodes
        try:
            os.chmod(self.path, 0o600)  # no effect on Windows ACLs; best effort on Linux
        except OSError:
            pass

    def add(self, node: str, role: str, public_hex: str, *, replace: bool = False) -> None:
        validate_node_id(node)
        validate_role(role)
        public_from_hex(public_hex)
        public_hex = public_hex.lower()
        with self._edit() as nodes:
            entry = nodes.get(node)
            if entry is not None and not replace:
                if entry["public"].lower() != public_hex:
                    raise ValueError("node already enrolled with a different key")
                raise ValueError("node already enrolled")
            nodes[node] = {"public": public_hex, "role": role}

    def public(self, node: str) -> Ed25519PublicKey | None:
        entry = self.nodes.get(node)
        return public_from_hex(entry["public"]) if entry else None

    def role(self, node: str) -> str | None:
        entry = self.nodes.get(node)
        return entry["role"] if entry else None

    def all_nodes(self) -> list[str]:
        return sorted(self.nodes)

    def remove(self, node: str) -> None:
        with self._edit() as nodes:
            if node not in nodes:
                raise ValueError(f"no enrollment for '{node}'")
            del nodes[node]


def load_or_create_hub_key(data_dir: str | Path) -> Ed25519PrivateKey:
    """Keep the hub identity across restarts and publish its public key for copying."""
    data = Path(data_dir)
    path = data / HUB_IDENTITY_FILE
    try:
        key = read_private_key(path)
    except FileNotFoundError:
        key = new_private_key()
        try:
            write_private_key(path, key)
        except FileExistsError:
            key = read_private_key(path)
    published = data / HUB_PUBLIC_FILE
    value = public_hex(key) + "\n"
    if not published.exists() or published.read_text(encoding="ascii") != value:
        published.write_text(value, encoding="ascii")
    return key


def node_key_path(data_dir: str | Path, node: str) -> Path:
    validate_node_id(node)
    return Path(data_dir) / "node-keys" / f"{node}.key"


def load_node_key(node: str, data_dir: str | Path) -> Ed25519PrivateKey:
    """Load the node private key, preferring the ARBITER_KEY override."""
    path = node_key_path(data_dir, node)
    env = os.environ.get("ARBITER_KEY")
    if env is not None:
        try:
            return private_from_hex(env.strip())
        except ValueError:
            raise SystemExit("ARBITER_KEY is not a valid Ed25519 private key in hex") from None
    try:
        return read_private_key(path)
    except FileNotFoundError:
        raise SystemExit(f"No private key at {path}. Run: arbiter keygen {node}") from None


def load_hub_public(data_dir: str | Path) -> Ed25519PublicKey:
    """Load the pinned hub public key, preferring the ARBITER_HUB_KEY override."""
    env = os.environ.get("ARBITER_HUB_KEY")
    if env is not None:
        return public_from_hex(env.strip())
    path = Path(data_dir) / HUB_PUBLIC_FILE
    try:
        return public_from_hex(path.read_text(encoding="ascii").strip())
    except FileNotFoundError:
        raise SystemExit(f"No pinned hub public key. Copy hub.pub from the hub to {path}.") from None


def enroll_local(data_dir: str | Path, node: str, role: str) -> Ed25519PrivateKey:
    """For one-machine labs and tests only, since one folder holds both sides' keys."""
    path = node_key_path(data_dir, node)
    validate_role(role)
    store = KeyStore(Path(data_dir) / "keys.json")
    if node in store.nodes:
        raise ValueError("node already enrolled")
    key = new_private_key()
    write_private_key(path, key)
    try:
        store.add(node, role, public_hex(key))
    except (OSError, ValueError):
        path.unlink()
        raise
    return key
