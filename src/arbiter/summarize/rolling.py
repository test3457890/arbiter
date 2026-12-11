"""Rolling session summary. Phase 3, not built.

Plan: keep a short summary per session, updated by code (and optionally the local
model in Phase 4). An agent gets summary + last N messages, never the full history.
"""

from __future__ import annotations


class RollingSummary:
    def __init__(self, session: str, keep_last: int = 10):
        self.session = session
        self.keep_last = keep_last

    def update(self, message_body: str) -> None:
        raise NotImplementedError("Phase 3")

    def context(self) -> str:
        raise NotImplementedError("Phase 3")
