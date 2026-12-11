"""Model adapter stubs. Phases 4 and 5. No API keys in the repo, ever.

Keys come from env vars or the OS keychain when these are built. Any adapter that sends
data off the machine (cloud models) must be listed in README as doing so.
"""

from __future__ import annotations

from arbiter.agents.base import AgentAdapter
from arbiter.protocol import Envelope


class _NotBuilt(AgentAdapter):
    phase = "later"

    async def handle(self, env: Envelope, context: str) -> str:
        raise NotImplementedError(f"{self.name} adapter is {self.phase}")


class ClaudeAdapter(_NotBuilt):
    name, phase = "claude", "Phase 5 (sends data off the machine)"


class OpenAIAdapter(_NotBuilt):
    name, phase = "openai", "Phase 5 (sends data off the machine)"


class GeminiAdapter(_NotBuilt):
    name, phase = "gemini", "Phase 5 (sends data off the machine)"


class OllamaAdapter(_NotBuilt):
    """Local model via Ollama HTTP API (localhost). Router, summarizer, second reviewer.
    Never a gate: it cannot approve actions or override policy."""

    name, phase = "ollama", "Phase 4 (local only)"
