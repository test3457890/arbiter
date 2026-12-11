"""One fixed local action protected by the recipient's policy."""

from arbiter.log.chain import ChainLog
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import STATUS_PROBE, Envelope


def _probe_status() -> str:
    return "ready"


class StatusProbe:
    def __init__(self, policy: PolicyEngine, audit: ChainLog):
        self.policy = policy
        self.audit = audit

    def respond(self, request: Envelope, recipient: str, sender_role: object) -> str:
        if request.to != recipient:
            decision = Decision(False, "status probe requires a direct recipient")
        elif not isinstance(sender_role, str) or not sender_role:
            decision = Decision(False, "missing authenticated sender role")
        else:
            decision = self.policy.check(sender_role, STATUS_PROBE)
            if decision.allowed and decision.needs_approval:
                decision = Decision(False, "status probe cannot prompt for approval")

        if decision.allowed:
            return _probe_status()

        self.audit.append({
            "event": "action_denied", "action": STATUS_PROBE, "id": request.id,
            "from": request.from_, "to": recipient, "session": request.session,
            "reason": decision.reason,
        })
        return f"denied: {decision.reason}"
