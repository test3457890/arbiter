"""Review a Jarvis reference route locally without dispatching it."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

MAX_PLAN_BYTES = 8192
ROUTES = {
    "writing": ("jarvis", "writing", False),
    "accessibility": ("jarvis", "accessibility", False),
    "technical": ("tuki", "development", True),
    "updater": ("tuki", "updater", True),
    "finance": ("scrooge", "finance", True),
    "cap": ("cap_ai", "civil-air-patrol", True),
    "school": ("tuki", "erau-academics", True),
    "cyber-team": ("tuki", "cyber-team", True),
    "wellness": ("wellbeing", "wellbeing", True),
    "health": ("wellbeing", "wellbeing", True),
    "orchestration": ("tuki", "orchestration", True),
}
DESTINATIONS = {"local", "chatgpt", "claude", "gemini", "meta-ai", "antigravity", "other"}
PUBLIC_TOPICS = {"writing", "accessibility", "technical"}
FIELDS = {"kind", "topic", "assistant", "routes", "scope", "destination", "execution", "next_step"}


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate plan field.")
        result[key] = value
    return result


def review_file(path: Path) -> dict:
    """Read one explicitly selected small regular file, return only validated identifiers."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("Select a regular local plan file.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        after = path.lstat()
        if (not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(after.st_mode)
                or not os.path.samestat(before, opened) or not os.path.samestat(after, opened)):
            raise ValueError("Plan file changed during selection.")
        raw = stream.read(MAX_PLAN_BYTES + 1)
    if not 1 <= len(raw) <= MAX_PLAN_BYTES:
        raise ValueError("Reference plan size is invalid.")
    plan = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(plan, dict) or set(plan) != FIELDS:
        raise ValueError("Unexpected route plan fields.")
    if plan["kind"] != "reference-route-plan" or plan["execution"] != "none":
        raise ValueError("Only non-executable Jarvis route plans are accepted.")
    topic = plan["topic"]
    destination = plan["destination"]
    scope = plan["scope"]
    if not isinstance(topic, str) or topic not in ROUTES:
        raise ValueError("Unknown route topic.")
    if not isinstance(destination, str) or destination not in DESTINATIONS:
        raise ValueError("Unknown destination.")
    if not isinstance(scope, str) or len(scope) > 60 or any(ord(c) < 32 for c in scope):
        raise ValueError("Invalid scope.")
    assistant, route, needs_scope = ROUTES[topic]
    if plan["assistant"] != assistant or plan["routes"] != [route]:
        raise ValueError("Route or assistant does not match this topic.")
    if not isinstance(plan["next_step"], str) or len(plan["next_step"]) > 512:
        raise ValueError("Invalid advisory text.")
    if destination == "local" and needs_scope and not scope.strip():
        raise ValueError("Select the exact local scope in Jarvis first.")
    if destination != "local" and (topic not in PUBLIC_TOPICS or scope):
        raise ValueError("Protected or scoped routing cannot target an external assistant.")
    # Never repeat untrusted scope or advisory text. No model, network, store, log,
    # hub action, task assignment, approval or lookup is performed.
    return {
        "kind": "arbiter-reference-review",
        "topic": topic,
        "suggested_assistant": assistant,
        "reference_routes": [route],
        "scope_selected": bool(scope.strip()),
        "destination_label": destination,
        "execution": "none",
        "owner_review_required": True,
        "instruction": (
            "Verify the selected route at an independently approved reference revision. "
            "Use Jarvis for local retrieval; verify authorization before any handoff."
        ),
    }
