"""Output compressor: hash the full text, keep head, tail and error lines.

The full output is stored elsewhere (hub attachment, Phase 3). The excerpt is what
goes into a message body, so it is redacted and capped to fit.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from arbiter.log.redact import redact

ERROR_RE = re.compile(
    r"(?i)\b(error|errors|fail|failed|failure|exception|traceback|denied|fatal|critical|"
    r"warn|warning)\b"
)


@dataclass(frozen=True)
class Compressed:
    sha256: str
    bytes: int
    lines: int
    excerpt: str
    truncated: bool


def _clip(line: str, max_line: int) -> str:
    return line if len(line) <= max_line else line[:max_line] + " ..."


def compress(
    text: str,
    head: int = 15,
    tail: int = 15,
    max_error_lines: int = 20,
    max_line: int = 300,
    max_chars: int = 1400,
) -> Compressed:
    raw = text.encode("utf-8", errors="replace")
    digest = hashlib.sha256(raw).hexdigest()
    lines = text.splitlines()
    n = len(lines)

    if n <= head + tail:
        kept = [_clip(x, max_line) for x in lines]
        truncated = False
    else:
        middle = lines[head : n - tail]
        errors: list[str] = []
        seen: set[str] = set()
        for x in middle:
            if ERROR_RE.search(x) and x not in seen:
                seen.add(x)
                errors.append(x)
                if len(errors) >= max_error_lines:
                    break
        omitted = len(middle) - len(errors)
        kept = [_clip(x, max_line) for x in lines[:head]]
        kept.append(f"... [{omitted} lines omitted, {len(errors)} error lines kept] ...")
        kept += [_clip(x, max_line) for x in errors]
        kept.append("... [tail] ...")
        kept += [_clip(x, max_line) for x in lines[n - tail :]]
        truncated = True

    excerpt = redact("\n".join(kept))
    if len(excerpt) > max_chars:
        excerpt = excerpt[: max_chars - 20] + "\n... [cut to fit]"
        truncated = True
    return Compressed(digest, len(raw), n, excerpt, truncated)
