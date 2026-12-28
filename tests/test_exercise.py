"""Tests for the loopback-only synthetic communication-integrity exercise."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbiter.cli import main as cli_main
from arbiter.exercise import (
    ExerciseConfig,
    list_exercise_cases,
    review_exercise_audit,
    run_exercise,
)


def test_exercise_cases_and_outcomes(tmp_path: Path) -> None:
    assert len(list_exercise_cases()) == 5
    ws = tmp_path / "exercise_ws"
    report = run_exercise(ws)
    assert report["loopback_only"] is True
    assert report["allow_actions"] is False
    assert report["audit_summary"]["chain_valid"] is True

    by_key = {(r["case_id"], r["subcase"]): r for r in report["results"]}
    assert by_key[("case-01-verified-provenance", "primary")]["outcome"] == "accepted"
    assert (
        by_key[("case-02-missing-context-uncertainty", "primary")]["outcome"]
        == "accepted_needs_clarification"
    )
    assert (
        by_key[("case-02-missing-context-uncertainty", "primary")]["provenance_verified"]
        is True
    )
    assert (
        by_key[("case-03-invalid-signature-tamper", "tampered_body")]["outcome"]
        == "rejected_bad_signature"
    )
    assert (
        by_key[("case-04-replay-and-stale-timestamp", "duplicate_id")]["outcome"]
        == "rejected_replay"
    )
    assert (
        by_key[("case-04-replay-and-stale-timestamp", "stale_timestamp")]["outcome"]
        == "rejected_stale_timestamp"
    )
    assert (
        by_key[("case-05-malformed-and-bounded-action", "malformed_schema")]["outcome"]
        == "rejected_malformed"
    )
    assert (
        by_key[("case-05-malformed-and-bounded-action", "unbounded_action")]["outcome"]
        == "rejected_bounded_policy"
    )

    assert (ws / "exercise-report.json").is_file()
    debrief = (ws / "exercise-debrief.md").read_text(encoding="utf-8")
    assert "not a production security assurance" in debrief
    assert "\u2014" not in debrief


def test_non_loopback_and_actions_refused(tmp_path: Path) -> None:
    for bad_host in ("192.0.2.10", "0.0.0.0"):
        with pytest.raises(ValueError):
            run_exercise(tmp_path / "bad_host", config=ExerciseConfig(host=bad_host))

    with pytest.raises(ValueError):
        run_exercise(tmp_path / "bad_actions", config=ExerciseConfig(allow_actions=True))


def test_audit_tamper_fails_closed(tmp_path: Path) -> None:
    ws = tmp_path / "tamper_ws"
    report = run_exercise(ws)
    log_path = Path(report["audit_log"])
    assert review_exercise_audit(log_path)["chain_valid"] is True

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 3
    lines[1] = lines[1].replace("accepted_needs_clarification", "accepted")
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    tampered = review_exercise_audit(log_path)
    assert tampered["chain_valid"] is False
    assert tampered["bad_line"] == 2


def test_exercise_cli_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["exercise", "--list"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 5

    ws = tmp_path / "cli_ws"
    assert cli_main(["exercise", "--run", "--workspace", str(ws)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["chain_valid"] is True

    assert cli_main(["exercise", "--audit-review", out["audit_log"]]) == 0
    assert json.loads(capsys.readouterr().out)["chain_valid"] is True

    with pytest.raises(SystemExit):
        cli_main(["exercise", "--run", "--workspace", str(ws), "--host", "0.0.0.0"])


def test_exercise_never_deletes_files_it_did_not_create(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "real_folder"
    (ws / "nested").mkdir(parents=True)
    (ws / "nested" / "keep.txt").write_text("keep", encoding="utf-8")
    # The same name as an exercise output must not make the folder eligible.
    (ws / "audit.jsonl").write_text("real log\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="did not create"):
        cli_main(["exercise", "--run", "--workspace", str(ws)])
    assert (ws / "nested" / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (ws / "audit.jsonl").read_text(encoding="utf-8") == "real log\n"


def test_exercise_rerun_resets_only_its_own_files(tmp_path: Path) -> None:
    ws = tmp_path / "exercise_ws"
    first = run_exercise(ws)
    (ws / "notes.txt").write_text("instructor notes", encoding="utf-8")
    second = run_exercise(ws)
    assert (ws / "notes.txt").read_text(encoding="utf-8") == "instructor notes"
    assert second["audit_summary"]["chain_valid"] is True
    assert len(second["results"]) == len(first["results"])
    log_lines = Path(second["audit_log"]).read_text(encoding="utf-8").splitlines()
    assert len(log_lines) == len(second["results"])
