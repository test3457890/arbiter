"""Tests for evidence-based AI capability routing and failure escalation."""

from __future__ import annotations

from pathlib import Path

from arbiter.handover import register_agent
from arbiter.router import (
    escalate_failed_task,
    record_outcome,
    route_and_assign_task,
    set_agent_profile,
)


def test_routes_to_strongest_and_most_token_efficient_model(tmp_path: Path):
    register_agent(tmp_path, agent_id="chatgpt-1", node_id="pc-1", model="chatgpt", remaining_pct=90.0, max_load=2)
    register_agent(tmp_path, agent_id="claude-1", node_id="pc-2", model="claude", remaining_pct=85.0, max_load=2)
    register_agent(tmp_path, agent_id="antigravity-1", node_id="pc-3", model="antigravity", remaining_pct=85.0, max_load=2)

    set_agent_profile(tmp_path, agent_id="chatgpt-1", strengths=["research", "writing"], weaknesses=["video_edit"])
    set_agent_profile(tmp_path, agent_id="claude-1", strengths=["coding", "cyber_audit"])
    set_agent_profile(tmp_path, agent_id="antigravity-1", strengths=["coding", "video_edit", "ui_automation"])

    # Observed efficiency: antigravity succeeds on video_edit with low tokens
    record_outcome(tmp_path, agent_id="antigravity-1", category="video_edit", success=True, tokens_used=450, duration_s=3.2)
    record_outcome(tmp_path, agent_id="chatgpt-1", category="video_edit", success=False, tokens_used=9500, duration_s=18.0)

    routed = route_and_assign_task(tmp_path, title="Stage Filmora rough cut", category="video_edit")
    assert routed["task"]["assigned_agent"] == "antigravity-1"
    assert routed["ranking"][0]["agent_id"] == "antigravity-1"


def test_escalate_failed_task_reroutes_away_from_failing_model(tmp_path: Path):
    register_agent(tmp_path, agent_id="chatgpt-1", node_id="pc-1", model="chatgpt", remaining_pct=95.0, max_load=2)
    register_agent(tmp_path, agent_id="claude-1", node_id="pc-2", model="claude", remaining_pct=80.0, max_load=2)

    set_agent_profile(tmp_path, agent_id="chatgpt-1", strengths=["coding"])
    set_agent_profile(tmp_path, agent_id="claude-1", strengths=["coding", "cyber_audit"])

    routed = route_and_assign_task(tmp_path, title="Audit Ed25519 replay window", category="cyber_audit")
    task_id = routed["task"]["task_id"]
    first_agent = routed["task"]["assigned_agent"]
    assert first_agent == "claude-1"

    # Simulate chatgpt-1 trying a coding task, failing, and escalating cleanly to claude-1
    coding_routed = route_and_assign_task(tmp_path, title="Refactor ActionGate", category="coding")
    coding_task_id = coding_routed["task"]["task_id"]
    assigned = coding_routed["task"]["assigned_agent"]
    other = "claude-1" if assigned == "chatgpt-1" else "chatgpt-1"

    esc = escalate_failed_task(
        tmp_path,
        task_id=coding_task_id,
        failed_agent=assigned,
        category="coding",
        tokens_used=4200,
        reason="hit circular import",
    )
    assert esc["rerouted_to"] == other
    assert esc["task"]["assigned_agent"] == other
    assert esc["task"]["shed_from"] == assigned
