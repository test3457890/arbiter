"""T12: real actions on the client are gated by local policy and local approval.

Each test names the control it guards. If the control is removed, the test fails.
"""

import asyncio
import json
import os
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from unittest.mock import patch

import pytest
import yaml

from arbiter.cli import _chat, build_parser
from arbiter.client import actions as actions_mod
from arbiter.client.actions import ActionError, ActionGate, Prepared, run_command
from arbiter.client.node import HubRefused, Node
from arbiter.hub.auth import enroll_local, node_key_path
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key, write_private_key
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import ACTION_PREFIX, MAX_BODY, new_envelope

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = yaml.safe_load((ROOT / "config/actions.example.yaml").read_text(encoding="utf-8"))
SECRET_TEXT = "lab notes line one\n"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=30))


def make_policy(shared: Path, **overrides) -> PolicyEngine:
    now = datetime.now(UTC)
    scope = {
        "authorized_by": "test operator",
        "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
        "read_roots": [str(shared)],
        "roles": {"defender": ["read_file", "run_readonly_diag"], "guest": []},
    }
    scope.update(overrides)
    return PolicyEngine(scope, ACTIONS)


def request(action: str, args, *, sender="node-a", to="node-c", **kw):
    body = args if isinstance(args, str) else json.dumps(args)
    return new_envelope(
        from_=sender, to=to, type="task", intent=ACTION_PREFIX + action, body=body, **kw,
    )


class Approver:
    def __init__(self, answer=True, side_effect=None):
        self.answer = answer
        self.side_effect = side_effect
        self.calls: list[Prepared] = []

    async def __call__(self, env, decision: Decision, prepared: Prepared) -> bool:
        self.calls.append(prepared)
        if self.side_effect:
            self.side_effect()
        return self.answer


@pytest.fixture
def shared(tmp_path):
    d = tmp_path / "shared"
    d.mkdir()
    (d / "notes.txt").write_bytes(SECRET_TEXT.encode())  # bytes: no newline translation
    return d


@pytest.fixture
def audit_path(tmp_path):
    return tmp_path / "actions.log.jsonl"


def events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    assert verify_chain(path)[0]
    return [json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines()]


def gate(shared, audit_path, approver=None, **kw):
    policy = kw.pop("policy", None) or make_policy(shared)
    return ActionGate(policy, ChainLog(audit_path), approve=approver, **kw)


def respond(g: ActionGate, env, role="defender"):
    return run(g.respond(env, "node-c", role))


# ---------- the allowed path ----------

def test_allowed_read_asks_once_then_returns_excerpt(shared, audit_path):
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    target = shared / "notes.txt"
    body = respond(g, request("read_file", {"path": str(target)}))
    assert body == "ok: " + SECRET_TEXT
    assert len(approver.calls) == 1
    assert approver.calls[0].touches == [str(target.resolve())]
    assert [e["event"] for e in events(audit_path)] == ["action_allowed"]
    assert events(audit_path)[0]["path"] == str(target.resolve())
    assert events(audit_path)[0]["approval"] == "yes"


def test_audit_records_operator_answer(shared, audit_path):
    """The human's yes or no is in the audit log, and 'not asked' when no prompt ran."""
    target = {"path": str(shared / "notes.txt")}
    respond(gate(shared, audit_path, Approver(False)), request("read_file", target))
    respond(gate(shared, audit_path, Approver(True)), request("read_file", target), role="guest")
    respond(gate(shared, audit_path, None), request("read_file", target))
    assert [(e["event"], e["approval"]) for e in events(audit_path)] == [
        ("action_denied", "no"),
        ("action_denied", "not asked"),
        ("action_denied", "not asked"),
    ]


def test_audit_records_yes_even_when_window_closes_during_prompt(shared, audit_path):
    """A yes that arrives after the window closed is still recorded as the operator's answer."""
    policy = make_policy(shared)

    def close_window():
        policy.end = datetime.now(UTC) - timedelta(hours=1)

    approver = Approver(True, side_effect=close_window)
    g = gate(shared, audit_path, approver, policy=policy)
    with patch.object(actions_mod, "_read_excerpt") as reader:
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body.startswith("denied: ")
    reader.assert_not_called()
    (entry,) = events(audit_path)
    assert (entry["event"], entry["approval"]) == ("action_denied", "yes")


def test_broken_prompt_is_denied_and_audited(shared, audit_path):
    def boom():
        raise RuntimeError("stdin closed")

    g = gate(shared, audit_path, Approver(True, side_effect=boom))
    with patch.object(actions_mod, "_read_excerpt") as reader:
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: local approval prompt failed"
    reader.assert_not_called()
    (entry,) = events(audit_path)
    assert (entry["event"], entry["approval"]) == ("action_denied", "error")


def test_failed_action_records_approval(shared, audit_path):
    async def broken(cmd, timeout):
        raise ActionError("diagnostic failed")

    g = gate(shared, audit_path, Approver(True), run_cmd=broken)
    body = respond(g, request("run_readonly_diag", {"name": "ip_addr"}))
    assert body == "error: diagnostic failed"
    assert [(e["event"], e["approval"]) for e in events(audit_path)] == [
        ("action_allowed", "yes"), ("action_failed", "yes"),
    ]


# ---------- denials never prompt and never run ----------

@pytest.mark.parametrize("role", ["guest", "attacker"])
def test_policy_denial_never_prompts_or_reads(shared, audit_path, role):
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    with patch.object(actions_mod, "_read_excerpt") as reader:
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}), role=role)
    assert body == f"denied: role '{role}' may not use 'read_file'"
    assert approver.calls == []
    reader.assert_not_called()
    assert [e["event"] for e in events(audit_path)] == ["action_denied"]


def test_declined_approval_never_reads(shared, audit_path):
    approver = Approver(False)
    g = gate(shared, audit_path, approver)
    with patch.object(actions_mod, "_read_excerpt") as reader:
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: local operator declined approval"
    assert len(approver.calls) == 1
    reader.assert_not_called()
    assert events(audit_path)[0]["reason"] == "local operator declined approval"


def test_no_approver_means_no_action_when_risk_needs_approval(shared, audit_path):
    g = gate(shared, audit_path, approver=None)
    body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: local approval is unavailable"


def test_sender_risk_field_is_ignored(shared, audit_path):
    """A sender cannot skip the prompt by claiming risk none."""
    approver = Approver(False)
    g = gate(shared, audit_path, approver)
    env = request("read_file", {"path": str(shared / "notes.txt")}, risk="none")
    assert respond(g, env).startswith("denied:")
    assert len(approver.calls) == 1


def test_window_closing_during_prompt_denies(shared, audit_path):
    policy = make_policy(shared)

    def close_window():
        policy.end = datetime.now(UTC) - timedelta(seconds=1)

    approver = Approver(True, side_effect=close_window)
    g = gate(shared, audit_path, approver, policy=policy)
    with patch.object(actions_mod, "_read_excerpt") as reader:
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: outside the authorized time window"
    reader.assert_not_called()


# ---------- paths ----------

def test_path_outside_read_roots_denied(shared, audit_path, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    body = respond(g, request("read_file", {"path": str(outside)}))
    assert body.startswith("denied: path ") and "outside read_roots" in body
    assert approver.calls == []


def test_dot_dot_escape_denied(shared, audit_path, tmp_path):
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(shared / ".." / "outside.txt")}))
    assert "outside read_roots" in body


def test_relative_path_denied(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    assert respond(g, request("read_file", {"path": "notes.txt"})) == (
        "denied: path must be absolute"
    )


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this machine")


def test_symlink_out_of_read_roots_denied(shared, audit_path, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    _symlink_or_skip(shared / "link.txt", outside)
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    body = respond(g, request("read_file", {"path": str(shared / "link.txt")}))
    assert "outside read_roots" in body
    assert approver.calls == []


def test_path_swapped_after_approval_is_not_read(shared, audit_path, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    victim = shared / "notes.txt"
    probe = shared / "probe-link"
    _symlink_or_skip(probe, outside)
    probe.unlink()

    def swap():
        victim.unlink()
        victim.symlink_to(outside)

    g = gate(shared, audit_path, Approver(True, side_effect=swap))
    body = respond(g, request("read_file", {"path": str(victim)}))
    assert body.startswith("denied:") or body == "error: path changed after approval"
    assert "private" not in body


def _junction_or_skip(link: Path, target: Path) -> None:
    """Windows directory junction: needs no admin rights, and resolve() follows it."""
    if os.name != "nt":
        pytest.skip("junctions are Windows only (symlink tests cover Linux)")
    import subprocess

    done = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False,
    )
    if done.returncode != 0:
        pytest.skip("could not create a junction")


def test_junction_out_of_read_roots_denied(shared, audit_path, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("private", encoding="utf-8")
    _junction_or_skip(shared / "jump", outside)
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    body = respond(g, request("read_file", {"path": str(shared / "jump" / "secret.txt")}))
    assert "outside read_roots" in body
    assert approver.calls == []


def test_folder_swapped_for_junction_after_approval_is_not_read(shared, audit_path, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text("private", encoding="utf-8")
    sub = shared / "sub"
    sub.mkdir()
    (sub / "notes.txt").write_bytes(SECRET_TEXT.encode())

    def swap():
        sub.rename(shared / "sub-old")
        _junction_or_skip(sub, outside)

    g = gate(shared, audit_path, Approver(True, side_effect=swap))
    body = respond(g, request("read_file", {"path": str(sub / "notes.txt")}))
    assert body == "error: path changed after approval"


@pytest.mark.parametrize("path", [
    r"\\lab-host\share\notes.txt",
    "//lab-host/share/notes.txt",
    r"\\?\C:\lab\notes.txt",
    "/lab/shared/notes\x1b[2Jfake.txt",
    "/lab/shared/notes\n.txt",
])
def test_unsafe_path_forms_denied_before_resolving(shared, audit_path, path):
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    with patch.object(Path, "resolve", side_effect=AssertionError("must not resolve")):
        body = respond(g, request("read_file", {"path": path}))
    assert body in (
        "denied: network and device paths are not allowed",
        "denied: path has control characters",
    )
    assert approver.calls == []


@pytest.mark.skipif(os.name != "nt", reason="alternate data streams are an NTFS feature")
def test_alternate_data_stream_denied(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(shared / "notes.txt") + ":hidden"}))
    assert body == "denied: alternate data streams are not allowed"


def test_resolve_error_is_denied_and_audited(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    with patch.object(Path, "resolve", side_effect=OSError("link loop")):
        body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: path could not be resolved (OSError)"
    assert [e["event"] for e in events(audit_path)] == ["action_denied"]


def test_chat_prompts_never_share_an_answer():
    """A status prompt and an action prompt at once: each answer reaches its own prompt."""
    from arbiter.cli import _ChatApproval

    async def go():
        chat = _ChatApproval()
        decision = Decision(True, "in scope", needs_approval=True)
        prepared = Prepared(
            action="read_file", what_happens="read a file", touches=[], run=lambda: None,
        )
        env = new_envelope(from_="node-a", to="node-c", type="task", intent="action:read_file")
        status = asyncio.create_task(chat.confirm(env, decision))
        action = asyncio.create_task(chat.confirm_action(env, decision, prepared))
        await settle(lambda: chat._answer is not None)
        assert chat.accept("yes")
        await settle(lambda: status.done() or action.done())
        first_done = status if status.done() else action
        assert first_done.result() is True
        await settle(lambda: chat._answer is not None)
        assert chat.accept("no")
        second = action if first_done is status else status
        assert await asyncio.wait_for(second, 2) is False

    run(go())


def test_old_actions_config_without_needs_path_still_limits_reads(shared, audit_path, tmp_path):
    """An actions.yaml written before T12 has no needs_path. The gate must still use read_roots."""
    old = json.loads(json.dumps(ACTIONS))
    old["actions"]["read_file"].pop("needs_path")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    now = datetime.now(UTC)
    for roots in ([str(shared)], []):
        policy = PolicyEngine({
            "authorized_by": "test operator",
            "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
            "read_roots": roots, "roles": {"defender": ["read_file"]},
        }, old)
        approver = Approver(True)
        g = ActionGate(policy, ChainLog(audit_path), approve=approver)
        body = run(g.respond(request("read_file", {"path": str(outside)}), "node-c", "defender"))
        assert "outside read_roots" in body
        assert approver.calls == []


@pytest.mark.skipif(os.name == "nt", reason="backslash is a separator on Windows")
def test_backslash_path_refused_on_posix(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(shared) + "/x\\..\\notes.txt"}))
    assert body == "denied: backslash in path is not allowed"


@pytest.mark.skipif(os.name == "nt", reason="backslash is a separator on Windows")
def test_engine_backslash_is_not_a_separator_on_posix():
    now = datetime.now(UTC)
    eng = PolicyEngine({
        "authorized_by": "x", "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
        "read_roots": ["/lab/shared"], "roles": {"defender": ["read_file"]},
    }, ACTIONS)
    assert not eng.path_readable("/lab/other\\..\\shared/notes.txt")
    assert eng.path_readable("/lab/shared/notes.txt")


def test_symlinked_keys_file_target_is_protected(shared, audit_path):
    data = shared / "data"
    data.mkdir()
    real = shared / "keys-real.json"
    real.write_text('{"nodes": {}}', encoding="utf-8")
    _symlink_or_skip(data / "keys.json", real)
    approver = Approver(True)
    g = gate(shared, audit_path, approver, protected_paths=[data, data / "keys.json"])
    body = respond(g, request("read_file", {"path": str(real)}))
    assert body == "denied: path is protected on this node"
    assert approver.calls == []


def test_peer_text_cannot_carry_terminal_escapes(capsys):
    from arbiter.cli import _print_env, _safe_text

    assert _safe_text("ok\n\tline") == "ok\n\tline"
    assert _safe_text("\x1b[2J\x9b1A\x07Approve?") == "\\x1b[2J\\x9b1A\\x07Approve?"
    _print_env(new_envelope(from_="node-b", to="node-c", body="\x1b[2Jfake prompt"))
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\\x1b[2Jfake prompt" in out


def test_protected_path_denied_even_inside_read_roots(shared, audit_path):
    data = shared / "data"
    data.mkdir()
    (data / "keys.json").write_text('{"node-a": "secret"}', encoding="utf-8")
    approver = Approver(True)
    g = gate(shared, audit_path, approver, protected_paths=[data])
    body = respond(g, request("read_file", {"path": str(data / "keys.json")}))
    assert body == "denied: path is protected on this node"
    assert approver.calls == []


def test_hard_blocked_path_denied_even_with_root_read_roots(audit_path, tmp_path):
    blocked = Path("C:/Windows/win.ini") if os.name == "nt" else Path("/etc/hostname")
    policy = make_policy(Path(blocked.anchor))
    approver = Approver(True)
    g = ActionGate(policy, ChainLog(audit_path), approve=approver)
    body = run(g.respond(request("read_file", {"path": str(blocked)}), "node-c", "defender"))
    assert body.startswith("denied: path ") and "hard-blocked" in body
    assert approver.calls == []


def test_missing_file_reports_error_without_details(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(shared / "nope.txt")}))
    assert body == "error: could not complete action (FileNotFoundError)"
    assert [e["event"] for e in events(audit_path)] == ["action_allowed", "action_failed"]


def test_directory_is_not_read(shared, audit_path):
    sub = shared / "sub"
    sub.mkdir()
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(sub)}))
    assert body.startswith("error:")


def test_excerpt_is_capped(shared, audit_path):
    big = shared / "big.txt"
    big.write_text("x" * 50_000, encoding="utf-8")
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(big)}))
    assert body == "ok: " + "x" * actions_mod.EXCERPT_BYTES


def test_excerpt_is_redacted(shared, audit_path):
    f = shared / "cfg.txt"
    f.write_text("password=hunter2\n", encoding="utf-8")
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(f)}))
    assert "hunter2" not in body and "[REDACTED]" in body


# ---------- request checks ----------

@pytest.mark.parametrize("raw", [
    "not json", "[]", "42", '{"path": "/x", "extra": 1}', "{}", '{"path": ""}',
])
def test_malformed_arguments_denied(shared, audit_path, raw):
    approver = Approver(True)
    g = gate(shared, audit_path, approver)
    assert respond(g, request("read_file", raw)) == "denied: malformed action arguments"
    assert approver.calls == []


@pytest.mark.parametrize("name", ["lab_scan", "rm_rf", "shell", ""])
def test_action_without_handler_denied(shared, audit_path, name):
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request(name, {"target": "10.10.0.5"}))
    assert body == f"denied: action '{name}' is not available on this node"


def test_duplicate_request_runs_once(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    env = request("read_file", {"path": str(shared / "notes.txt")})
    assert respond(g, env).startswith("ok: ")
    assert respond(g, env) == "denied: duplicate request"


def test_old_request_denied(shared, audit_path):
    later = datetime.now(UTC) + timedelta(minutes=10)
    g = gate(shared, audit_path, Approver(True), now=lambda: later)
    body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}))
    assert body == "denied: request is too old"


def test_indirect_request_denied(shared, audit_path):
    g = gate(shared, audit_path, Approver(True))
    env = request("read_file", {"path": str(shared / "notes.txt")}, to="broadcast")
    assert respond(g, env) == "denied: action request requires a direct recipient"


@pytest.mark.parametrize("role", [None, "", 5])
def test_missing_sender_role_denied(shared, audit_path, role):
    g = gate(shared, audit_path, Approver(True))
    body = respond(g, request("read_file", {"path": str(shared / "notes.txt")}), role=role)
    assert body == "denied: missing authenticated sender role"


# ---------- fixed diagnostics ----------

def test_diag_runs_only_the_fixed_command(shared, audit_path):
    calls = []

    async def fake_runner(argv, timeout):
        calls.append(tuple(argv))
        return "IPv4 Address: 10.10.0.5\ntoken=abc123\n"

    approver = Approver(True)
    g = gate(shared, audit_path, approver, run_cmd=fake_runner)
    body = respond(g, request("run_readonly_diag", {"name": "ipconfig"}))
    assert calls == [("ipconfig", "/all")]
    assert body.startswith("ok: IPv4 Address: 10.10.0.5")
    assert "abc123" not in body
    assert "ipconfig /all" in approver.calls[0].what_happens
    assert events(audit_path)[0]["diagnostic"] == "ipconfig"


@pytest.mark.parametrize("args", [{"name": "cmd /c del"}, {"name": "ipconfig", "argv": ["x"]}])
def test_diag_rejects_anything_not_in_the_fixed_list(shared, audit_path, args):
    async def fake_runner(argv, timeout):
        raise AssertionError("must not run")

    g = gate(shared, audit_path, Approver(True), run_cmd=fake_runner)
    assert respond(g, request("run_readonly_diag", args)) == "denied: malformed action arguments"


def test_diag_output_fits_one_message(shared, audit_path):
    async def fake_runner(argv, timeout):
        return "y" * 20_000

    g = gate(shared, audit_path, Approver(True), run_cmd=fake_runner)
    body = respond(g, request("run_readonly_diag", {"name": "ip_addr"}))
    assert len(body) <= MAX_BODY and body.endswith("...")


def test_diag_failure_is_audited(shared, audit_path):
    async def fake_runner(argv, timeout):
        raise ActionError("diagnostic is not available on this machine")

    g = gate(shared, audit_path, Approver(True), run_cmd=fake_runner)
    body = respond(g, request("run_readonly_diag", {"name": "wlan"}))
    assert body == "error: diagnostic is not available on this machine"
    assert [e["event"] for e in events(audit_path)] == ["action_allowed", "action_failed"]


def test_run_command_uses_no_shell_and_reports_missing_binary():
    out = run(run_command([sys.executable, "-c", "print('diag ok')"], 10))
    assert out.strip() == "diag ok"
    with pytest.raises(ActionError, match="not available"):
        run(run_command(["arbiter-no-such-command-xyz"], 10))
    # shell syntax is passed as a literal argument, never interpreted
    out = run(run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", "a; echo b"], 10))
    assert out.strip() == "a; echo b"


def test_run_command_times_out():
    with pytest.raises(ActionError, match="timed out"):
        run(run_command([sys.executable, "-c", "import time; time.sleep(30)"], 0.5))


# ---------- end to end through the hub ----------

class Lab:
    def __init__(self, tmp_path):
        self.keys = {
            "node-a": enroll_local(tmp_path, "node-a", "defender"),
            "node-b": enroll_local(tmp_path, "node-b", "attacker"),
            "node-c": enroll_local(tmp_path, "node-c", "station"),
        }
        self.hub = Hub(tmp_path, port=0)

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.hub.port}"

    def node(self, name, inbox=None, **kw):
        cb = (lambda e: inbox.append(e)) if inbox is not None else None
        return Node(
            name, self.keys[name], self.url, on_message=cb, hub_public=self.hub.public_key, **kw,
        )


async def settle(pred, timeout=5.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def test_action_request_end_to_end(tmp_path, shared, audit_path):
    async def go():
        lab = Lab(tmp_path)
        approver = Approver(True)
        g = ActionGate(make_policy(shared), ChainLog(audit_path), approve=approver)
        ia, ib = [], []
        await lab.hub.start()
        try:
            async with (
                lab.node("node-c", actions=g),
                lab.node("node-a", ia) as a,
                lab.node("node-b", ib) as b,
            ):
                with pytest.raises(HubRefused, match="action request requires a direct"):
                    await a.send(
                        "broadcast", json.dumps({"path": str(shared / "notes.txt")}),
                        type="task", intent="action:read_file",
                    )
                denied = await b.send(
                    "node-c", json.dumps({"path": str(shared / "notes.txt")}),
                    type="task", intent="action:read_file",
                )
                await settle(lambda: len(ib) == 1)
                assert ib[0].reply_to == denied.id
                assert ib[0].body == "denied: role 'attacker' may not use 'read_file'"
                assert approver.calls == []

                allowed = await a.send(
                    "node-c", json.dumps({"path": str(shared / "notes.txt")}),
                    type="task", intent="action:read_file",
                )
                await settle(lambda: len(ia) == 1)
                assert ia[0].reply_to == allowed.id
                assert ia[0].type == "result" and ia[0].intent == "action:read_file"
                assert ia[0].body == "ok: " + SECRET_TEXT
                assert len(approver.calls) == 1
        finally:
            await lab.hub.stop()
        assert [e["event"] for e in events(audit_path)] == ["action_denied", "action_allowed"]

    run(go())


def test_role_field_in_body_is_refused(tmp_path, shared, audit_path):
    """A body cannot carry a role: the strict schema refuses it, and only the hub-signed
    sender_role is ever used (see test_action_request_end_to_end for the role check)."""
    async def go():
        lab = Lab(tmp_path)
        g = ActionGate(make_policy(shared), ChainLog(audit_path), approve=Approver(True))
        ib = []
        await lab.hub.start()
        try:
            async with lab.node("node-c", actions=g), lab.node("node-b", ib) as b:
                await b.send(
                    "node-c",
                    json.dumps({"path": str(shared / "notes.txt"), "role": "defender"}),
                    type="task", intent="action:read_file",
                )
                await settle(lambda: len(ib) == 1)
                assert ib[0].body == "denied: malformed action arguments"
        finally:
            await lab.hub.stop()

    run(go())


def test_kill_switch_holds_queued_action_requests(tmp_path, shared, audit_path):
    async def go():
        lab = Lab(tmp_path)
        approver = Approver(True)
        g = ActionGate(make_policy(shared), ChainLog(audit_path), approve=approver)
        ia = []
        await lab.hub.start()
        try:
            async with lab.node("node-a", ia) as a:
                queued = await a.send(
                    "node-c", json.dumps({"path": str(shared / "notes.txt")}),
                    type="task", intent="action:read_file",
                )
                (tmp_path / "KILL").write_text("x")
                async with lab.node("node-c", actions=g):
                    await asyncio.sleep(0.5)
                    assert approver.calls == []  # frozen hub delivered nothing
                    assert ia == []
                (tmp_path / "KILL").unlink()
                async with lab.node("node-c", actions=g):
                    await settle(lambda: len(ia) == 1)
                    assert ia[0].reply_to == queued.id
                    assert ia[0].body == "ok: " + SECRET_TEXT
        finally:
            await lab.hub.stop()

    run(go())


def test_chat_respond_actions_prompts_local_operator(tmp_path, shared, capsys):
    async def go():
        lab = Lab(tmp_path)
        data = tmp_path / "data"
        data.mkdir()
        shutil.copyfile(tmp_path / "hub.pub", data / "hub.pub")
        shutil.copyfile(tmp_path / "keys.json", data / "keys.json")
        node_identity = node_key_path(data, "node-c")
        write_private_key(node_identity, lab.keys["node-c"])
        hub_identity = data / "hub-identity.key"
        write_private_key(hub_identity, new_private_key())
        now = datetime.now(UTC)
        scope_path = tmp_path / "scope.yaml"
        scope_path.write_text(json.dumps({
            "authorized_by": "test operator",
            "window": {
                "start": (now - timedelta(hours=1)).isoformat(),
                "end": (now + timedelta(hours=1)).isoformat(),
            },
            "read_roots": [str(shared), str(data)],  # data inside read_roots on purpose
            "roles": {"defender": ["read_file"]},
        }), encoding="utf-8")
        actions_path = tmp_path / "actions.yaml"
        actions_path.write_text(json.dumps(ACTIONS), encoding="utf-8")
        stdin = Queue()
        output = ""

        def prompts():
            nonlocal output
            output += capsys.readouterr().out
            return output.count("Approve? type yes: ")

        await lab.hub.start()
        try:
            args = build_parser().parse_args([
                "--data", str(data), "chat", "node-c", "--to", "node-a",
                "--url", lab.url, "--respond-actions",
                "--scope", str(scope_path), "--actions", str(actions_path),
            ])
            receiver = asyncio.create_task(_chat(args, read_line=stdin.get))
            try:
                await settle(lambda: "node-c" in lab.hub.conns)
                ia = []
                async with lab.node("node-a", ia) as a:
                    body = json.dumps({"path": str(shared / "notes.txt")})
                    await a.send("node-c", body, type="task", intent="action:read_file")
                    await settle(lambda: prompts() == 1)
                    assert "ACTION REQUEST: read_file" in output
                    assert str((shared / "notes.txt").resolve()) in output
                    stdin.put("no\n")
                    await settle(lambda: len(ia) == 1)
                    assert ia[0].body == "denied: local operator declined approval"

                    await a.send("node-c", body, type="task", intent="action:read_file")
                    await settle(lambda: prompts() == 2)
                    stdin.put("yes\n")
                    await settle(lambda: len(ia) == 2)
                    assert ia[1].body == "ok: " + SECRET_TEXT

                    keys = json.dumps({"path": str(data / "keys.json")})
                    await a.send("node-c", keys, type="task", intent="action:read_file")
                    await settle(lambda: len(ia) == 3)
                    # only the CLI's protected paths stop this: data is inside read_roots
                    assert ia[2].body == "denied: path is protected on this node"
                    assert prompts() == 2  # never prompted for the keys file
                    for count, path in enumerate((node_identity, hub_identity), start=4):
                        body = json.dumps({"path": str(path)})
                        await a.send("node-c", body, type="task", intent="action:read_file")
                        await settle(lambda count=count: len(ia) == count)
                        assert ia[-1].body == "denied: path is protected on this node"
                        assert prompts() == 2
            finally:
                stdin.put("/quit\n")
                await receiver
        finally:
            await lab.hub.stop()

    run(go())


def test_chat_do_command_sends_action_request(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        data = tmp_path / "data"
        data.mkdir()
        shutil.copyfile(tmp_path / "hub.pub", data / "hub.pub")
        write_private_key(node_key_path(data, "node-a"), lab.keys["node-a"])
        await lab.hub.start()
        try:
            ic = []
            async with lab.node("node-c", ic):
                args = build_parser().parse_args([
                    "--data", str(data), "chat", "node-a", "--to", "node-c", "--url", lab.url,
                ])
                stdin = Queue()
                sender = asyncio.create_task(_chat(args, read_line=stdin.get))
                stdin.put('/do run_readonly_diag {"name": "ipconfig"}\n')
                await settle(lambda: len(ic) == 1)
                stdin.put("/quit\n")
                await sender
                assert ic[0].type == "task" and ic[0].intent == "action:run_readonly_diag"
                assert json.loads(ic[0].body) == {"name": "ipconfig"}
        finally:
            await lab.hub.stop()

    run(go())
