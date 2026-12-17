"""Policy-gated, paced Opensky desktop automation adapter for Arbiter.

Turns a compact, bounded list of named UI steps into a locally reviewed and
reaction-time-paced desktop action. Designed so Opensky speeds up repetitive GUI
work (such as Wondershare Filmora or GNS3) without ever outrunning human oversight.

Safety invariants:
- Target application must match an explicit local allowlist (default: Filmora, GNS3).
- Sensitive system/security windows (UAC, terminals, password managers, Defender) are
  always hard-blocked.
- Dangerous OS hotkeys (win+r, alt+f4, ctrl+alt+del, etc.) are always hard-blocked.
- Dry-run preview mode is ON by default (`dry_run: true`).
- Live execution enforces a minimum pacing delay between steps (`min_step_delay_ms >= 250`)
  and checks Arbiter's `KILL` file before every single step.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_ALLOWED_APPS: frozenset[str] = frozenset({
    "wondershare filmora",
    "filmora",
    "adobe premiere pro",
    "premiere pro",
    "davinci resolve",
    "openshot",
    "kdenlive",
    "gns3",
})

BLOCKED_WINDOW_KEYWORDS: tuple[str, ...] = (
    "powershell",
    "command prompt",
    "cmd.exe",
    "terminal",
    "user account control",
    "windows security",
    "defender",
    "registry editor",
    "regedit",
    "task manager",
    "credential",
    "password",
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "authenticator",
    "wallet",
)

BLOCKED_HOTKEYS: frozenset[str] = frozenset({
    "win+r",
    "win+x",
    "win+l",
    "alt+f4",
    "ctrl+alt+del",
    "ctrl+alt+delete",
    "ctrl+shift+esc",
})

MAX_STEPS_PER_REQUEST = 10
MIN_STEP_DELAY_MS = 250
DEFAULT_STEP_DELAY_MS = 500
MAX_STEP_DELAY_MS = 10_000
_HOTKEY_RE = re.compile(r"^[a-z0-9]+(\+[a-z0-9]+){0,3}$")


class OpenskyError(Exception):
    """Safe-to-report error from the Opensky adapter."""


class OpenskyStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["focus_window", "click_target", "send_hotkey", "type_text", "capture_state"]
    target: str = Field(default="", max_length=160)
    value: str = Field(default="", max_length=200)

    @field_validator("target", "value")
    @classmethod
    def _no_control_chars(cls, v: str) -> str:
        if any(ord(c) < 32 for c in v):
            raise ValueError("control characters are not allowed in Opensky step fields")
        return v.strip()


class OpenskyActionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: str = Field(min_length=1, max_length=80)
    steps: list[OpenskyStep] = Field(min_length=1, max_length=MAX_STEPS_PER_REQUEST)
    dry_run: bool = True
    step_delay_ms: int = Field(default=DEFAULT_STEP_DELAY_MS, ge=MIN_STEP_DELAY_MS, le=MAX_STEP_DELAY_MS)


StepExecutor = Callable[[str, OpenskyStep], Awaitable[str]]


def _normalize_hotkey(combo: str) -> str:
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    return "+".join(parts)


def validate_opensky_request(
    args: OpenskyActionArgs,
    *,
    allowed_apps: Iterable[str] = DEFAULT_ALLOWED_APPS,
) -> None:
    """Validate app allowlist, blocked window names, and blocked hotkeys."""
    app_norm = args.app.strip().lower()
    allowed_set = {a.strip().lower() for a in allowed_apps if a.strip()}
    if any(kw in app_norm for kw in BLOCKED_WINDOW_KEYWORDS):
        raise OpenskyError(f"target app '{args.app}' is hard-blocked")
    if app_norm not in allowed_set:
        raise OpenskyError(f"target app '{args.app}' is not in the Opensky allowlist")

    for idx, step in enumerate(args.steps, start=1):
        target_low = step.target.lower()
        if any(kw in target_low for kw in BLOCKED_WINDOW_KEYWORDS):
            raise OpenskyError(f"step {idx}: target '{step.target}' is hard-blocked")
        if step.op == "send_hotkey":
            hk = _normalize_hotkey(step.value)
            if not hk or not _HOTKEY_RE.fullmatch(hk):
                raise OpenskyError(f"step {idx}: invalid hotkey '{step.value}'")
            if hk in BLOCKED_HOTKEYS:
                raise OpenskyError(f"step {idx}: hotkey '{hk}' is hard-blocked")
        elif step.op == "click_target" and not step.target:
            raise OpenskyError(f"step {idx}: click_target requires a named UI target")
        elif step.op == "type_text" and not step.value:
            raise OpenskyError(f"step {idx}: type_text requires non-empty value")


async def default_opensky_executor(app: str, step: OpenskyStep) -> str:
    """Invoke a locally installed `opensky` CLI binary for one bounded UI step.

    Never fakes execution: if `opensky` is not installed on PATH, raises OpenskyError
    so the caller knows to install Opensky or use `dry_run: true` for preview.
    """
    exe = shutil.which("opensky")
    if not exe:
        raise OpenskyError(
            "opensky executable not found on PATH; install Opensky or use dry_run=true to preview"
        )
    payload = json.dumps({"app": app, "op": step.op, "target": step.target, "value": step.value})
    proc = await asyncio.create_subprocess_exec(
        exe,
        "step",
        "--json",
        payload,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
    except TimeoutError:
        proc.kill()
        raise OpenskyError(f"opensky step '{step.op}' timed out") from None
    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()[:160]
        raise OpenskyError(f"opensky step '{step.op}' failed: {err or f'exit {proc.returncode}'}")
    return stdout.decode("utf-8", errors="replace").strip() or f"executed {step.op}"


async def execute_opensky_plan(
    args: OpenskyActionArgs,
    *,
    allowed_apps: Iterable[str] = DEFAULT_ALLOWED_APPS,
    kill_file: Path | None = None,
    executor: StepExecutor = default_opensky_executor,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict[str, object]:
    """Execute or dry-run a validated Opensky plan with kill-switch checks and pacing."""
    validate_opensky_request(args, allowed_apps=allowed_apps)

    if kill_file is not None and kill_file.exists():
        raise OpenskyError("KILL switch is active; refusing Opensky execution")

    if args.dry_run:
        return {
            "mode": "dry_run",
            "app": args.app,
            "step_delay_ms": args.step_delay_ms,
            "steps": [
                {"index": i, "op": s.op, "target": s.target, "value": s.value, "status": "preview"}
                for i, s in enumerate(args.steps, start=1)
            ],
        }

    results: list[dict[str, object]] = []
    for idx, step in enumerate(args.steps, start=1):
        if kill_file is not None and kill_file.exists():
            return {
                "mode": "live",
                "app": args.app,
                "halted": True,
                "reason": "KILL switch activated mid-run",
                "completed_steps": len(results),
                "results": results,
            }
        out = await executor(args.app, step)
        results.append({"index": idx, "op": step.op, "target": step.target, "output": out})
        if idx < len(args.steps):
            await sleep_fn(args.step_delay_ms / 1000.0)

    return {
        "mode": "live",
        "app": args.app,
        "halted": False,
        "completed_steps": len(results),
        "results": results,
    }
