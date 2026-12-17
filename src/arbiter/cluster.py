"""Local LAN peer registry, hardware capability scoring, single-primary election, and failover.

Implements the "one green light" model for multiple Arbiters on a local switch:
- Each node measures real local CPU, RAM, and free disk space to compute a transparent
  capability score and recommends the strongest machine as Primary.
- At most ONE node holds `state == "primary"` (`green_light == True`) at any time.
- If the Primary misses heartbeats beyond `timeout_s`, the highest-scoring healthy
  Standby automatically promotes to Acting Primary and creates a read-only recovery
  diagnostic entry for the downed peer (never executing unapproved remote repairs).
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import socket
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _now_iso(dt: datetime | None = None) -> str:
    return (dt or _now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts).astimezone(UTC)


def _detect_ram_gb() -> float:
    """Detect real physical RAM in GB using OS APIs (Windows ctypes or /proc/meminfo)."""
    if os.name == "nt":
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MemoryStatusEx()
        stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullTotalPhys / (1024**3), 2)
    else:
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024**2), 2)
    return 0.0


def _detect_gpu() -> tuple[str, float]:
    """Detect NVIDIA GPU name and total VRAM in GB via nvidia-smi if available."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return "none", 0.0
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 2:
                return parts[0], round(float(parts[1]) / 1024.0, 2)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "none", 0.0


def scan_local_hardware(path: Path | None = None) -> dict[str, Any]:
    """Scan local machine specs honestly (including GPU VRAM) and compute a capability score."""
    cores = os.cpu_count() or 1
    ram_gb = _detect_ram_gb()
    gpu_name, gpu_vram_gb = _detect_gpu()
    usage = shutil.disk_usage(str((path or Path.cwd()).resolve()))
    disk_free_gb = round(usage.free / (1024**3), 2)
    score = round(
        (cores * 10.0)
        + (ram_gb * 3.0)
        + (gpu_vram_gb * 12.0)
        + min(disk_free_gb, 500.0) * 0.1,
        1,
    )
    return {
        "hostname": socket.gethostname(),
        "os": platform.system(),
        "cpu_cores": cores,
        "ram_gb": ram_gb,
        "gpu_name": gpu_name,
        "gpu_vram_gb": gpu_vram_gb,
        "disk_free_gb": disk_free_gb,
        "score": score,
    }


def _cluster_path(data_dir: Path) -> Path:
    return data_dir / "cluster_peers.json"


def load_cluster(data_dir: Path) -> dict[str, Any]:
    p = _cluster_path(data_dir)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("peers"), list):
                return raw
        except (OSError, ValueError):
            pass
    return {"peers": [], "recovery_tasks": []}


def save_cluster(data_dir: Path, state: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    _cluster_path(data_dir).write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def _enforce_single_green_light(peers: list[dict[str, Any]]) -> None:
    seen_primary = False
    for peer in peers:
        if peer.get("state") == "primary" and not seen_primary:
            peer["green_light"] = True
            seen_primary = True
        else:
            if peer.get("state") == "primary":
                peer["state"] = "standby"
            peer["green_light"] = False


def register_peer(
    data_dir: Path,
    *,
    node_id: str,
    host: str,
    cpu_cores: int,
    ram_gb: float,
    disk_free_gb: float,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register or heartbeat a LAN Arbiter peer with its hardware score."""
    clean_id = str(node_id).strip()
    if not clean_id:
        raise ValueError("node_id is required")
    score = round((max(1, int(cpu_cores)) * 10.0) + (max(0.0, float(ram_gb)) * 3.0) + min(max(0.0, float(disk_free_gb)), 500.0) * 0.1, 1)
    state = load_cluster(data_dir)
    peers: list[dict[str, Any]] = state["peers"]
    existing = next((p for p in peers if p.get("node_id") == clean_id), None)
    ts = _now_iso(now)
    if existing is None:
        existing = {
            "node_id": clean_id,
            "host": str(host).strip(),
            "cpu_cores": int(cpu_cores),
            "ram_gb": round(float(ram_gb), 2),
            "disk_free_gb": round(float(disk_free_gb), 2),
            "score": score,
            "state": "standby",
            "green_light": False,
            "last_seen_ts": ts,
        }
        peers.append(existing)
    else:
        existing.update({
            "host": str(host).strip(),
            "cpu_cores": int(cpu_cores),
            "ram_gb": round(float(ram_gb), 2),
            "disk_free_gb": round(float(disk_free_gb), 2),
            "score": score,
            "last_seen_ts": ts,
        })
        if existing.get("state") == "down":
            existing["state"] = "standby"
    _enforce_single_green_light(peers)
    save_cluster(data_dir, state)
    return existing


def recommend_primary(peers: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the highest-scoring healthy peer."""
    healthy = [p for p in peers if p.get("state") != "down"]
    if not healthy:
        return None
    return max(healthy, key=lambda p: (float(p.get("score") or 0.0), str(p.get("node_id") or "")))


def elect_primary(data_dir: Path, node_id: str) -> dict[str, Any]:
    """Human-approved promotion of one healthy peer to Primary (single Green Light)."""
    state = load_cluster(data_dir)
    peers: list[dict[str, Any]] = state["peers"]
    target = next((p for p in peers if p.get("node_id") == node_id), None)
    if target is None:
        raise ValueError(f"peer '{node_id}' not found")
    if target.get("state") == "down":
        raise ValueError(f"cannot elect downed peer '{node_id}' as primary")
    for p in peers:
        if p["node_id"] == node_id:
            p["state"] = "primary"
            p["green_light"] = True
        else:
            if p.get("state") == "primary":
                p["state"] = "standby"
            p["green_light"] = False
    save_cluster(data_dir, state)
    return state


def evaluate_failover(
    data_dir: Path,
    *,
    timeout_s: float = 30.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check heartbeats; if Primary is timed out, promote the best Standby and queue recovery diagnostics."""
    current = now or _now_utc()
    state = load_cluster(data_dir)
    peers: list[dict[str, Any]] = state["peers"]
    recovery: list[dict[str, Any]] = state.setdefault("recovery_tasks", [])

    primary_down: dict[str, Any] | None = None
    for p in peers:
        ts = p.get("last_seen_ts")
        if not ts:
            continue
        age = (current - _parse_iso(ts)).total_seconds()
        if age > timeout_s and p.get("state") != "down":
            was_primary = p.get("state") == "primary"
            p["state"] = "down"
            p["green_light"] = False
            if was_primary:
                primary_down = p

    promoted: dict[str, Any] | None = None
    if primary_down is not None:
        best = recommend_primary(peers)
        if best is not None:
            best["state"] = "primary"
            best["green_light"] = True
            promoted = best
            recovery.append({
                "ts": _now_iso(current),
                "down_node": primary_down["node_id"],
                "acting_primary": best["node_id"],
                "action": "status_probe",
                "summary": (
                    f"Primary '{primary_down['node_id']}' missed heartbeats; "
                    f"'{best['node_id']}' took Green Light and queued read-only health diagnostics."
                ),
            })

    _enforce_single_green_light(peers)
    save_cluster(data_dir, state)
    return {
        "failover_triggered": primary_down is not None,
        "down_primary": primary_down["node_id"] if primary_down else None,
        "promoted_primary": promoted["node_id"] if promoted else None,
        "peers": peers,
        "recovery_tasks": recovery[-20:],
    }
