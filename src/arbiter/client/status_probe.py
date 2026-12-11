"""One fixed local action protected by the recipient's policy."""

import asyncio
from collections.abc import Awaitable, Callable

from arbiter.log.chain import ChainLog
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import STATUS_PROBE, Envelope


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
        if request.to != recipient:
            decision = Decision(False, "status probe requires a direct recipient")
        elif not isinstance(sender_role, str) or not sender_role:
            decision = Decision(False, "missing authenticated sender role")
        else:
            decision = self.policy.check(sender_role, STATUS_PROBE)
            if decision.allowed and decision.needs_approval:
                decision = await self._confirm(request, sender_role)

        if decision.allowed:
            return _probe_status()

        self.audit.append({
            "event": "action_denied", "action": STATUS_PROBE, "id": request.id,
            "from": request.from_, "to": recipient, "session": request.session,
            "reason": decision.reason,
        })
        return f"denied: {decision.reason}"

    async def _confirm(self, request: Envelope, sender_role: str) -> Decision:
        if self._approve is None:
            return Decision(False, "local approval is unavailable")
        async with self._approval_lock:
            # Recheck the time window once the prompt is available and again after the answer.
            decision = self.policy.check(sender_role, STATUS_PROBE)
            if not decision.allowed or not decision.needs_approval:
                return decision
            if not await self._approve(request, decision):
                return Decision(False, "local operator declined approval")
            return self.policy.check(sender_role, STATUS_PROBE)
