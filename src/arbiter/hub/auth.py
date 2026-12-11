"""Node keys and roles, stored in data/keys.json (git-ignored).

Phase 1 uses shared HMAC secrets: the hub knows every key. Before real hardware,
switch to Ed25519 so the hub only holds public keys (TASKS.md D02).
"""

from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

NODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
ROLE_RE = re.compile(r"^[a-z0-9-]{1,32}$")
RESERVED = {"hub", "broadcast"}


class KeyStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.nodes: dict[str, dict[str, str]] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.nodes = dict(data.get("nodes", {}))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"nodes": self.nodes}, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)  # no effect on Windows ACLs; best effort on Linux
        except OSError:
            pass

    def generate(self, node: str, role: str) -> bytes:
        if not NODE_RE.match(node) or node in RESERVED:
            raise ValueError(f"bad node id '{node}' (lowercase letters, digits, dashes)")
        if not ROLE_RE.match(role):
            raise ValueError(f"bad role '{role}'")
        key = secrets.token_bytes(32)
        self.nodes[node] = {"key": key.hex(), "role": role}
        self.save()
        return key

    def key(self, node: str) -> bytes | None:
        entry = self.nodes.get(node)
        return bytes.fromhex(entry["key"]) if entry else None

    def role(self, node: str) -> str | None:
        entry = self.nodes.get(node)
        return entry["role"] if entry else None

    def all_nodes(self) -> list[str]:
        return sorted(self.nodes)


def load_node_key(node: str, keys_path: str | Path) -> bytes:
    """Client side: env var ARBITER_KEY (hex) wins, else the keys file."""
    env = os.environ.get("ARBITER_KEY")
    if env:
        return bytes.fromhex(env.strip())
    key = KeyStore(keys_path).key(node)
    if key is None:
        raise SystemExit(f"No key for '{node}'. Run: arbiter keygen {node} --role ROLE")
    return key
