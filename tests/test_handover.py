"""Tests for AI token-budget tracking, load shedding, and automatic 10% checkpoint handover."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from arbiter.handover import (
    assign_task,
    load_workforce,
    register_agent,
    report_agent_budget,
)


def test_load_shedding_routes_around_overloaded_agent(tmp_path: Path):
    register_agent(tmp_path, agent_id="claude-pc1", node_id="pc-1", model="claude", remaining_pct=80.0, max_load=1)
    register_agent(tmp_path, agent_id="gemini-pc2", node_id="pc-2", model="gemini", remaining_pct=90.0, max_load=2)

    t1 = assign_task(tmp_path, title="Build Filmora staging", preferred_agent="claude-pc1")
    assert t1["assigned_agent"] == "claude-pc1"
    assert t1["shed_from"] is None

    # claude-pc1 is now at 1/1 max load -> next task aimed at it is shed to gemini-pc2
    t2 = assign_task(tmp_path, title="Scan GNS3 topology", preferred_agent="claude-pc1")
    assert t2["assigned_agent"] == "gemini-pc2"
    assert t2["shed_from"] == "claude-pc1"


def test_ten_percent_threshold_checkpoints_and_hands_off_until_reset(tmp_path: Path):
    t0 = datetime(2026, 12, 16, 16, 0, 0, tzinfo=UTC)
    reset_5pm = "2026-12-16T17:00:00Z"

    register_agent(tmp_path, agent_id="agent-a", node_id="pc-1", model="claude", remaining_pct=40.0, max_load=2)
    register_agent(tmp_path, agent_id="agent-b", node_id="pc-2", model="gemini", remaining_pct=85.0, max_load=2)

    task = assign_task(tmp_path, title="Edit Cyber Team promo video", preferred_agent="agent-a", now=t0)
    assert task["assigned_agent"] == "agent-a"

    # agent-a hits 10% -> must save checkpoint, cool down until 5pm, and hand off to agent-b
    res = report_agent_budget(
        tmp_path,
        agent_id="agent-a",
        remaining_pct=10.0,
        reset_at=reset_5pm,
        checkpoint_summary="Finished rough cut and SRT captions; Filmora template still pending.",
        touched_files=["staged/edit_recipe.json", "staged/captions.srt"],
        next_step="Apply Tech Lower Third template in Filmora",
        now=t0,
    )
    assert res["handover_triggered"] is True
    assert res["agent"]["status"] == "cooling_down"
    assert len(res["handovers"]) == 1
    assert res["handovers"][0]["from_agent"] == "agent-a"
    assert res["handovers"][0]["to_agent"] == "agent-b"

    wf = load_workforce(tmp_path)
    updated_task = wf["tasks"][0]
    assert updated_task["assigned_agent"] == "agent-b"
    assert updated_task["checkpoint"]["next_step"] == "Apply Tech Lower Third template in Filmora"

    # After 5:00 PM reset, agent-a automatically returns to available at 100%
    t_after = datetime(2026, 12, 16, 17, 5, 0, tzinfo=UTC)
    t_new = assign_task(tmp_path, title="Post-reset task", preferred_agent="agent-a", now=t_after)
    assert t_new["assigned_agent"] == "agent-a"
