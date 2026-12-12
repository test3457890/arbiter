"""Real local actions, gated on the receiving node by its own policy and a human prompt.

A request is `type: task` with `intent: action:NAME`, sent directly to one node.
Its body is a small JSON object holding only the fields that action accepts. The
body is checked against a strict model. It is never read as prose.

Checks on the receiving node, first failure wins:
  1. not a direct request
  2. request id already seen here (duplicate delivery)
  3. request older or newer than MAX_AGE_S (queued too long)
  4. no authenticated sender role from the hub
  5. action has no handler on this node
  6. arguments are not valid JSON for that action
  7. arguments fail the handler's own checks (for example a relative path)
  8. local policy check (allowlist, hard blocks, role, window, read_roots)
  9. path is protected on this node (keys, data folder, config)
 10. local approval, if the local risk needs it, then the policy check again
 11. run

The risk used is the one in this node's actions.yaml. The `risk` field the sender
puts on the envelope is ignored. Every outcome is written to the hash-chained
audit log before the reply is sent. Each entry records the local operator's answer
in "approval": "yes", "no", "not asked" or "error". Output is redacted and cut to fit one
message.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbiter.client.status_probe import APPROVAL_ERROR, NOT_ASKED
from arbiter.log.chain import ChainLog
from arbiter.log.redact import redact
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import MAX_BODY, Envelope, parse_ts

MAX_AGE_S = 300
EXCERPT_BYTES = 1200
DIAG_TIMEOUT_S = 10
SEEN_IDS_KEPT = 10_000

# Fixed read-only diagnostics. The request names one of these. Nothing else can run.
DIAGNOSTICS: dict[str, tuple[str, ...]] = {
    "ipconfig": ("ipconfig", "/all"),
    "wlan": ("netsh", "wlan", "show", "interfaces"),
    "ip_addr": ("ip", "a"),
}

CommandRunner = Callable[[Sequence[str], float], Awaitable[str]]


class ActionError(Exception):
    """An action could not be prepared or run. str(exc) is safe to send back."""


@dataclass
class Prepared:
    action: str
    what_happens: str
    touches: list[str]
    run: Callable[[], Awaitable[str]]
    paths: list[str] = field(default_factory=list)
    target: str | None = None
    audit_detail: dict[str, str] = field(default_factory=dict)


Approver = Callable[[Envelope, Decision, Prepared], Awaitable[bool]]


# ---------- argument models ----------

class ReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=512)


class DiagArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["ipconfig", "wlan", "ip_addr"]


# ---------- helpers ----------

def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _inside(child: Path, parent: Path) -> bool:
    c, p = os.path.normcase(str(child)), os.path.normcase(str(parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _fit(text: str) -> str:
    text = redact(text)
    return text if len(text) <= MAX_BODY else text[: MAX_BODY - 3] + "..."


def _read_excerpt(approved: Path) -> str:
    current = approved.resolve(strict=True)
    if not _same_path(current, approved):
        raise ActionError("path changed after approval")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(current, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ActionError("not a regular file")
        data = os.read(fd, EXCERPT_BYTES)
    finally:
        os.close(fd)
    return data.decode("utf-8", errors="replace")


async def run_command(argv: Sequence[str], timeout: float) -> str:
    """Run a fixed argv with no shell. Output is stdout and stderr together."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError as exc:
        raise ActionError("diagnostic is not available on this machine") from exc
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ActionError("diagnostic timed out") from exc
    return out.decode("utf-8", errors="replace")


# ---------- handlers ----------

def _prepare_read_file(args: ReadFileArgs, requester: str, run_cmd: CommandRunner) -> Prepared:
    text = args.path
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ActionError("path has control characters")
    if text.replace("\\", "/").startswith("//"):
        # UNC and \\?\ paths: resolving one could open a network connection.
        raise ActionError("network and device paths are not allowed")
    if os.name != "nt" and "\\" in text:
        raise ActionError("backslash in path is not allowed")
    raw = Path(text)
    if not raw.is_absolute():
        raise ActionError("path must be absolute")
    if os.name == "nt" and ":" in text[len(raw.drive):]:
        raise ActionError("alternate data streams are not allowed")
    resolved = raw.resolve(strict=False)  # follows links, so a link cannot leave read_roots
    return Prepared(
        action="read_file",
        what_happens=f"Send the first {EXCERPT_BYTES} bytes of {resolved} to {requester}",
        touches=[str(resolved)],
        paths=[args.path, str(resolved)],
        run=lambda: asyncio.to_thread(_read_excerpt, resolved),
        audit_detail={"path": str(resolved)},
    )


def _prepare_diag(args: DiagArgs, requester: str, run_cmd: CommandRunner) -> Prepared:
    argv = DIAGNOSTICS[args.name]
    return Prepared(
        action="run_readonly_diag",
        what_happens=f"Run '{' '.join(argv)}' and send the output to {requester}",
        touches=[],
        run=lambda: run_cmd(argv, DIAG_TIMEOUT_S),
        audit_detail={"diagnostic": args.name},
    )


@dataclass(frozen=True)
class _Handler:
    model: type[BaseModel]
    prepare: Callable[..., Prepared]
    # Enforce read_roots here too, so an actions.yaml without needs_path cannot widen reads.
    needs_read_roots: bool = False


HANDLERS: dict[str, _Handler] = {
    "read_file": _Handler(ReadFileArgs, _prepare_read_file, needs_read_roots=True),
    "run_readonly_diag": _Handler(DiagArgs, _prepare_diag),
}


# ---------- gate ----------

class ActionGate:
    def __init__(
        self,
        policy: PolicyEngine,
        audit: ChainLog,
        *,
        approve: Approver | None = None,
        protected_paths: Iterable[str | Path] = (),
        run_cmd: CommandRunner = run_command,
        max_age_s: float = MAX_AGE_S,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.policy = policy
        self.audit = audit
        self._approve = approve
        # Keep each protected path both as given (absolute) and resolved, so a protected
        # file that is itself a link also protects the file it points to.
        self._protected: list[Path] = []
        for p in protected_paths:
            given = Path(os.path.abspath(p))
            self._protected += [given, given.resolve(strict=False)]
        self._run_cmd = run_cmd
        self._max_age_s = max_age_s
        self._now = now
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._approval_lock = asyncio.Lock()

    def _record(
        self, event: str, request: Envelope, recipient: str, *,
        approval: str = NOT_ASKED, **extra: str,
    ) -> None:
        self.audit.append({
            "event": event, "action": request.action_name, "id": request.id,
            "from": request.from_, "to": recipient, "session": request.session,
            "approval": approval, **extra,
        })

    def _deny(
        self, request: Envelope, recipient: str, reason: str, *, approval: str = NOT_ASKED,
    ) -> str:
        self._record("action_denied", request, recipient, approval=approval, reason=reason)
        return f"denied: {reason}"

    def _remember(self, request_id: str) -> bool:
        """Return False if this id was already handled here."""
        if request_id in self._seen:
            return False
        self._seen[request_id] = None
        while len(self._seen) > SEEN_IDS_KEPT:
            self._seen.popitem(last=False)
        return True

    def _check(self, role: str, prepared: Prepared) -> Decision:
        return self.policy.check(
            role, prepared.action, target=prepared.target, paths=prepared.paths,
        )

    async def respond(self, request: Envelope, recipient: str, sender_role: object) -> str:
        if request.to != recipient:
            return self._deny(request, recipient, "action request requires a direct recipient")
        if not self._remember(request.id):
            return self._deny(request, recipient, "duplicate request")
        age = abs((self._now() - parse_ts(request.ts)).total_seconds())
        if age > self._max_age_s:
            return self._deny(request, recipient, "request is too old")
        if not isinstance(sender_role, str) or not sender_role:
            return self._deny(request, recipient, "missing authenticated sender role")

        name = request.action_name
        handler = HANDLERS.get(name)
        if handler is None:
            return self._deny(request, recipient, f"action '{name}' is not available on this node")
        try:
            data = json.loads(request.body or "{}")
            if not isinstance(data, dict):
                raise TypeError("arguments must be a JSON object")
            args = handler.model.model_validate(data)
            prepared = handler.prepare(args, request.from_, self._run_cmd)
        except (ValueError, TypeError, ValidationError):
            return self._deny(request, recipient, "malformed action arguments")
        except ActionError as exc:
            return self._deny(request, recipient, str(exc))
        except OSError as exc:  # for example a link loop while resolving
            return self._deny(request, recipient, f"path could not be resolved ({type(exc).__name__})")

        decision = self._check(sender_role, prepared)
        if not decision.allowed:
            return self._deny(request, recipient, decision.reason)
        if handler.needs_read_roots:
            if not prepared.paths:
                return self._deny(request, recipient, "action needs a path")
            for p in prepared.paths:
                if not self.policy.path_readable(p):
                    return self._deny(request, recipient, f"path '{p}' is outside read_roots")
        for p in prepared.paths:
            if any(_inside(Path(p).resolve(strict=False), q) for q in self._protected):
                return self._deny(request, recipient, "path is protected on this node")
        approval = NOT_ASKED
        if decision.needs_approval:
            decision, approval = await self._confirm(request, sender_role, prepared)
            if not decision.allowed:
                return self._deny(request, recipient, decision.reason, approval=approval)

        self._record(
            "action_allowed", request, recipient, approval=approval, **prepared.audit_detail,
        )
        try:
            output = await prepared.run()
        except ActionError as exc:
            self._record(
                "action_failed", request, recipient, approval=approval, reason=str(exc),
            )
            return f"error: {exc}"
        except OSError as exc:
            reason = f"could not complete action ({type(exc).__name__})"
            self._record("action_failed", request, recipient, approval=approval, reason=reason)
            return f"error: {reason}"
        return _fit("ok: " + output)

    async def _confirm(
        self, request: Envelope, role: str, prepared: Prepared,
    ) -> tuple[Decision, str]:
        if self._approve is None:
            return Decision(False, "local approval is unavailable"), NOT_ASKED
        async with self._approval_lock:
            # Recheck once the prompt is free and again after the answer (time window).
            decision = self._check(role, prepared)
            if not decision.allowed or not decision.needs_approval:
                return decision, NOT_ASKED
            try:
                answer = await self._approve(request, decision, prepared)
            except Exception:  # noqa: BLE001 - a broken prompt must still be audited, as a denial
                return Decision(False, "local approval prompt failed"), APPROVAL_ERROR
            if not answer:
                return Decision(False, "local operator declined approval"), "no"
            return self._check(role, prepared), "yes"
