"""Plain-English approval prompt shown on the machine that would change. Phase 2 wiring.

The policy engine decides if an action is even possible. This prompt is the human gate
on top. A hard-blocked or out-of-scope action never reaches this prompt.
"""

from __future__ import annotations

from collections.abc import Callable

from arbiter.policy.engine import Decision


def render_prompt(
    action: str,
    what_happens: str,
    touches: list[str],
    undoable: bool,
    decision: Decision,
) -> str:
    lines = [
        f"ACTION REQUEST: {action}",
        f"What will happen: {what_happens}",
        "Touches: " + (", ".join(touches) if touches else "nothing on disk or services"),
        "Can it be undone: " + ("yes" if undoable else "NO"),
        f"Policy: {decision.reason}",
    ]
    if decision.needs_second_confirm:
        lines.append("HIGH RISK: you will be asked twice.")
    return "\n".join(lines)


def ask(
    action: str,
    what_happens: str,
    touches: list[str],
    undoable: bool,
    decision: Decision,
    input_fn: Callable[[str], str] = input,
) -> bool:
    if not decision.allowed:
        return False
    if not decision.needs_approval:
        return True
    print(render_prompt(action, what_happens, touches, undoable, decision))
    if input_fn("Approve? type yes: ").strip().lower() != "yes":
        return False
    if decision.needs_second_confirm:
        return input_fn(f"Confirm again, type the action name ({action}): ").strip() == action
    return True
