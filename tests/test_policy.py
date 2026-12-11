from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from arbiter.client.approval import ask
from arbiter.policy.engine import PolicyEngine

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = yaml.safe_load((ROOT / "config/actions.example.yaml").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)

LAB_SCOPE = {
    "authorized_by": "Brett, test lab",
    "window": {"start": "2026-12-20T14:00:00Z", "end": "2026-12-20T18:00:00Z"},
    "lab_mode": True,
    "targets": [{"cidr": "10.10.0.0/24"}, {"host": "lab-victim-1"}],
    "roles": {
        "defender": ["read_file", "run_readonly_diag", "send_message"],
        "attacker": ["send_message", "lab_scan"],
    },
}


@pytest.fixture
def lab():
    return PolicyEngine(LAB_SCOPE, ACTIONS)


def test_default_example_scope_denies_everything():
    eng = PolicyEngine.from_files(ROOT / "config/scope.example.yaml",
                                  ROOT / "config/actions.example.yaml")
    for action in ACTIONS["actions"]:
        for role in ("defender", "attacker", "agent", ""):
            assert not eng.check(role, action, target="10.10.0.5", now=NOW).allowed


def test_empty_config_denies():
    assert not PolicyEngine(None, None).check("x", "send_message", now=NOW).allowed


def test_no_shell_action_in_default_allowlist():
    names = set(ACTIONS["actions"])
    assert not names & {"shell", "run_shell", "exec", "run_command", "powershell", "cmd"}
    assert all(a.get("category") != "shell" for a in ACTIONS["actions"].values())


def test_unknown_action_denied(lab):
    d = lab.check("attacker", "rm_rf", now=NOW)
    assert not d.allowed and "allowlist" in d.reason


def test_in_scope_scan_allowed_with_second_confirm(lab):
    d = lab.check("attacker", "lab_scan", target="10.10.0.7", now=NOW)
    assert d.allowed and d.needs_approval and d.needs_second_confirm


@pytest.mark.parametrize("target", ["8.8.8.8", "10.10.1.5", "10.0.0.0/8", "google.com", ""])
def test_out_of_scope_target_denied(lab, target):
    assert not lab.check("attacker", "lab_scan", target=target, now=NOW).allowed


def test_cidr_subrange_and_hostname(lab):
    assert lab.check("attacker", "lab_scan", target="10.10.0.0/28", now=NOW).allowed
    assert lab.check("attacker", "lab_scan", target="LAB-VICTIM-1", now=NOW).allowed


def test_role_not_allowed(lab):
    assert not lab.check("defender", "lab_scan", target="10.10.0.7", now=NOW).allowed


@pytest.mark.parametrize("hour", [13, 19])
def test_outside_window_denied(lab, hour):
    t = NOW.replace(hour=hour)
    assert not lab.check("attacker", "lab_scan", target="10.10.0.7", now=t).allowed


def test_offensive_needs_lab_mode():
    eng = PolicyEngine({**LAB_SCOPE, "lab_mode": False}, ACTIONS)
    d = eng.check("attacker", "lab_scan", target="10.10.0.7", now=NOW)
    assert not d.allowed and "lab_mode" in d.reason


def test_no_authorizer_denied():
    eng = PolicyEngine({**LAB_SCOPE, "authorized_by": "  "}, ACTIONS)
    assert not eng.check("defender", "send_message", now=NOW).allowed


@pytest.mark.parametrize("svc", ["Dnscache", "dnscache", "WlanSvc", "mpssvc", "WinDefend", "BFE"])
def test_hard_blocked_services(lab, svc):
    assert not lab.check("defender", "run_readonly_diag", services=[svc], now=NOW).allowed


@pytest.mark.parametrize("path", [
    r"C:\Windows\System32\drivers\etc\hosts",
    "c:/windows",
    r"C:\Users\brett\..\..\Windows\System32",
    "/etc/passwd",
    r"C:\Program Files\x\y.dll",
])
def test_hard_blocked_paths(lab, path):
    assert not lab.check("defender", "read_file", paths=[path], now=NOW).allowed


def test_similar_path_not_blocked(lab):
    assert lab.check("defender", "read_file", paths=[r"C:\WindowsApps\x.txt"], now=NOW).allowed
    assert lab.check("defender", "read_file", paths=[r"C:\Users\brett\notes.txt"], now=NOW).allowed


def test_hard_block_wins_over_everything(lab):
    # even an otherwise allowed role, action and window cannot touch a blocked service
    d = lab.check("defender", "read_file", services=["NlaSvc"], now=NOW)
    assert not d.allowed and "hard-blocked" in d.reason


def test_comms_needs_no_prompt(lab):
    d = lab.check("defender", "send_message", now=NOW)
    assert d.allowed and not d.needs_approval


def test_approval_prompt_flow(lab, capsys):
    d = lab.check("attacker", "lab_scan", target="10.10.0.7", now=NOW)
    answers = iter(["yes", "lab_scan"])
    assert ask("lab_scan", "scan 10.10.0.7", [], True, d, input_fn=lambda _: next(answers))
    answers = iter(["yes", "nope"])
    assert not ask("lab_scan", "scan", [], True, d, input_fn=lambda _: next(answers))
    denied = lab.check("attacker", "lab_scan", target="8.8.8.8", now=NOW)
    assert not ask("lab_scan", "scan", [], True, denied, input_fn=lambda _: "yes")
