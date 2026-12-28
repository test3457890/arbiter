import json
import os

import pytest

from arbiter.cli import main
from arbiter.reference_plan import review_file


def _plan(**changes):
    return {
        "kind": "reference-route-plan", "topic": "cap", "assistant": "cap_ai",
        "routes": ["civil-air-patrol"], "scope": "synthetic scope",
        "destination": "local", "execution": "none",
        "next_step": "UNTRUSTED TEXT do not execute", **changes,
    }


def _write(tmp_path, plan):
    file = tmp_path / "plan.json"
    file.write_text(json.dumps(plan), encoding="utf-8")
    return file


def test_route_review_does_not_echo_scope_or_advice(tmp_path, capsys):
    file = _write(tmp_path, _plan())
    result = review_file(file)
    assert result["reference_routes"] == ["civil-air-patrol"]
    assert result["suggested_assistant"] == "cap_ai"
    assert result["owner_review_required"] is True
    assert result["execution"] == "none"
    assert main(["--data", str(tmp_path / "absent-hub"), "reference-plan", str(file)]) == 0
    output = capsys.readouterr().out
    assert "UNTRUSTED" not in output and "synthetic scope" not in output
    assert not (tmp_path / "absent-hub").exists()


@pytest.mark.parametrize("changes", [
    {"execution": "dispatch"}, {"destination": "meta-ai"},
    {"scope": ""}, {"scope": "line\nfeed"}, {"routes": ["finance"]},
    {"assistant": "jarvis"}, {"topic": "other"}, {"arbitrary_task": "run command"},
    {"next_step": {"command": "execute"}},
])
def test_rejects_wrong_or_protected_plan(tmp_path, changes):
    with pytest.raises(ValueError):
        review_file(_write(tmp_path, _plan(**changes)))


def test_generic_external_plan_is_review_only(tmp_path):
    result = review_file(_write(tmp_path, _plan(
        topic="technical", assistant="tuki", routes=["development"], scope="",
        destination="meta-ai",
    )))
    assert result["destination_label"] == "meta-ai"
    assert result["execution"] == "none"


def test_rejects_duplicate_and_oversized_fields(tmp_path):
    file = tmp_path / "plan.json"
    file.write_text('{"kind":"x","kind":"y"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        review_file(file)
    file.write_bytes(b"x" * 8193)
    with pytest.raises(ValueError, match="size"):
        review_file(file)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO only")
def test_rejects_fifo_without_opening(tmp_path):
    file = tmp_path / "pipe"
    os.mkfifo(file)
    with pytest.raises(ValueError, match="regular"):
        review_file(file)
