"""Plain-English approval prompt shown on the machine that would change. Phase 2 wiring.

The policy engine decides if an action is even possible. This prompt is the human gate
on top. A hard-blocked or out-of-scope action never reaches this prompt.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator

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


def _confirmation_steps(
    action: str, decision: Decision,
) -> Iterator[tuple[str, Callable[[str], bool]]]:
    yield "Approve? type yes: ", _said_yes
    if decision.needs_second_confirm:
        yield f"Confirm again, type the action name ({action}): ", lambda answer: (
            answer.strip() == action
        )


def _said_yes(answer: str) -> bool:
    return answer.strip().lower() == "yes"


def confirm_yes(question: str) -> bool:
    try:
        return _said_yes(input(question))
    except (EOFError, KeyboardInterrupt):
        return False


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
    return all(
        accept(input_fn(question)) for question, accept in _confirmation_steps(action, decision)
    )


async def ask_async(
    action: str,
    what_happens: str,
    touches: list[str],
    undoable: bool,
    decision: Decision,
    input_fn: Callable[[str], Awaitable[str]],
) -> bool:
    """Use the same local prompt with input supplied by an asynchronous chat loop."""
    if not decision.allowed:
        return False
    if not decision.needs_approval:
        return True
    print(render_prompt(action, what_happens, touches, undoable, decision), flush=True)
    for question, accept in _confirmation_steps(action, decision):
        if not accept(await input_fn(question)):
            return False
    return True
