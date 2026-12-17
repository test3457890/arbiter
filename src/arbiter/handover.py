"""Real-time AI token-budget tracking, load shedding, and automated checkpoint handover.

When an AI agent reaches the low-token threshold (default: 10% remaining):
1. It checkpoints its current progress (summary, touched files, next step) into Arbiter.
2. Arbiter marks that agent `cooling_down` until its quota `reset_at` time.
3. Arbiter automatically finds the healthiest available replacement AI agent
   (above threshold and under max load) and hands over the task + checkpoint.
4. If no replacement is available, the task is safely paused (`checkpointed`) so
   no work is lost while waiting for quota reset.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOW_TOKEN_THRESHOLD_PCT = 10.0


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _now_iso(dt: datetime | None = None) -> str:
    return (dt or _now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)


def _state_path(data_dir: Path) -> Path:
    return data_dir / "workforce_state.json"


def load_workforce(data_dir: Path) -> dict[str, Any]:
    p = _state_path(data_dir)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("agents", {})
                raw.setdefault("tasks", [])
                raw.setdefault("handovers", [])
                return raw
        except (OSError, ValueError):
            pass
    return {"agents": {}, "tasks": [], "handovers": []}


def save_workforce(data_dir: Path, state: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    _state_path(data_dir).write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def _refresh_cooldowns(agents: dict[str, dict[str, Any]], now: datetime) -> None:
    for agent in agents.values():
        if agent.get("status") == "cooling_down" and agent.get("reset_at"):
            try:
                if now >= _parse_iso(str(agent["reset_at"])):
                    agent["status"] = "available"
                    agent["remaining_pct"] = 100.0
                    agent["reset_at"] = None
            except ValueError:
                pass


def select_best_agent(
    agents: dict[str, dict[str, Any]],
    *,
    exclude: set[str] | None = None,
    threshold_pct: float = LOW_TOKEN_THRESHOLD_PCT,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Pick the best available agent (above token threshold and under max concurrent load)."""
    current = now or _now_utc()
    _refresh_cooldowns(agents, current)
    excluded = exclude or set()
    candidates = [
        a
        for aid, a in agents.items()
        if aid not in excluded
        and a.get("status") != "cooling_down"
        and float(a.get("remaining_pct", 0.0)) > threshold_pct
        and int(a.get("active_load", 0)) < int(a.get("max_load", 1))
    ]
    if not candidates:
        return None
    # Prefer lowest current load ratio, then highest remaining token budget
    return max(
        candidates,
        key=lambda a: (
            -(int(a.get("active_load", 0)) / max(1, int(a.get("max_load", 1)))),
            float(a.get("remaining_pct", 0.0)),
            str(a.get("agent_id", "")),
        ),
    )


def register_agent(
    data_dir: Path,
    *,
    agent_id: str,
    node_id: str,
    model: str,
    remaining_pct: float = 100.0,
    max_load: int = 2,
    reset_at: str | None = None,
) -> dict[str, Any]:
    clean_id = str(agent_id).strip()
    if not clean_id:
        raise ValueError("agent_id is required")
    state = load_workforce(data_dir)
    existing = state["agents"].get(clean_id) or {}
    pct = max(0.0, min(100.0, float(remaining_pct)))
    entry = {
        "agent_id": clean_id,
        "node_id": str(node_id).strip(),
        "model": str(model).strip(),
        "remaining_pct": round(pct, 1),
        "active_load": int(existing.get("active_load", 0)),
        "max_load": max(1, int(max_load)),
        "status": "cooling_down" if pct <= LOW_TOKEN_THRESHOLD_PCT else "available",
        "reset_at": reset_at,
        "updated_at": _now_iso(),
    }
    state["agents"][clean_id] = entry
    save_workforce(data_dir, state)
    return entry


def assign_task(
    data_dir: Path,
    *,
    title: str,
    preferred_agent: str | None = None,
    threshold_pct: float = LOW_TOKEN_THRESHOLD_PCT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Assign a task, automatically shedding load if the preferred agent is busy or low on tokens."""
    current = now or _now_utc()
    state = load_workforce(data_dir)
    agents = state["agents"]
    _refresh_cooldowns(agents, current)

    chosen = None
    shed_from = None
    if preferred_agent and preferred_agent in agents:
        cand = agents[preferred_agent]
        if (
            cand.get("status") != "cooling_down"
            and float(cand.get("remaining_pct", 0.0)) > threshold_pct
            and int(cand.get("active_load", 0)) < int(cand.get("max_load", 1))
        ):
            chosen = cand
        else:
            shed_from = preferred_agent

    if chosen is None:
        chosen = select_best_agent(agents, threshold_pct=threshold_pct, now=current)

    task_id = f"task-{uuid.uuid4().hex[:8]}"
    if chosen is None:
        task = {
            "task_id": task_id,
            "title": str(title).strip()[:160],
            "assigned_agent": None,
            "assigned_node": None,
            "status": "queued_no_capacity",
            "shed_from": shed_from,
            "checkpoint": None,
            "updated_at": _now_iso(current),
        }
    else:
        chosen["active_load"] = int(chosen.get("active_load", 0)) + 1
        task = {
            "task_id": task_id,
            "title": str(title).strip()[:160],
            "assigned_agent": chosen["agent_id"],
            "assigned_node": chosen["node_id"],
            "status": "active",
            "shed_from": shed_from,
            "checkpoint": None,
            "updated_at": _now_iso(current),
        }
    state["tasks"].append(task)
    save_workforce(data_dir, state)
    return task


def report_agent_budget(
    data_dir: Path,
    *,
    agent_id: str,
    remaining_pct: float,
    reset_at: str | None = None,
    checkpoint_summary: str = "",
    touched_files: list[str] | None = None,
    next_step: str = "",
    threshold_pct: float = LOW_TOKEN_THRESHOLD_PCT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Update an agent's token budget; if <= threshold_pct, checkpoint and hand off its active tasks."""
    current = now or _now_utc()
    state = load_workforce(data_dir)
    agents = state["agents"]
    if agent_id not in agents:
        raise ValueError(f"agent '{agent_id}' is not registered")

    agent = agents[agent_id]
    pct = max(0.0, min(100.0, float(remaining_pct)))
    agent["remaining_pct"] = round(pct, 1)
    agent["updated_at"] = _now_iso(current)
    if reset_at:
        agent["reset_at"] = reset_at

    handovers_created: list[dict[str, Any]] = []
    if pct <= threshold_pct:
        agent["status"] = "cooling_down"
        checkpoint = {
            "saved_at": _now_iso(current),
            "from_agent": agent_id,
            "remaining_pct": round(pct, 1),
            "reset_at": agent.get("reset_at"),
            "summary": str(checkpoint_summary or "Stopped at low-token threshold to preserve progress.").strip()[:400],
            "touched_files": list(touched_files or [])[:20],
            "next_step": str(next_step or "").strip()[:240],
        }
        for task in state["tasks"]:
            if task.get("assigned_agent") == agent_id and task.get("status") == "active":
                agent["active_load"] = max(0, int(agent.get("active_load", 0)) - 1)
                task["checkpoint"] = checkpoint
                replacement = select_best_agent(
                    agents, exclude={agent_id}, threshold_pct=threshold_pct, now=current
                )
                if replacement is not None:
                    replacement["active_load"] = int(replacement.get("active_load", 0)) + 1
                    task["assigned_agent"] = replacement["agent_id"]
                    task["assigned_node"] = replacement["node_id"]
                    task["status"] = "active"
                    task["updated_at"] = _now_iso(current)
                    rec = {
                        "ts": _now_iso(current),
                        "task_id": task["task_id"],
                        "from_agent": agent_id,
                        "to_agent": replacement["agent_id"],
                        "to_node": replacement["node_id"],
                        "reason": f"{agent_id} reached {round(pct, 1)}% tokens; handed off with checkpoint",
                        "checkpoint": checkpoint,
                    }
                else:
                    task["assigned_agent"] = None
                    task["assigned_node"] = None
                    task["status"] = "checkpointed_waiting"
                    task["updated_at"] = _now_iso(current)
                    rec = {
                        "ts": _now_iso(current),
                        "task_id": task["task_id"],
                        "from_agent": agent_id,
                        "to_agent": None,
                        "to_node": None,
                        "reason": f"{agent_id} reached {round(pct, 1)}% tokens; checkpoint saved (no replacement available)",
                        "checkpoint": checkpoint,
                    }
                state["handovers"].append(rec)
                handovers_created.append(rec)

    save_workforce(data_dir, state)
    return {
        "agent": agent,
        "handover_triggered": pct <= threshold_pct,
        "handovers": handovers_created,
    }
