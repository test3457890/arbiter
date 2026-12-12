"""The status probe audits every request and records the local operator's answer.

Fix for the audit gap found in T16 stage 1. If a control is removed, a test fails.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from arbiter.client import status_probe
from arbiter.client.status_probe import StatusProbe
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import PolicyEngine
from arbiter.protocol import STATUS_PROBE, new_envelope


def make_policy(risk: str) -> PolicyEngine:
    now = datetime.now(UTC)
    return PolicyEngine({
        "authorized_by": "test operator",
        "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
        "roles": {"defender": [STATUS_PROBE]},
    }, {"actions": {STATUS_PROBE: {"category": "diag", "risk": risk}}})


def probe_request():
    return new_envelope(from_="node-a", to="node-c", type="status", intent=STATUS_PROBE)


def entries(path):
    assert verify_chain(path)[0]
    return [json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines()]


def ask(probe: StatusProbe) -> str:
    return asyncio.run(probe.respond(probe_request(), "node-c", "defender"))


def test_no_approver_is_denied_and_audited(tmp_path):
    log = tmp_path / "a.jsonl"
    assert ask(StatusProbe(make_policy("low"), ChainLog(log))) == (
        "denied: local approval is unavailable"
    )
    assert [(e["event"], e["approval"]) for e in entries(log)] == [("action_denied", "not asked")]


def test_yes_then_window_closed_is_denied_and_records_yes(tmp_path):
    log = tmp_path / "a.jsonl"
    policy = make_policy("low")

    async def approve(env, decision):
        policy.end = datetime.now(UTC) - timedelta(hours=1)
        return True

    with patch.object(status_probe, "_probe_status") as run:
        body = ask(StatusProbe(policy, ChainLog(log), approve=approve))
    assert body.startswith("denied: ")
    run.assert_not_called()
    assert [(e["event"], e["approval"]) for e in entries(log)] == [("action_denied", "yes")]


def test_broken_prompt_is_denied_and_audited(tmp_path):
    log = tmp_path / "a.jsonl"

    async def approve(env, decision):
        raise RuntimeError("stdin closed")

    with patch.object(status_probe, "_probe_status") as run:
        body = ask(StatusProbe(make_policy("low"), ChainLog(log), approve=approve))
    assert body == "denied: local approval prompt failed"
    run.assert_not_called()
    assert [(e["event"], e["approval"]) for e in entries(log)] == [("action_denied", "error")]


def test_audit_entry_is_written_before_the_probe_runs(tmp_path):
    log = tmp_path / "a.jsonl"
    seen = []

    def probe_status():
        seen.append([e["event"] for e in entries(log)])
        return "ready"

    with patch.object(status_probe, "_probe_status", side_effect=probe_status):
        assert ask(StatusProbe(make_policy("none"), ChainLog(log))) == "ready"
    assert seen == [["action_allowed"]]
