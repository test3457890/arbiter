"""Append-only JSONL log where each line holds the hash of the line before it.

Detects: edited lines, deleted or reordered middle lines.
Does NOT detect: a deleted tail or a full rewrite, unless the latest hash is kept
somewhere else (Phase 3 backups).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from arbiter.log.redact import redact_obj
from arbiter.protocol import canonical, now_rfc3339

GENESIS = "0" * 64


def _record_hash(rec: dict[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


class ChainLog:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._prev, self._seq = self._tail()

    def _tail(self) -> tuple[str, int]:
        if not self.path.exists():
            return GENESIS, 0
        last = None
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last = line
        if last is None:
            return GENESIS, 0
        rec = json.loads(last)
        return rec["hash"], int(rec["seq"])

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "seq": self._seq + 1,
            "ts": now_rfc3339(),
            "prev": self._prev,
            "event": redact_obj(event),
        }
        rec["hash"] = _record_hash(rec)
        line = json.dumps(rec, sort_keys=True, ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._prev, self._seq = rec["hash"], rec["seq"]
        return rec

    @property
    def last_hash(self) -> str:
        return self._prev


def verify_chain(path: str | Path) -> tuple[bool, int | None, str]:
    """Return (ok, bad_line_number, reason). Line numbers start at 1."""
    prev, seq = GENESIS, 0
    p = Path(path)
    if not p.exists():
        return False, None, "log file not found"
    with open(p, encoding="utf-8") as f:
        for n, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                return False, n, "not valid JSON"
            if rec.get("prev") != prev:
                return False, n, "prev hash does not match the line before"
            if rec.get("seq") != seq + 1:
                return False, n, "sequence number gap"
            if rec.get("hash") != _record_hash(rec):
                return False, n, "line content was changed"
            prev, seq = rec["hash"], rec["seq"]
    return True, None, f"ok, {seq} lines"
