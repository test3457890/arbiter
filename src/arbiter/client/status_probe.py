"""One fixed local action protected by the recipient's policy.

Every request is written to the audit log, allowed or denied. Each entry records the
local operator's answer in "approval": "yes", "no", "not asked" (no prompt was shown,
because the request was denied first or policy did not need approval), or "error" (the
prompt itself failed, and the request was denied).
"""

import asyncio
from collections.abc import Awaitable, Callable

from arbiter.log.chain import ChainLog
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import STATUS_PROBE, Envelope

NOT_ASKED = "not asked"
APPROVAL_ERROR = "error"


def _probe_status() -> str:
    return "ready"


class StatusProbe:
    def __init__(
        self, policy: PolicyEngine, audit: ChainLog, *,
        approve: Callable[[Envelope, Decision], Awaitable[bool]] | None = None,
    ):
        self.policy = policy
        self.audit = audit
        self._approve = approve
        self._approval_lock = asyncio.Lock()

    async def respond(self, request: Envelope, recipient: str, sender_role: object) -> str:
        approval = NOT_ASKED
        if request.to != recipient:
            decision = Decision(False, "status probe requires a direct recipient")
        elif not isinstance(sender_role, str) or not sender_role:
            decision = Decision(False, "missing authenticated sender role")
        else:
            decision = self.policy.check(sender_role, STATUS_PROBE)
            if decision.allowed and decision.needs_approval:
                decision, approval = await self._confirm(request, sender_role)

        entry = {
            "event": "action_allowed" if decision.allowed else "action_denied",
            "action": STATUS_PROBE, "id": request.id,
            "from": request.from_, "to": recipient, "session": request.session,
            "approval": approval,
        }
        if not decision.allowed:
            entry["reason"] = decision.reason
        # The audit entry is written before any reply leaves this node.
        self.audit.append(entry)
        if decision.allowed:
            return _probe_status()
        return f"denied: {decision.reason}"

    async def _confirm(self, request: Envelope, sender_role: str) -> tuple[Decision, str]:
        if self._approve is None:
            return Decision(False, "local approval is unavailable"), NOT_ASKED
        async with self._approval_lock:
            # Recheck the time window once the prompt is available and again after the answer.
            decision = self.policy.check(sender_role, STATUS_PROBE)
            if not decision.allowed or not decision.needs_approval:
                return decision, NOT_ASKED
            try:
                answer = await self._approve(request, decision)
            except Exception:  # noqa: BLE001 - a broken prompt must still be audited, as a denial
                return Decision(False, "local approval prompt failed"), APPROVAL_ERROR
            if not answer:
                return Decision(False, "local operator declined approval"), "no"
            return self.policy.check(sender_role, STATUS_PROBE), "yes"
