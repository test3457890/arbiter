"""Signed UDP LAN auto-discovery beacon for Arbiter peers on a local switch.

Security properties:
- Every beacon is signed with the node's Ed25519 private key over canonical JSON.
- Receivers verify the signature, timestamp freshness (<= 30s), and payload size (<= 2048 bytes)
  before touching `cluster_peers.json`.
- Unknown peers are tagged `enrolled: false` so they are visible for onboarding but can
  never silently hijack Primary election.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from arbiter.cluster import register_peer, scan_local_hardware
from arbiter.keys import public_from_hex, public_hex, sign_bytes, verify_bytes
from arbiter.protocol import canonical, now_rfc3339, parse_ts

DISCOVERY_PORT = 8766
MAX_BEACON_BYTES = 2048
BEACON_MAX_AGE_S = 30.0


def build_signed_beacon(
    *,
    node_id: str,
    private_key: Ed25519PrivateKey,
    host: str,
    hub_port: int = 8765,
    hardware: dict[str, Any] | None = None,
    ts: str | None = None,
) -> bytes:
    """Create a canonical Ed25519-signed UDP beacon payload."""
    hw = hardware or scan_local_hardware()
    body: dict[str, Any] = {
        "v": 1,
        "type": "arbiter_beacon",
        "node_id": str(node_id).strip(),
        "host": str(host).strip(),
        "hub_port": int(hub_port),
        "pub": public_hex(private_key),
        "cpu_cores": int(hw.get("cpu_cores", 1)),
        "ram_gb": float(hw.get("ram_gb", 0.0)),
        "gpu_vram_gb": float(hw.get("gpu_vram_gb", 0.0)),
        "disk_free_gb": float(hw.get("disk_free_gb", 0.0)),
        "ts": ts or now_rfc3339(),
    }
    sig = sign_bytes(private_key, canonical(body))
    packet = {**body, "sig": sig}
    raw = json.dumps(packet, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_BEACON_BYTES:
        raise ValueError("beacon exceeds MAX_BEACON_BYTES")
    return raw


def verify_beacon(
    raw: bytes,
    *,
    now: datetime | None = None,
    max_age_s: float = BEACON_MAX_AGE_S,
) -> dict[str, Any]:
    """Verify size, JSON structure, freshness, and Ed25519 signature of a UDP beacon."""
    if len(raw) > MAX_BEACON_BYTES:
        raise ValueError("beacon packet too large")
    try:
        packet = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("beacon is not valid UTF-8 JSON") from exc
    if not isinstance(packet, dict) or packet.get("type") != "arbiter_beacon":
        raise ValueError("not an arbiter_beacon packet")
    sig = packet.get("sig")
    pub_hex = packet.get("pub")
    ts_str = packet.get("ts")
    if not isinstance(sig, str) or not isinstance(pub_hex, str) or not isinstance(ts_str, str):
        raise TypeError("beacon missing sig, pub, or ts")

    body = {k: v for k, v in packet.items() if k != "sig"}
    try:
        pub = public_from_hex(pub_hex)
    except ValueError as exc:
        raise ValueError("invalid beacon public key") from exc
    if not verify_bytes(pub, canonical(body), sig):
        raise ValueError("invalid beacon Ed25519 signature")

    current = now or datetime.now(UTC)
    age = abs((current - parse_ts(ts_str)).total_seconds())
    if age > max_age_s:
        raise ValueError("stale or future-dated beacon")
    return body


def process_beacon_packet(
    data_dir: Path,
    raw: bytes,
    *,
    enrolled_pubs: dict[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify a beacon and register the peer in `cluster_peers.json`."""
    body = verify_beacon(raw, now=now)
    node_id = str(body["node_id"])
    peer = register_peer(
        data_dir,
        node_id=node_id,
        host=str(body["host"]),
        cpu_cores=int(body["cpu_cores"]),
        ram_gb=float(body["ram_gb"]),
        disk_free_gb=float(body["disk_free_gb"]),
        now=now,
    )
    is_enrolled = False
    if enrolled_pubs is not None:
        is_enrolled = enrolled_pubs.get(node_id) == body["pub"]
    return {**peer, "enrolled": is_enrolled, "pub": body["pub"]}


class LanBeaconService:
    """Opt-in background UDP broadcaster + listener for a local Ethernet switch."""

    def __init__(
        self,
        data_dir: Path,
        *,
        node_id: str,
        private_key: Ed25519PrivateKey,
        host: str = "127.0.0.1",
        hub_port: int = 8765,
        udp_port: int = DISCOVERY_PORT,
        interval_s: float = 5.0,
        broadcast_addr: str = "255.255.255.255",
    ):
        self.data_dir = data_dir
        self.node_id = node_id
        self.private_key = private_key
        self.host = host
        self.hub_port = hub_port
        self.udp_port = udp_port
        self.interval_s = max(1.0, float(interval_s))
        self.broadcast_addr = broadcast_addr
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def send_once(self) -> bytes:
        payload = build_signed_beacon(
            node_id=self.node_id,
            private_key=self.private_key,
            host=self.host,
            hub_port=self.hub_port,
        )
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(payload, (self.broadcast_addr, self.udp_port))
        return payload

    def start(self) -> None:
        self._stop.clear()
        t_send = threading.Thread(target=self._broadcast_loop, daemon=True, name="arbiter-beacon-tx")
        t_recv = threading.Thread(target=self._listen_loop, daemon=True, name="arbiter-beacon-rx")
        self._threads = [t_send, t_recv]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2.0)

    def _broadcast_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.send_once()
            except OSError:
                pass
            self._stop.wait(self.interval_s)

    def _listen_loop(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.settimeout(0.5)
            try:
                sock.bind(("", self.udp_port))
            except OSError:
                return
            while not self._stop.is_set():
                try:
                    raw, _addr = sock.recvfrom(MAX_BEACON_BYTES + 64)
                except TimeoutError:
                    continue
                except OSError:
                    time.sleep(0.2)
                    continue
                try:
                    process_beacon_packet(self.data_dir, raw)
                except (ValueError, TypeError):
                    continue
