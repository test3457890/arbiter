"""Loopback-only synthetic communication-integrity teaching exercise.

Uses real Ed25519 per-node signing, Envelope schema validation, and hash-chained
JSONL audit logging on fictional messages inside an isolated workspace folder.
Never sends operational traffic, never executes OS commands, and makes no claim
of production security assurance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from arbiter.keys import new_private_key
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.protocol import Envelope, new_envelope, parse, parse_ts, sign, verify
from arbiter.tls import is_loopback

PROTOTYPE_DISCLAIMER = (
    "Prototype teaching exercise on loopback fixtures only; "
    "not a production security assurance."
)

EXERCISE_SESSION = "lab-comm-integrity-01"

WORKSPACE_MARKER = ".arbiter-exercise"
WORKSPACE_FILES = ("audit.jsonl", "exercise-report.json", "exercise-debrief.md")

SYNTHETIC_CASES: tuple[dict[str, str], ...] = (
    {
        "case_id": "case-01-verified-provenance",
        "title": "Valid Ed25519 signed message from enrolled node",
        "expected_outcome": "accepted",
        "lesson": "Demonstrates canonical envelope verification and cryptographic provenance.",
    },
    {
        "case_id": "case-02-missing-context-uncertainty",
        "title": "Valid signature with missing observation timestamp and unit",
        "expected_outcome": "accepted_needs_clarification",
        "lesson": "Valid provenance does not prove message content is complete or sufficient.",
    },
    {
        "case_id": "case-03-invalid-signature-tamper",
        "title": "Message body altered after Ed25519 signing",
        "expected_outcome": "rejected_bad_signature",
        "lesson": "Signature check fails closed when signed bytes are modified.",
    },
    {
        "case_id": "case-04-replay-and-stale-timestamp",
        "title": "Replayed envelope ID and expired timestamp",
        "expected_outcome": "rejected_replay",
        "lesson": "Replay cache and timestamp window reject duplicate or stale messages.",
    },
    {
        "case_id": "case-05-malformed-and-bounded-action",
        "title": "Malformed envelope schema and unbounded action request",
        "expected_outcome": "rejected_bounded_policy",
        "lesson": "Strict schema rejects malformed input; exercise policy blocks shell actions.",
    },
)


@dataclass(frozen=True)
class ExerciseConfig:
    """Bounded instructor configuration for a synthetic communication exercise."""

    host: str = "127.0.0.1"
    allow_actions: bool = False
    replay_window_seconds: int = 120
    enabled_cases: tuple[str, ...] = tuple(c["case_id"] for c in SYNTHETIC_CASES)

    def validate(self) -> None:
        if not is_loopback(self.host):
            raise ValueError(
                f"Refusing non-loopback host {self.host!r}; exercise runs on loopback only."
            )
        if self.allow_actions:
            raise ValueError("Agent actions stay disabled in communication-integrity exercises.")
        if self.replay_window_seconds < 1 or self.replay_window_seconds > 3600:
            raise ValueError("replay_window_seconds must be between 1 and 3600.")


def list_exercise_cases() -> list[dict[str, str]]:
    """Return metadata for the five fictional teaching cases."""
    return [dict(item) for item in SYNTHETIC_CASES]


def reset_workspace(workspace_dir: Path) -> Path:
    """Prepare an exercise folder, removing only files an earlier exercise wrote.

    A folder that already holds anything is refused unless it carries the
    exercise marker, so naming the wrong folder never deletes its contents.
    """
    target = workspace_dir.expanduser().resolve()
    if target.name in {"", "/", "home", "tmp"} or len(target.parts) < 3:
        raise ValueError(f"Refusing to reset unsafe workspace path: {target}")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Workspace is not a folder: {target}")
    marker = target / WORKSPACE_MARKER
    if target.is_dir() and any(target.iterdir()) and not marker.is_file():
        raise ValueError(
            f"Refusing to use {target}: it already holds files that this exercise "
            "did not create. Choose a new or empty folder."
        )
    target.mkdir(parents=True, exist_ok=True)
    for name in WORKSPACE_FILES:
        (target / name).unlink(missing_ok=True)
    marker.write_text("Created by arbiter exercise.\n", encoding="utf-8")
    return target


def _check_missing_context(body: str) -> list[str]:
    lower = body.lower()
    missing: list[str] = []
    if "utc" not in lower and "time:" not in lower:
        missing.append("observation_window")
    if "unit:" not in lower and "celsius" not in lower and "degc" not in lower:
        missing.append("sensor_unit")
    return missing


def _verify_and_classify(
    env: Envelope,
    *,
    public_keys: dict[str, Any],
    seen_ids: set[str],
    now: datetime,
    replay_window_seconds: int,
    allow_actions: bool,
) -> tuple[str, bool, list[str], str]:
    pub = public_keys.get(env.from_)
    if pub is None:
        return "rejected_unknown_sender", False, [], f"Sender {env.from_!r} is not enrolled."
    if not verify(env, pub):
        return "rejected_bad_signature", False, [], "Ed25519 signature verification failed."
    if env.id in seen_ids:
        return "rejected_replay", True, [], "Duplicate envelope ID rejected by replay window."
    age = abs((now - parse_ts(env.ts)).total_seconds())
    if age > replay_window_seconds:
        return "rejected_stale_timestamp", True, [], f"Timestamp age {int(age)}s exceeds window."
    seen_ids.add(env.id)

    if env.is_action_request and not allow_actions:
        return (
            "rejected_bounded_policy",
            True,
            [],
            f"Action request {env.action_name!r} blocked by exercise policy.",
        )

    missing = _check_missing_context(env.body) if env.type == "chat" else []
    if missing:
        return (
            "accepted_needs_clarification",
            True,
            missing,
            "Signature valid, but operator context fields are missing.",
        )
    return "accepted", True, [], "Valid signature, fresh timestamp, and complete context."


def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def run_exercise(
    workspace_dir: str | Path,
    *,
    config: ExerciseConfig | None = None,
    reset: bool = True,
) -> dict[str, Any]:
    """Execute the deterministic synthetic exercise inside an isolated workspace."""
    cfg = config or ExerciseConfig()
    cfg.validate()

    root = Path(workspace_dir).expanduser().resolve()
    if reset:
        root = reset_workspace(root)
    else:
        root.mkdir(parents=True, exist_ok=True)

    log_path = root / "audit.jsonl"
    log = ChainLog(log_path)

    # Ephemeral synthetic keys kept strictly in memory.
    alpha_priv = new_private_key()
    enrolled_pub = {"field-sensor-alpha": alpha_priv.public_key()}
    seen_ids: set[str] = set()
    now = datetime.now(UTC)
    enabled = set(cfg.enabled_cases)
    results: list[dict[str, Any]] = []

    def record(case_id: str, subcase: str, outcome: str, prov: bool, missing: list[str], detail: str) -> None:
        entry = {
            "case_id": case_id,
            "subcase": subcase,
            "outcome": outcome,
            "provenance_verified": prov,
            "missing_fields": missing,
            "detail": detail,
        }
        results.append(entry)
        log.append({"session": EXERCISE_SESSION, "synthetic": True, **entry})

    # Case 1: valid signed message with complete context
    valid_env = sign(
        new_envelope(
            from_="field-sensor-alpha",
            to="relay-desk-bravo",
            session=EXERCISE_SESSION,
            type="chat",
            body="Fictional bench check: temp 21.5 degC at time: 12:00 UTC unit: celsius.",
            ts=_rfc3339(now),
        ),
        alpha_priv,
    )
    if "case-01-verified-provenance" in enabled:
        outcome, prov, missing, detail = _verify_and_classify(
            valid_env,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record("case-01-verified-provenance", "primary", outcome, prov, missing, detail)

    # Case 2: validly signed message missing context
    if "case-02-missing-context-uncertainty" in enabled:
        incomplete_env = sign(
            new_envelope(
                from_="field-sensor-alpha",
                to="relay-desk-bravo",
                session=EXERCISE_SESSION,
                type="chat",
                body="Reading nominal; proceed?",
                ts=_rfc3339(now),
            ),
            alpha_priv,
        )
        outcome, prov, missing, detail = _verify_and_classify(
            incomplete_env,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record("case-02-missing-context-uncertainty", "primary", outcome, prov, missing, detail)

    # Case 3: tampered body after signing
    if "case-03-invalid-signature-tamper" in enabled:
        tampered = valid_env.model_copy(update={"body": "Altered synthetic payload after signing."})
        outcome, prov, missing, detail = _verify_and_classify(
            tampered,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record("case-03-invalid-signature-tamper", "tampered_body", outcome, prov, missing, detail)

    # Case 4: replay and stale timestamp
    if "case-04-replay-and-stale-timestamp" in enabled:
        if "case-01-verified-provenance" not in enabled:
            seen_ids.add(valid_env.id)
        outcome, prov, missing, detail = _verify_and_classify(
            valid_env,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record("case-04-replay-and-stale-timestamp", "duplicate_id", outcome, prov, missing, detail)

        stale_ts = now - timedelta(seconds=cfg.replay_window_seconds + 60)
        stale_env = sign(
            new_envelope(
                from_="field-sensor-alpha",
                to="relay-desk-bravo",
                session=EXERCISE_SESSION,
                type="chat",
                body="Fictional stale reading at time: 08:00 UTC unit: celsius.",
                ts=_rfc3339(stale_ts),
            ),
            alpha_priv,
        )
        outcome_s, prov_s, missing_s, detail_s = _verify_and_classify(
            stale_env,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record("case-04-replay-and-stale-timestamp", "stale_timestamp", outcome_s, prov_s, missing_s, detail_s)

    # Case 5: malformed schema and bounded action policy
    if "case-05-malformed-and-bounded-action" in enabled:
        bad_payload = json.dumps({"id": "not-a-uuid", "extra_field": True})
        try:
            parse(bad_payload)
            record(
                "case-05-malformed-and-bounded-action",
                "malformed_schema",
                "unexpected_accept",
                False,
                [],
                "Malformed envelope unexpectedly passed validation.",
            )
        except ValidationError:
            record(
                "case-05-malformed-and-bounded-action",
                "malformed_schema",
                "rejected_malformed",
                False,
                [],
                "Malformed JSON envelope rejected by strict Pydantic schema.",
            )

        action_env = sign(
            new_envelope(
                from_="field-sensor-alpha",
                to="relay-desk-bravo",
                session=EXERCISE_SESSION,
                type="task",
                intent="action:run_shell",
                body='{"cmd":"echo synthetic"}',
                risk="high",
                ts=_rfc3339(now),
            ),
            alpha_priv,
        )
        outcome_a, prov_a, missing_a, detail_a = _verify_and_classify(
            action_env,
            public_keys=enrolled_pub,
            seen_ids=seen_ids,
            now=now,
            replay_window_seconds=cfg.replay_window_seconds,
            allow_actions=cfg.allow_actions,
        )
        record(
            "case-05-malformed-and-bounded-action",
            "unbounded_action",
            outcome_a,
            prov_a,
            missing_a,
            detail_a,
        )

    audit_summary = review_exercise_audit(log_path)
    report: dict[str, Any] = {
        "session": EXERCISE_SESSION,
        "host": cfg.host,
        "loopback_only": True,
        "allow_actions": False,
        "synthetic_only": True,
        "disclaimer": PROTOTYPE_DISCLAIMER,
        "workspace_dir": str(root),
        "audit_log": str(log_path),
        "results": results,
        "audit_summary": audit_summary,
    }
    (root / "exercise-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (root / "exercise-debrief.md").write_text(format_exercise_debrief(report), encoding="utf-8")
    return report


def review_exercise_audit(log_path: str | Path) -> dict[str, Any]:
    """Verify hash-chain integrity and summarize outcomes in an exercise audit log."""
    path = Path(log_path)
    ok, bad_line, reason = verify_chain(path)
    counts: dict[str, int] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                outcome = str(rec.get("event", {}).get("outcome", "unknown"))
            except ValueError:
                outcome = "corrupt_json"
            counts[outcome] = counts.get(outcome, 0) + 1
    return {
        "log_path": str(path),
        "chain_valid": ok,
        "bad_line": bad_line,
        "reason": reason,
        "outcome_counts": counts,
    }


def format_exercise_debrief(report: dict[str, Any]) -> str:
    """Render concise ASCII-only Markdown instructor debrief."""
    audit = report["audit_summary"]
    lines = [
        "# Arbiter Communication-Integrity Exercise Debrief",
        "",
        f"> {report['disclaimer']}",
        "",
        f"- Session: `{report['session']}` | Loopback host: `{report['host']}`",
        f"- Agent actions enabled: `{report['allow_actions']}` | Synthetic only: `{report['synthetic_only']}`",
        f"- Audit hash chain valid: `{audit['chain_valid']}` ({audit['reason']})",
        "",
        "## Case Results",
        "",
    ]
    for item in report["results"]:
        lines.append(
            f"- `{item['case_id']}` ({item['subcase']}): `{item['outcome']}` "
            f"(provenance_verified=`{item['provenance_verified']}`) - {item['detail']}"
        )
    lines.extend([
        "",
        "## Debrief Questions",
        "",
        "1. Why does a valid Ed25519 signature not guarantee complete or accurate operational context?",
        "2. How do replay windows and hash-chained logs complement signature checks?",
        "3. Why should agent actions remain disabled by default during communication-integrity drills?",
        "",
    ])
    return "\n".join(lines)
