"""Wake-on-message: the agent costs nothing until a message that needs it arrives.

Wake rule: requires_ai is true AND type is chat or task. Replies go back as
type=result, requires_ai=false, so two agents can never wake each other in a loop.
"""

from __future__ import annotations

import ssl

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from arbiter.agents.base import AgentAdapter, load_rulebook
from arbiter.client.node import Node
from arbiter.protocol import MAX_BODY, Envelope

WAKE_TYPES = {"chat", "task"}


def should_wake(env: Envelope) -> bool:
    return env.requires_ai and env.type in WAKE_TYPES


class AgentRunner:
    def __init__(
        self, node_id: str, private_key: Ed25519PrivateKey, url: str, adapter: AgentAdapter, *,
        hub_public: Ed25519PublicKey,
        ssl_context: ssl.SSLContext | None = None,
    ):
        self.adapter = adapter
        self.node = Node(
            node_id, private_key, url, on_message=self._on_message, hub_public=hub_public,
            ssl_context=ssl_context,
        )
        self.rulebook = load_rulebook()
        self.wakes = 0
        self.skipped = 0

    async def start(self) -> None:
        await self.node.connect()

    async def stop(self) -> None:
        await self.node.close()

    async def _on_message(self, env: Envelope) -> None:
        if not should_wake(env):
            self.skipped += 1
            return
        self.wakes += 1
        try:
            reply = await self.adapter.handle(env, self.rulebook)
        # Adapters can raise arbitrary exceptions. Return a reply without exposing their details.
        except Exception as exc:  # noqa: BLE001
            reply = f"agent error: {type(exc).__name__}"
        await self.node.send(
            env.from_, reply[:MAX_BODY], type="result", intent="reply",
            session=env.session, reply_to=env.id, requires_ai=False,
        )
