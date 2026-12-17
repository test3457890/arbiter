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
import hashlib
import json
import math
import os
import stat
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbiter.client.opensky import (
    OpenskyActionArgs,
    OpenskyError,
    execute_opensky_plan,
    validate_opensky_request,
)
from arbiter.client.status_probe import APPROVAL_ERROR, NOT_ASKED
from arbiter.log.chain import ChainLog
from arbiter.log.redact import redact
from arbiter.policy.engine import Decision, PolicyEngine
from arbiter.protocol import MAX_BODY, Envelope, parse_ts

MAX_AGE_S = 300
EXCERPT_BYTES = 1200
DIAG_TIMEOUT_S = 10
SEEN_IDS_KEPT = 10_000
LAB_SCAN_MAX_READ_BYTES = 2 * 1024 * 1024
LAB_SCAN_MAX_FILES = 100
LAB_SCAN_MAX_DEPTH = 4
LAB_SCAN_CHUNK_BYTES = 65_536
LAB_SCAN_SAMPLE_LIMIT = 5

_MAGIC_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x7fELF", "ELF"),
    (b"MZ", "PE/MZ"),
    (b"%PDF-", "PDF"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"\xff\xd8\xff", "JPEG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"PK\x03\x04", "ZIP"),
    (b"PK\x05\x06", "ZIP"),
    (b"\x1f\x8b", "GZIP"),
    (b"\xca\xfe\xba\xbe", "Mach-O"),
    (b"\xcf\xfa\xed\xfe", "Mach-O"),
    (b"\xce\xfa\xed\xfe", "Mach-O"),
    (b"\xfe\xed\xfa\xcf", "Mach-O"),
    (b"\xfe\xed\xfa\xce", "Mach-O"),
    (b"SQLite format 3\x00", "SQLite"),
    (b"#!", "script"),
)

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


class LabScanArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=512)
    target: str | None = Field(default=None, min_length=1, max_length=255)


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


def _validate_path(text: str) -> Path:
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
    return raw.resolve(strict=False)  # follows links, so a link cannot leave read_roots


def _detect_file_type(header: bytes, size: int) -> str:
    if size == 0 and not header:
        return "empty"
    for sig, label in _MAGIC_SIGNATURES:
        if header.startswith(sig):
            return label
    if b"\x00" not in header:
        try:
            header.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            pass
    return "binary"


def _shannon_entropy(counts: Sequence[int], total: int) -> float:
    if total <= 0:
        return 0.0
    entropy = -sum((c / total) * math.log2(c / total) for c in counts if c)
    return round(entropy, 3)


def _inspect_file(path: Path) -> dict[str, object]:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ActionError("not a regular file")
        hasher = hashlib.sha256()
        counts = [0] * 256
        header = b""
        total_read = 0
        remaining = LAB_SCAN_MAX_READ_BYTES
        while remaining > 0:
            chunk = os.read(fd, min(LAB_SCAN_CHUNK_BYTES, remaining))
            if not chunk:
                break
            if len(header) < 16:
                header += chunk[: 16 - len(header)]
            hasher.update(chunk)
            for b in chunk:
                counts[b] += 1
            total_read += len(chunk)
            remaining -= len(chunk)
        truncated = st.st_size > total_read
    finally:
        os.close(fd)
    return {
        "kind": "file",
        "name": path.name,
        "size": st.st_size,
        "sha256": hasher.hexdigest(),
        "type": _detect_file_type(header, st.st_size),
        "magic": header[:8].hex(),
        "entropy": _shannon_entropy(counts, total_read),
        "truncated": truncated,
    }


def _lab_scan(
    approved: Path, is_forbidden: Callable[[Path], bool] = lambda _: False,
) -> str:
    current = approved.resolve(strict=True)
    if not _same_path(current, approved):
        raise ActionError("path changed after approval")
    if is_forbidden(current):
        raise ActionError("path is protected on this node")
    if not current.is_dir():
        info = _inspect_file(current)
        return json.dumps(info, separators=(",", ":"), sort_keys=True)

    files_scanned = 0
    dirs_visited = 0
    total_bytes = 0
    skipped = 0
    capped = False
    types: dict[str, int] = {}
    max_entropy = 0.0
    samples: list[dict[str, object]] = []
    queue: deque[tuple[Path, int]] = deque([(current, 0)])

    while queue:
        folder, depth = queue.popleft()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            skipped += 1
            continue
        for entry in entries:
            child = Path(entry.path)
            is_junction = getattr(entry, "is_junction", None)
            if entry.is_symlink() or (callable(is_junction) and is_junction()):
                skipped += 1
                continue
            try:
                resolved_child = child.resolve(strict=False)
            except OSError:
                skipped += 1
                continue
            if not _inside(resolved_child, current) or is_forbidden(child) or is_forbidden(resolved_child):
                skipped += 1
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth + 1 <= LAB_SCAN_MAX_DEPTH:
                    dirs_visited += 1
                    queue.append((child, depth + 1))
                else:
                    capped = True
            elif entry.is_file(follow_symlinks=False):
                if files_scanned >= LAB_SCAN_MAX_FILES:
                    capped = True
                    continue
                try:
                    info = _inspect_file(child)
                except (ActionError, OSError):
                    skipped += 1
                    continue
                files_scanned += 1
                total_bytes += int(info["size"])
                ftype = str(info["type"])
                types[ftype] = types.get(ftype, 0) + 1
                max_entropy = max(max_entropy, float(info["entropy"]))
                if len(samples) < LAB_SCAN_SAMPLE_LIMIT:
                    samples.append({
                        "name": entry.name,
                        "size": info["size"],
                        "type": ftype,
                        "entropy": info["entropy"],
                        "sha256": str(info["sha256"])[:16],
                    })
            else:
                skipped += 1

    summary = {
        "kind": "dir",
        "name": current.name or str(current),
        "files": files_scanned,
        "dirs": dirs_visited,
        "total_bytes": total_bytes,
        "types": types,
        "max_entropy": round(max_entropy, 3),
        "skipped": skipped,
        "capped": capped,
        "samples": samples,
    }
    return json.dumps(summary, separators=(",", ":"), sort_keys=True)


# ---------- handlers ----------

def _prepare_read_file(
    args: ReadFileArgs, requester: str, run_cmd: CommandRunner,
    is_forbidden: Callable[[Path], bool] = lambda _: False,
) -> Prepared:
    resolved = _validate_path(args.path)
    return Prepared(
        action="read_file",
        what_happens=f"Send the first {EXCERPT_BYTES} bytes of {resolved} to {requester}",
        touches=[str(resolved)],
        paths=[args.path, str(resolved)],
        run=lambda: asyncio.to_thread(_read_excerpt, resolved),
        audit_detail={"path": str(resolved)},
    )


def _prepare_diag(
    args: DiagArgs, requester: str, run_cmd: CommandRunner,
    is_forbidden: Callable[[Path], bool] = lambda _: False,
) -> Prepared:
    argv = DIAGNOSTICS[args.name]
    return Prepared(
        action="run_readonly_diag",
        what_happens=f"Run '{' '.join(argv)}' and send the output to {requester}",
        touches=[],
        run=lambda: run_cmd(argv, DIAG_TIMEOUT_S),
        audit_detail={"diagnostic": args.name},
    )


def _prepare_lab_scan(
    args: LabScanArgs, requester: str, run_cmd: CommandRunner,
    is_forbidden: Callable[[Path], bool] = lambda _: False,
) -> Prepared:
    resolved = _validate_path(args.path)
    if args.target is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in args.target):
        raise ActionError("target has control characters")
    audit_detail = {"path": str(resolved)}
    what = f"Inspect (read-only) {resolved} and send a summary to {requester}"
    if args.target is not None:
        audit_detail["target"] = args.target
        what = f"Inspect (read-only) {resolved} (target {args.target}) and send a summary to {requester}"
    return Prepared(
        action="lab_scan",
        what_happens=what,
        touches=[str(resolved)],
        paths=[args.path, str(resolved)],
        target=args.target,
        run=lambda: asyncio.to_thread(_lab_scan, resolved, is_forbidden),
        audit_detail=audit_detail,
    )


def _prepare_opensky_action(
    args: OpenskyActionArgs, requester: str, run_cmd: CommandRunner,
    is_forbidden: Callable[[Path], bool] = lambda _: False,
) -> Prepared:
    try:
        validate_opensky_request(args)
    except OpenskyError as exc:
        raise ActionError(str(exc)) from exc
    mode = "dry-run preview" if args.dry_run else "live paced execution"
    ops_preview = ", ".join(s.op for s in args.steps)

    async def _run() -> str:
        try:
            res = await execute_opensky_plan(args)
        except OpenskyError as exc:
            raise ActionError(str(exc)) from exc
        return json.dumps(res, sort_keys=True)

    return Prepared(
        action="opensky_action",
        what_happens=(
            f"Run Opensky ({mode}) on '{args.app}' with {len(args.steps)} step(s) "
            f"[{ops_preview}] for {requester}"
        ),
        touches=[args.app],
        run=_run,
        audit_detail={
            "app": args.app,
            "mode": "dry_run" if args.dry_run else "live",
            "steps": str(len(args.steps)),
        },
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
    "lab_scan": _Handler(LabScanArgs, _prepare_lab_scan, needs_read_roots=True),
    "opensky_action": _Handler(OpenskyActionArgs, _prepare_opensky_action),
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

    def _is_path_forbidden(self, path: Path) -> bool:
        resolved = path.resolve(strict=False)
        if self.policy.path_blocked(str(path)) or self.policy.path_blocked(str(resolved)):
            return True
        return any(_inside(resolved, q) for q in self._protected)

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
            prepared = handler.prepare(
                args, request.from_, self._run_cmd, self._is_path_forbidden,
            )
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
