"""Tests for Arbiter LAN cluster hardware scoring, single-green-light election, and failover."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from arbiter.cluster import (
    elect_primary,
    evaluate_failover,
    load_cluster,
    recommend_primary,
    register_peer,
    scan_local_hardware,
)


def test_scan_local_hardware_returns_real_positive_metrics(tmp_path: Path):
    hw = scan_local_hardware(tmp_path)
    assert hw["cpu_cores"] >= 1
    assert hw["disk_free_gb"] >= 0.0
    assert hw["score"] > 0.0
    assert hw["hostname"]


def test_single_green_light_election_and_automatic_failover(tmp_path: Path):
    t0 = datetime(2026, 12, 16, 20, 0, 0, tzinfo=UTC)
    register_peer(tmp_path, node_id="laptop-a", host="10.0.0.10", cpu_cores=4, ram_gb=8, disk_free_gb=100, now=t0)
    register_peer(tmp_path, node_id="workstation-b", host="10.0.0.11", cpu_cores=16, ram_gb=64, disk_free_gb=500, now=t0)
    register_peer(tmp_path, node_id="spare-c", host="10.0.0.12", cpu_cores=8, ram_gb=16, disk_free_gb=250, now=t0)

    state = load_cluster(tmp_path)
    best = recommend_primary(state["peers"])
    assert best is not None
    assert best["node_id"] == "workstation-b"

    # Elect workstation-b -> only workstation-b gets the Green Light
    elected = elect_primary(tmp_path, "workstation-b")
    greens = [p["node_id"] for p in elected["peers"] if p["green_light"]]
    assert greens == ["workstation-b"]

    # Heartbeat laptop-a and spare-c at t0 + 40s, while workstation-b goes silent
    t1 = t0 + timedelta(seconds=40)
    register_peer(tmp_path, node_id="laptop-a", host="10.0.0.10", cpu_cores=4, ram_gb=8, disk_free_gb=100, now=t1)
    register_peer(tmp_path, node_id="spare-c", host="10.0.0.12", cpu_cores=8, ram_gb=16, disk_free_gb=250, now=t1)

    res = evaluate_failover(tmp_path, timeout_s=30.0, now=t1)
    assert res["failover_triggered"] is True
    assert res["down_primary"] == "workstation-b"
    assert res["promoted_primary"] == "spare-c"  # next strongest machine
    greens_after = [p["node_id"] for p in res["peers"] if p["green_light"]]
    assert greens_after == ["spare-c"]
    assert len(res["recovery_tasks"]) == 1
    assert res["recovery_tasks"][0]["down_node"] == "workstation-b"

    # Cannot elect a downed node
    with pytest.raises(ValueError, match="downed"):
        elect_primary(tmp_path, "workstation-b")
