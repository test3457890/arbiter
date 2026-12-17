"""Tests for the policy-gated, paced Opensky desktop automation adapter."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from arbiter.client.actions import ActionGate
from arbiter.client.opensky import (
    OpenskyActionArgs,
    OpenskyError,
    OpenskyStep,
    execute_opensky_plan,
    validate_opensky_request,
)
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import PolicyEngine
from arbiter.protocol import Envelope, now_rfc3339


def _policy(allow_opensky: bool = True, risk: str = "high") -> PolicyEngine:
    now = datetime.now(UTC)
    scope = {
        "authorized_by": "Brett",
        "window": {
            "start": (now - timedelta(hours=1)).isoformat(),
            "end": (now + timedelta(hours=1)).isoformat(),
        },
        "lab_mode": False,
        "roles": {"operator": ["opensky_action"] if allow_opensky else []},
    }
    actions = {
        "actions": {
            "opensky_action": {
                "category": "diag",
                "risk": risk,
                "needs_target": False,
            }
        }
    }
    return PolicyEngine(scope, actions)


def _envelope(body: dict) -> Envelope:
    return Envelope(
        **{
            "id": str(uuid.uuid4()),
            "ts": now_rfc3339(),
            "from": "jarvis-node",
            "to": "workstation",
            "session": "video-1",
            "type": "task",
            "intent": "action:opensky_action",
            "body": json.dumps(body),
        }
    )


def test_validate_blocks_unlisted_and_sensitive_apps():
    # Hard-blocked system app
    bad_sys = OpenskyActionArgs(
        app="Windows PowerShell",
        steps=[OpenskyStep(op="focus_window", target="PowerShell")],
    )
    with pytest.raises(OpenskyError, match="hard-blocked"):
        validate_opensky_request(bad_sys)

    # Unlisted app
    unlisted = OpenskyActionArgs(
        app="Chrome",
        steps=[OpenskyStep(op="focus_window", target="Chrome")],
    )
    with pytest.raises(OpenskyError, match="allowlist"):
        validate_opensky_request(unlisted)

    # Blocked hotkey even inside Filmora
    bad_hk = OpenskyActionArgs(
        app="Wondershare Filmora",
        steps=[OpenskyStep(op="send_hotkey", value="Win+R")],
    )
    with pytest.raises(OpenskyError, match="hard-blocked"):
        validate_opensky_request(bad_hk)


def test_execute_dry_run_preview_and_live_pacing_with_midrun_kill(tmp_path: Path):
    async def _run():
        args = OpenskyActionArgs(
            app="Wondershare Filmora",
            dry_run=True,
            step_delay_ms=500,
            steps=[
                OpenskyStep(op="focus_window", target="Filmora"),
                OpenskyStep(op="send_hotkey", value="ctrl+i"),
            ],
        )
        preview = await execute_opensky_plan(args)
        assert preview["mode"] == "dry_run"
        assert len(preview["steps"]) == 2

        # Live execution with pacing and KILL switch triggered after step 1
        kill_file = tmp_path / "KILL"
        sleeps: list[float] = []
        executed: list[str] = []

        async def fake_exec(app: str, step: OpenskyStep) -> str:
            executed.append(step.op)
            if len(executed) == 1:
                kill_file.write_text("frozen\n", encoding="utf-8")
            return f"ran:{step.op}"

        async def fake_sleep(sec: float) -> None:
            sleeps.append(sec)

        live_args = args.model_copy(update={"dry_run": False})
        res = await execute_opensky_plan(
            live_args, kill_file=kill_file, executor=fake_exec, sleep_fn=fake_sleep
        )
        assert res["halted"] is True
        assert res["completed_steps"] == 1
        assert executed == ["focus_window"]
        assert sleeps == [0.5]

    asyncio.run(_run())


def test_action_gate_enforces_approval_and_audits_opensky(tmp_path: Path):
    async def _run():
        log_path = tmp_path / "actions.log.jsonl"
        audit = ChainLog(log_path)
        asked = []

        async def approve_yes(req, dec, prep):
            asked.append((dec.needs_second_confirm, prep.action))
            return True

        gate = ActionGate(_policy(allow_opensky=True, risk="high"), audit, approve=approve_yes)
        env = _envelope({
            "app": "Wondershare Filmora",
            "dry_run": True,
            "steps": [{"op": "focus_window", "target": "Filmora"}],
        })
        reply = await gate.respond(env, "workstation", "operator")
        assert reply.startswith("ok: ")
        assert '"mode": "dry_run"' in reply
        assert asked == [(True, "opensky_action")]

        ok, bad_line, _ = verify_chain(log_path)
        assert ok is True
        assert bad_line is None

    asyncio.run(_run())
