"""Tests for the read-only lab_scan client executor (T12)."""

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from arbiter.client import actions as actions_mod
from arbiter.client.actions import ActionGate, Prepared
from arbiter.client.node import Node
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import Hub
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import ACTION_PREFIX, MAX_BODY, new_envelope

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = yaml.safe_load((ROOT / "config/actions.example.yaml").read_text(encoding="utf-8"))


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=30))


def make_policy(shared: Path, **overrides) -> PolicyEngine:
    now = datetime.now(UTC)
    scope = {
        "authorized_by": "test operator",
        "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
        "lab_mode": True,
        "targets": [{"cidr": "10.10.0.0/24"}, {"host": "lab-victim-1"}],
        "read_roots": [str(shared)],
        "roles": {
            "attacker": ["lab_scan"],
            "defender": ["read_file", "run_readonly_diag"],
            "guest": [],
        },
    }
    scope.update(overrides)
    return PolicyEngine(scope, ACTIONS)


def request(args, *, sender="node-a", to="node-c", **kw):
    body = args if isinstance(args, str) else json.dumps(args)
    return new_envelope(
        from_=sender, to=to, type="task", intent=ACTION_PREFIX + "lab_scan", body=body, **kw,
    )


class RecordingApprover:
    def __init__(self, answer: bool = True, side_effect=None):
        self.answer = answer
        self.side_effect = side_effect
        self.calls: list[tuple[Decision, Prepared]] = []

    async def __call__(self, env, decision: Decision, prepared: Prepared) -> bool:
        self.calls.append((decision, prepared))
        if self.side_effect:
            self.side_effect()
        return self.answer


@pytest.fixture
def lab_dir(tmp_path):
    d = tmp_path / "lab"
    d.mkdir()
    (d / "sample.bin").write_bytes(b"\x7fELF\x02\x01\x01\x00" + bytes(range(256)))
    (d / "readme.txt").write_text("hello lab\n", encoding="utf-8")
    (d / "empty.dat").write_bytes(b"")
    return d


@pytest.fixture
def audit_path(tmp_path):
    return tmp_path / "lab_scan.log.jsonl"


def events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    assert verify_chain(path)[0]
    return [json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines()]


def gate(lab_dir, audit_path, approver=None, **kw):
    policy = kw.pop("policy", None) or make_policy(lab_dir)
    return ActionGate(policy, ChainLog(audit_path), approve=approver, **kw)


def respond(g: ActionGate, env, role="attacker"):
    return run(g.respond(env, "node-c", role))


# ---------- file inspection ----------

def test_lab_scan_single_file_returns_structured_summary(lab_dir, audit_path):
    approver = RecordingApprover(True)
    g = gate(lab_dir, audit_path, approver)
    target_file = lab_dir / "sample.bin"
    raw = target_file.read_bytes()

    body = respond(g, request({"path": str(target_file), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    assert len(body) <= MAX_BODY
    data = json.loads(body[4:])
    assert data["kind"] == "file"
    assert data["name"] == "sample.bin"
    assert data["size"] == len(raw)
    assert data["sha256"] == hashlib.sha256(raw).hexdigest()
    assert data["type"] == "ELF"
    assert data["magic"] == "7f454c4602010100"
    assert 7.8 < data["entropy"] <= 8.0
    assert data["truncated"] is False

    assert len(approver.calls) == 1
    decision, prepared = approver.calls[0]
    assert decision.needs_approval and decision.needs_second_confirm
    assert prepared.touches == [str(target_file.resolve())]

    (entry,) = events(audit_path)
    assert entry["event"] == "action_allowed"
    assert entry["action"] == "lab_scan"
    assert entry["approval"] == "yes"
    assert entry["path"] == str(target_file.resolve())
    assert entry["target"] == "10.10.0.5"


@pytest.mark.parametrize(("name", "content", "expected_type", "expected_entropy"), [
    ("pe.exe", b"MZ\x90\x00" + b"A" * 60, "PE/MZ", None),
    ("doc.pdf", b"%PDF-1.7\n1 0 obj\n", "PDF", None),
    ("img.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "PNG", None),
    ("arch.zip", b"PK\x03\x04\x14\x00\x00\x00", "ZIP", None),
    ("zeros.bin", b"\x00" * 128, "binary", 0.0),
    ("const.txt", b"a" * 128, "text", 0.0),
    ("zero.bin", b"", "empty", 0.0),
])
def test_lab_scan_magic_and_entropy(lab_dir, audit_path, name, content, expected_type, expected_entropy):
    p = lab_dir / name
    p.write_bytes(content)
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(p), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    data = json.loads(body[4:])
    assert data["type"] == expected_type
    assert data["size"] == len(content)
    if expected_entropy is not None:
        assert data["entropy"] == expected_entropy


def test_lab_scan_truncates_read_at_max_read_bytes(lab_dir, audit_path, monkeypatch):
    monkeypatch.setattr(actions_mod, "LAB_SCAN_MAX_READ_BYTES", 64)
    p = lab_dir / "large.bin"
    p.write_bytes(b"X" * 200)
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(p), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    data = json.loads(body[4:])
    assert data["size"] == 200
    assert data["truncated"] is True
    assert data["sha256"] == hashlib.sha256(b"X" * 64).hexdigest()


# ---------- directory inspection & caps ----------

def test_lab_scan_directory_summary_and_protected_skip(lab_dir, audit_path):
    sub = lab_dir / "sub"
    sub.mkdir()
    (sub / "script.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    secret_dir = lab_dir / "keys_dir"
    secret_dir.mkdir()
    (secret_dir / "private.key").write_text("super-secret-key", encoding="utf-8")

    g = gate(lab_dir, audit_path, RecordingApprover(True), protected_paths=[secret_dir])
    body = respond(g, request({"path": str(lab_dir), "target": "lab-victim-1"}))
    assert body.startswith("ok: ")
    assert len(body) <= MAX_BODY
    data = json.loads(body[4:])
    assert data["kind"] == "dir"
    assert data["files"] == 4  # sample.bin, readme.txt, empty.dat, sub/script.sh
    assert data["dirs"] == 1
    assert data["skipped"] == 1  # keys_dir skipped
    assert data["capped"] is False
    assert data["types"] == {"ELF": 1, "empty": 1, "script": 1, "text": 1}
    assert all(s["name"] != "private.key" for s in data["samples"])


def test_lab_scan_directory_respects_file_cap(lab_dir, audit_path, monkeypatch):
    monkeypatch.setattr(actions_mod, "LAB_SCAN_MAX_FILES", 3)
    many = lab_dir / "many"
    many.mkdir()
    for i in range(8):
        (many / f"f{i}.txt").write_text(f"file {i}\n", encoding="utf-8")
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(many), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    data = json.loads(body[4:])
    assert data["files"] == 3
    assert data["capped"] is True


def test_lab_scan_directory_skips_symlinks(lab_dir, audit_path, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret", encoding="utf-8")
    link = lab_dir / "escape.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this machine")
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(lab_dir), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    data = json.loads(body[4:])
    assert data["skipped"] >= 1
    assert all(s["name"] != "escape.txt" for s in data["samples"])


# ---------- policy, protected paths, approval, TOCTOU ----------

def test_lab_scan_denied_without_lab_mode(lab_dir, audit_path):
    approver = RecordingApprover(True)
    policy = make_policy(lab_dir, lab_mode=False)
    g = gate(lab_dir, audit_path, approver, policy=policy)
    with patch.object(actions_mod, "_lab_scan") as scanner:
        body = respond(g, request({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5"}))
    assert body == "denied: offensive actions need lab_mode: true"
    assert approver.calls == []
    scanner.assert_not_called()
    assert [(e["event"], e["approval"]) for e in events(audit_path)] == [
        ("action_denied", "not asked"),
    ]


@pytest.mark.parametrize("target", ["8.8.8.8", "10.10.1.5", None])
def test_lab_scan_denied_for_out_of_scope_or_missing_target(lab_dir, audit_path, target):
    approver = RecordingApprover(True)
    g = gate(lab_dir, audit_path, approver)
    payload = {"path": str(lab_dir / "sample.bin")}
    if target is not None:
        payload["target"] = target
    with patch.object(actions_mod, "_lab_scan") as scanner:
        body = respond(g, request(payload))
    assert body.startswith("denied: ")
    assert approver.calls == []
    scanner.assert_not_called()


def test_lab_scan_denied_for_wrong_role(lab_dir, audit_path):
    approver = RecordingApprover(True)
    g = gate(lab_dir, audit_path, approver)
    body = respond(
        g, request({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5"}), role="defender",
    )
    assert body == "denied: role 'defender' may not use 'lab_scan'"
    assert approver.calls == []


def test_lab_scan_denied_outside_read_roots(lab_dir, audit_path, tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"private")
    approver = RecordingApprover(True)
    g = gate(lab_dir, audit_path, approver)
    body = respond(g, request({"path": str(outside), "target": "10.10.0.5"}))
    assert "outside read_roots" in body
    assert approver.calls == []


def test_lab_scan_denied_on_protected_path(lab_dir, audit_path):
    secret = lab_dir / "keys.json"
    secret.write_text('{"k": "v"}', encoding="utf-8")
    approver = RecordingApprover(True)
    g = gate(lab_dir, audit_path, approver, protected_paths=[secret])
    with patch.object(actions_mod, "_lab_scan") as scanner:
        body = respond(g, request({"path": str(secret), "target": "10.10.0.5"}))
    assert body == "denied: path is protected on this node"
    assert approver.calls == []
    scanner.assert_not_called()


def test_lab_scan_denied_on_hard_blocked_path(audit_path):
    blocked = Path("C:/Windows/win.ini") if os.name == "nt" else Path("/etc/hostname")
    policy = make_policy(Path(blocked.anchor))
    approver = RecordingApprover(True)
    g = ActionGate(policy, ChainLog(audit_path), approve=approver)
    body = respond(g, request({"path": str(blocked), "target": "10.10.0.5"}))
    assert "hard-blocked" in body
    assert approver.calls == []


def test_lab_scan_declined_approval_never_runs(lab_dir, audit_path):
    approver = RecordingApprover(False)
    g = gate(lab_dir, audit_path, approver)
    with patch.object(actions_mod, "_lab_scan") as scanner:
        body = respond(g, request({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5"}))
    assert body == "denied: local operator declined approval"
    assert len(approver.calls) == 1
    scanner.assert_not_called()
    assert [(e["event"], e["approval"]) for e in events(audit_path)] == [("action_denied", "no")]


def test_lab_scan_no_approver_denies(lab_dir, audit_path):
    g = gate(lab_dir, audit_path, approver=None)
    body = respond(g, request({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5"}))
    assert body == "denied: local approval is unavailable"


def test_lab_scan_rejects_control_chars_in_target(lab_dir, audit_path):
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5\x1b[2J"}))
    assert body == "denied: target has control characters"


def test_lab_scan_toctou_swap_after_approval_is_blocked(lab_dir, audit_path, tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"secret")
    victim = lab_dir / "victim.bin"
    victim.write_bytes(b"benign")
    probe = lab_dir / "probe"
    try:
        probe.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this machine")
    probe.unlink()

    def swap():
        victim.unlink()
        victim.symlink_to(outside)

    g = gate(lab_dir, audit_path, RecordingApprover(True, side_effect=swap))
    body = respond(g, request({"path": str(victim), "target": "10.10.0.5"}))
    assert body == "error: path changed after approval"
    assert [e["event"] for e in events(audit_path)] == ["action_allowed", "action_failed"]


def _junction_or_skip(link: Path, target: Path) -> None:
    if os.name != "nt":
        pytest.skip("junctions are Windows only (symlink tests cover Linux)")
    import subprocess

    done = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False,
    )
    if done.returncode != 0:
        pytest.skip("could not create a junction")


def test_lab_scan_directory_skips_junction(lab_dir, audit_path, tmp_path):
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret", encoding="utf-8")
    _junction_or_skip(lab_dir / "jump", outside)
    g = gate(lab_dir, audit_path, RecordingApprover(True))
    body = respond(g, request({"path": str(lab_dir), "target": "10.10.0.5"}))
    assert body.startswith("ok: ")
    data = json.loads(body[4:])
    assert data["skipped"] >= 1
    assert all(s["name"] != "secret.txt" for s in data["samples"])


def test_lab_scan_toctou_junction_swap_after_approval_is_blocked(lab_dir, audit_path, tmp_path):
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "victim.bin").write_bytes(b"secret")
    sub = lab_dir / "sub_toctou"
    sub.mkdir()
    (sub / "victim.bin").write_bytes(b"benign")

    def swap():
        sub.rename(lab_dir / "sub_old")
        _junction_or_skip(sub, outside)

    g = gate(lab_dir, audit_path, RecordingApprover(True, side_effect=swap))
    body = respond(g, request({"path": str(sub / "victim.bin"), "target": "10.10.0.5"}))
    assert body == "error: path changed after approval"
    assert [e["event"] for e in events(audit_path)] == ["action_allowed", "action_failed"]


# ---------- end-to-end through hub ----------

def test_lab_scan_end_to_end_through_hub(tmp_path, lab_dir, audit_path):
    async def go():
        attacker_key = enroll_local(tmp_path, "node-att", "attacker")
        station_key = enroll_local(tmp_path, "node-sta", "station")
        hub = Hub(tmp_path, port=0)
        approver = RecordingApprover(True)
        g = ActionGate(make_policy(lab_dir), ChainLog(audit_path), approve=approver)
        inbox = []
        await hub.start()
        try:
            url = f"ws://127.0.0.1:{hub.port}"
            async with (
                Node("node-sta", station_key, url, hub_public=hub.public_key, actions=g),
                Node(
                    "node-att", attacker_key, url,
                    on_message=lambda e: inbox.append(e), hub_public=hub.public_key,
                ) as att,
            ):
                sent = await att.send(
                    "node-sta",
                    json.dumps({"path": str(lab_dir / "sample.bin"), "target": "10.10.0.5"}),
                    type="task", intent="action:lab_scan",
                )
                end = asyncio.get_running_loop().time() + 5.0
                while len(inbox) < 1:
                    assert asyncio.get_running_loop().time() < end
                    await asyncio.sleep(0.02)
                assert inbox[0].reply_to == sent.id
                assert inbox[0].type == "result" and inbox[0].intent == "action:lab_scan"
                assert inbox[0].body.startswith("ok: ")
                parsed = json.loads(inbox[0].body[4:])
                assert parsed["type"] == "ELF" and parsed["name"] == "sample.bin"
        finally:
            await hub.stop()
        assert verify_chain(audit_path)[0]

    run(go())
