"""Agent adapter interface. Every model (cloud or local) plugs in behind this."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from arbiter.protocol import Envelope

RULEBOOK = Path(__file__).resolve().parents[3] / "config" / "rulebook.md"


def load_rulebook() -> str:
    """The shared rules every agent gets. Empty string if the file is missing."""
    try:
        return RULEBOOK.read_text(encoding="utf-8")
    except OSError:
        return ""


class AgentAdapter(ABC):
    name = "base"

    @abstractmethod
    async def handle(self, env: Envelope, context: str) -> str:
        """Return a short reply (under 1500 chars). `context` = rulebook + summary."""


class EchoStubAgent(AgentAdapter):
    """No model. Proves wake-on-message works without spending tokens."""

    name = "echo-stub"

    async def handle(self, env: Envelope, context: str) -> str:
        return f"[stub agent] woke for {env.id[:8]} from {env.from_}: {env.body[:200]}"
