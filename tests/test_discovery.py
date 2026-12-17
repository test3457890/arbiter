"""Tests for the Ed25519-signed UDP LAN auto-discovery beacon."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from arbiter.cluster import load_cluster
from arbiter.discovery import build_signed_beacon, process_beacon_packet, verify_beacon
from arbiter.keys import new_private_key, public_hex


def test_signed_beacon_verify_and_register_peer(tmp_path: Path):
    key = new_private_key()
    now = datetime(2026, 12, 16, 20, 0, 0, tzinfo=UTC)
    raw = build_signed_beacon(
        node_id="workstation-1",
        private_key=key,
        host="10.10.0.5",
        hardware={"cpu_cores": 12, "ram_gb": 32.0, "gpu_vram_gb": 16.0, "disk_free_gb": 400.0},
        ts=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    body = verify_beacon(raw, now=now)
    assert body["node_id"] == "workstation-1"
    assert body["host"] == "10.10.0.5"

    # Enrolls peer into cluster_peers.json and checks trusted enrollment list
    res = process_beacon_packet(
        tmp_path,
        raw,
        enrolled_pubs={"workstation-1": public_hex(key)},
        now=now,
    )
    assert res["enrolled"] is True
    peers = load_cluster(tmp_path)["peers"]
    assert len(peers) == 1
    assert peers[0]["node_id"] == "workstation-1"

    # Unknown peer is flagged enrolled=False
    res_unknown = process_beacon_packet(tmp_path, raw, enrolled_pubs={}, now=now)
    assert res_unknown["enrolled"] is False


def test_tampered_and_stale_beacons_are_rejected():
    key = new_private_key()
    now = datetime(2026, 12, 16, 20, 0, 0, tzinfo=UTC)
    raw = build_signed_beacon(
        node_id="spoof-check",
        private_key=key,
        host="10.10.0.9",
        ts=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    # Tamper payload after signing
    tampered = json.loads(raw.decode("utf-8"))
    tampered["cpu_cores"] = 128
    with pytest.raises(ValueError, match="signature"):
        verify_beacon(json.dumps(tampered).encode("utf-8"), now=now)

    # Stale replay (60s old > 30s limit)
    with pytest.raises(ValueError, match="stale"):
        verify_beacon(raw, now=now + timedelta(seconds=60))
