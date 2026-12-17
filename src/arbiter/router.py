"""Evidence-based AI model capability routing and failure escalation.

Tracks what each AI agent/model is actually good or bad at per task category
(coding, video_edit, cyber_audit, ui_automation, research, writing) using:
1. Declared strengths/weaknesses per agent.
2. Real observed outcomes: success rate, average tokens used, and average duration.

When a task arrives or fails on one model, Arbiter routes it to the highest-scoring
available agent (above the 10% token threshold and under max load) for that category.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from arbiter.handover import LOW_TOKEN_THRESHOLD_PCT, assign_task, load_workforce, save_workforce

VALID_CATEGORIES: frozenset[str] = frozenset({
    "coding",
    "video_edit",
    "cyber_audit",
    "ui_automation",
    "research",
    "writing",
    "general",
})


def _stats_path(data_dir: Path) -> Path:
    return data_dir / "model_stats.json"


def load_model_stats(data_dir: Path) -> dict[str, Any]:
    p = _stats_path(data_dir)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("profiles", {})
                raw.setdefault("outcomes", {})
                return raw
        except (OSError, ValueError):
            pass
    return {"profiles": {}, "outcomes": {}}


def save_model_stats(data_dir: Path, stats: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    _stats_path(data_dir).write_text(json.dumps(stats, indent=2, sort_keys=True), encoding="utf-8")


def set_agent_profile(
    data_dir: Path,
    *,
    agent_id: str,
    strengths: list[str] | None = None,
    weaknesses: list[str] | None = None,
) -> dict[str, Any]:
    """Declare known strengths and weaknesses for an AI agent."""
    stats = load_model_stats(data_dir)
    s_clean = sorted({c.strip().lower() for c in (strengths or []) if c.strip().lower() in VALID_CATEGORIES})
    w_clean = sorted({c.strip().lower() for c in (weaknesses or []) if c.strip().lower() in VALID_CATEGORIES})
    stats["profiles"][agent_id] = {"strengths": s_clean, "weaknesses": w_clean}
    save_model_stats(data_dir, stats)
    return stats["profiles"][agent_id]


def record_outcome(
    data_dir: Path,
    *,
    agent_id: str,
    category: str,
    success: bool,
    tokens_used: int = 0,
    duration_s: float = 0.0,
) -> dict[str, Any]:
    """Record a real task outcome so future routing learns which model is faster/cheaper/better."""
    cat = category.strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "general"
    stats = load_model_stats(data_dir)
    agent_outcomes = stats["outcomes"].setdefault(agent_id, {})
    bucket = agent_outcomes.setdefault(
        cat,
        {"successes": 0, "failures": 0, "total_tokens": 0, "total_duration_s": 0.0},
    )
    if success:
        bucket["successes"] += 1
    else:
        bucket["failures"] += 1
    bucket["total_tokens"] += max(0, int(tokens_used))
    bucket["total_duration_s"] = round(bucket["total_duration_s"] + max(0.0, float(duration_s)), 2)
    save_model_stats(data_dir, stats)
    return bucket


def score_agent_for_category(
    agent: dict[str, Any],
    category: str,
    stats: dict[str, Any],
) -> float:
    """Compute a transparent routing score combining fit, observed success rate, token efficiency, and load."""
    aid = str(agent.get("agent_id") or "")
    cat = category.strip().lower()
    profile = (stats.get("profiles") or {}).get(aid) or {}
    strengths = set(profile.get("strengths") or [])
    weaknesses = set(profile.get("weaknesses") or [])

    score = 50.0
    if cat in strengths:
        score += 25.0
    if cat in weaknesses:
        score -= 30.0

    bucket = ((stats.get("outcomes") or {}).get(aid) or {}).get(cat)
    if bucket:
        s = int(bucket.get("successes", 0))
        f = int(bucket.get("failures", 0))
        total = s + f
        if total > 0:
            success_rate = s / total
            # Strong weight for real observed performance
            score += (success_rate - 0.5) * 60.0
            avg_tokens = int(bucket.get("total_tokens", 0)) / total
            # Reward lower token usage (capped bonus)
            if avg_tokens > 0:
                score += max(0.0, 15.0 - (avg_tokens / 1000.0))

    # Factor in remaining token headroom and available load slots
    remaining = float(agent.get("remaining_pct", 0.0))
    load_ratio = int(agent.get("active_load", 0)) / max(1, int(agent.get("max_load", 1)))
    score += (remaining * 0.15) - (load_ratio * 20.0)
    return round(score, 2)


def pick_best_agent_for_task(
    data_dir: Path,
    *,
    category: str,
    exclude: set[str] | None = None,
    threshold_pct: float = LOW_TOKEN_THRESHOLD_PCT,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Rank all eligible agents for `category` and return (best_agent, full_ranking)."""
    wf = load_workforce(data_dir)
    stats = load_model_stats(data_dir)
    excluded = exclude or set()
    ranked: list[dict[str, Any]] = []

    for aid, agent in (wf.get("agents") or {}).items():
        if aid in excluded:
            continue
        if agent.get("status") == "cooling_down":
            continue
        if float(agent.get("remaining_pct", 0.0)) <= threshold_pct:
            continue
        if int(agent.get("active_load", 0)) >= int(agent.get("max_load", 1)):
            continue
        sc = score_agent_for_category(agent, category, stats)
        ranked.append({"agent_id": aid, "model": agent.get("model"), "score": sc, "agent": agent})

    ranked.sort(key=lambda r: (r["score"], r["agent_id"]), reverse=True)
    best = ranked[0]["agent"] if ranked else None
    return best, [{"agent_id": r["agent_id"], "model": r["model"], "score": r["score"]} for r in ranked]


def route_and_assign_task(
    data_dir: Path,
    *,
    title: str,
    category: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Pick the best AI model for `category` and assign the task via Arbiter's workforce manager."""
    best, ranking = pick_best_agent_for_task(data_dir, category=category)
    preferred = best["agent_id"] if best else None
    task = assign_task(data_dir, title=title, preferred_agent=preferred, now=now)
    return {"task": task, "category": category, "ranking": ranking}


def escalate_failed_task(
    data_dir: Path,
    *,
    task_id: str,
    failed_agent: str,
    category: str,
    tokens_used: int = 0,
    reason: str = "",
) -> dict[str, Any]:
    """Record a failure on `failed_agent` and automatically reroute the task to the next-best model."""
    record_outcome(data_dir, agent_id=failed_agent, category=category, success=False, tokens_used=tokens_used)
    best, ranking = pick_best_agent_for_task(data_dir, category=category, exclude={failed_agent})
    wf = load_workforce(data_dir)
    agents = wf["agents"]
    task = next((t for t in wf["tasks"] if t.get("task_id") == task_id), None)
    if task is None:
        raise ValueError(f"task '{task_id}' not found")
    if failed_agent in agents:
        agents[failed_agent]["active_load"] = max(0, int(agents[failed_agent].get("active_load", 0)) - 1)
    if best is not None:
        new_id = best["agent_id"]
        agents[new_id]["active_load"] = int(agents[new_id].get("active_load", 0)) + 1
        task["assigned_agent"] = new_id
        task["assigned_node"] = agents[new_id]["node_id"]
        task["status"] = "active"
        task["shed_from"] = failed_agent
        wf["handovers"].append({
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "task_id": task_id,
            "from_agent": failed_agent,
            "to_agent": new_id,
            "to_node": agents[new_id]["node_id"],
            "reason": f"{failed_agent} failed '{category}' task ({reason or 'escalation'}); rerouted to {new_id}",
        })
    else:
        task["assigned_agent"] = None
        task["assigned_node"] = None
        task["status"] = "failed_no_fallback"
    save_workforce(data_dir, wf)
    return {"task": task, "rerouted_to": best["agent_id"] if best else None, "ranking": ranking}
