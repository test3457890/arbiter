"""Opt-in One-Shot Air-Lock Transfer Channel.

Provides an isolated, single-use transfer gate for moving one artifact payload
between an allowlisted sender and receiver node. This module does NOT alter or
relax Arbiter's existing MAX_FRAME_BYTES, MAX_BODY, or message policy checks.

Security properties:
- Disabled by default (enabled=False); fails closed when disabled.
- Enforces explicit sender/receiver node allowlists and a strict byte cap.
- Always writes artifacts with a .quarantine suffix (never executed or
  auto-extracted) and verifies SHA-256 before promoting the file.
- Automatic gate closure ("drawbridge slams shut"): the instant SHA-256 ACK
  succeeds, or on any mismatch, size violation, unauthorized peer, or error,
  the gate permanently transitions to CLOSED and severs the transport.
- Logs airlock_opened, airlock_delivered / airlock_rejected, and
  airlock_gate_closed to Arbiter's hash-chained JSONL audit log.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from arbiter.log.chain import ChainLog
from arbiter.protocol import NODE_ID_RE

DEFAULT_MAX_BYTES = 25 * 1024 * 1024  # 25 MiB
QUARANTINE_SUFFIX = ".quarantine"
_CHUNK_SIZE = 64 * 1024
_NODE_ID_PATTERN = re.compile(NODE_ID_RE)
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")


class AirlockState(str, Enum):
    IDLE = "IDLE"
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class AirlockError(Exception):
    """Base error for air-lock transfer failures."""


class AirlockDisabledError(AirlockError):
    """Raised when the air-lock channel is disabled (default fail-closed state)."""


class AirlockClosedError(AirlockError):
    """Raised when attempting to use or reuse a closed air-lock gate or transport."""


class AirlockAuthError(AirlockError):
    """Raised when a sender or receiver node is not authorized for the air-lock."""


class AirlockSizeError(AirlockError):
    """Raised when a payload exceeds the configured byte cap or declared size."""


class AirlockIntegrityError(AirlockError):
    """Raised when the payload SHA-256 digest does not match metadata."""


class AirlockValidationError(AirlockError):
    """Raised when artifact metadata or target paths fail validation."""


def _validate_node_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not _NODE_ID_PATTERN.match(value):
        raise ValueError(f"{label} must be a valid node id matching {NODE_ID_RE}")
    return value


def _validate_safe_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename:
        raise ValueError("filename must be a non-empty string")
    if "/" in filename or "\\" in filename or "\x00" in filename or ".." in filename:
        raise ValueError("filename must be a plain basename without path separators or '..'")
    if not _SAFE_FILENAME_RE.match(filename):
        raise ValueError("filename contains disallowed characters or exceeds 200 chars")
    return filename


class AirlockConfig(BaseModel):
    """Configuration for the opt-in air-lock transfer channel."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    allowed_senders: list[str] = Field(default_factory=list)
    allowed_receivers: list[str] = Field(default_factory=list)
    max_bytes: int = Field(default=DEFAULT_MAX_BYTES, ge=1)
    quarantine_dir: Path = Field(default=Path("./quarantine"))
    audit_log_path: Path | None = None

    @field_validator("allowed_senders")
    @classmethod
    def _check_senders(cls, values: list[str]) -> list[str]:
        return [_validate_node_id(v, "allowed_sender") for v in values]

    @field_validator("allowed_receivers")
    @classmethod
    def _check_receivers(cls, values: list[str]) -> list[str]:
        return [_validate_node_id(v, "allowed_receiver") for v in values]

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AirlockConfig:
        if not data:
            return cls()
        section = data.get("airlock_transfer", data)
        if not isinstance(section, dict):
            raise TypeError("airlock_transfer section must be a mapping")
        return cls.model_validate(section)

    @classmethod
    def from_yaml(cls, path: str | Path) -> AirlockConfig:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        return cls.from_dict(raw)


class AirlockMetadata(BaseModel):
    """Metadata wrapping a single quarantined artifact payload."""

    model_config = ConfigDict(extra="forbid")

    filename: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)
    quarantined: Literal[True] = True

    @field_validator("filename")
    @classmethod
    def _check_filename(cls, value: str) -> str:
        return _validate_safe_filename(value)


@dataclass(frozen=True)
class AirlockPayload:
    """Single artifact payload with sender/receiver identities and metadata."""

    sender: str
    receiver: str
    metadata: AirlockMetadata
    data: bytes

    @classmethod
    def from_bytes(
        cls,
        *,
        sender: str,
        receiver: str,
        filename: str,
        data: bytes,
    ) -> AirlockPayload:
        digest = hashlib.sha256(data).hexdigest()
        meta = AirlockMetadata(
            filename=filename,
            sha256=digest,
            size_bytes=len(data),
            quarantined=True,
        )
        return cls(sender=sender, receiver=receiver, metadata=meta, data=data)


class AirlockReceipt(BaseModel):
    """Receipt returned after a successful one-shot transfer and gate closure."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    sender: str
    receiver: str
    filename: str
    quarantine_path: str
    sha256: str
    size_bytes: int
    quarantined: Literal[True] = True
    ack: Literal["verified"] = "verified"
    gate_state: Literal["CLOSED"] = "CLOSED"


@runtime_checkable
class AirlockTransport(Protocol):
    """Minimal transport interface severed immediately when the gate closes."""

    @property
    def is_closed(self) -> bool: ...

    def close(self) -> None: ...


class MemoryAirlockTransport:
    """In-memory single-session transport for local transfers and testing."""

    def __init__(self) -> None:
        self._closed = False
        self.acks: list[dict[str, Any]] = []
        self.frames: list[bytes] = []

    @property
    def is_closed(self) -> bool:
        return self._closed

    def send_frame(self, frame: bytes) -> None:
        if self._closed:
            raise AirlockClosedError("transport is closed; refusing frame")
        self.frames.append(frame)

    def send_ack(self, ack: dict[str, Any]) -> None:
        if self._closed:
            raise AirlockClosedError("transport is closed; cannot send ACK")
        self.acks.append(ack)

    def close(self) -> None:
        self._closed = True


class AirlockGate:
    """One-shot air-lock session gate with automatic drawbridge closure."""

    def __init__(
        self,
        config: AirlockConfig,
        *,
        audit_log: ChainLog | None = None,
        transport: Any | None = None,
        session_id: str | None = None,
    ) -> None:
        self.config = config
        self.session_id = session_id or str(uuid.uuid4())
        self._transport = transport
        self._state = AirlockState.IDLE
        self._closed_logged = False
        self._sender: str | None = None
        self._receiver: str | None = None
        self._transport_closed = False

        if audit_log is not None:
            self._audit_log: ChainLog | None = audit_log
        elif config.audit_log_path is not None:
            self._audit_log = ChainLog(config.audit_log_path)
        else:
            self._audit_log = None

    @property
    def state(self) -> AirlockState:
        return self._state

    @property
    def transport(self) -> Any | None:
        return self._transport

    @property
    def transport_closed(self) -> bool:
        if self._transport is not None and hasattr(self._transport, "is_closed"):
            return bool(self._transport.is_closed)
        return self._transport_closed

    def _log(self, event: dict[str, Any]) -> None:
        if self._audit_log is not None:
            self._audit_log.append(event)

    def _sever_transport(self) -> bool:
        if self._transport is None:
            self._transport_closed = True
            return True
        try:
            close_fn = getattr(self._transport, "close", None)
            if callable(close_fn):
                close_fn()
        finally:
            self._transport_closed = True
        return self.transport_closed

    def _close_gate(self, reason: str) -> None:
        transport_severed = self._sever_transport()
        self._state = AirlockState.CLOSED
        if not self._closed_logged:
            self._closed_logged = True
            self._log(
                {
                    "event": "airlock_gate_closed",
                    "session_id": self.session_id,
                    "sender": self._sender,
                    "receiver": self._receiver,
                    "reason": reason,
                    "transport_closed": transport_severed,
                }
            )

    def close(self, reason: str = "manual_close") -> None:
        """Immediately close the gate and sever the transport."""
        self._close_gate(reason)

    def open(self, *, sender: str, receiver: str) -> str:
        """Open the one-shot gate for an authorized sender/receiver pair."""
        if self._state == AirlockState.CLOSED:
            raise AirlockClosedError("airlock gate is permanently closed")
        if self._state == AirlockState.OPEN:
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": sender,
                    "receiver": receiver,
                    "reason": "gate_already_open",
                }
            )
            self._close_gate("rejected:gate_already_open")
            raise AirlockClosedError("airlock gate already open; closing immediately")

        self._sender = sender
        self._receiver = receiver

        if not self.config.enabled:
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": sender,
                    "receiver": receiver,
                    "reason": "airlock_disabled",
                }
            )
            self._close_gate("rejected:airlock_disabled")
            raise AirlockDisabledError("airlock transfer channel is disabled")

        if not _NODE_ID_PATTERN.match(sender) or sender not in self.config.allowed_senders:
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": sender,
                    "receiver": receiver,
                    "reason": "unauthorized_sender",
                }
            )
            self._close_gate("rejected:unauthorized_sender")
            raise AirlockAuthError(f"unauthorized airlock sender: {sender!r}")

        if not _NODE_ID_PATTERN.match(receiver) or receiver not in self.config.allowed_receivers:
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": sender,
                    "receiver": receiver,
                    "reason": "unauthorized_receiver",
                }
            )
            self._close_gate("rejected:unauthorized_receiver")
            raise AirlockAuthError(f"unauthorized airlock receiver: {receiver!r}")

        self._state = AirlockState.OPEN
        self._log(
            {
                "event": "airlock_opened",
                "session_id": self.session_id,
                "sender": sender,
                "receiver": receiver,
                "max_bytes": self.config.max_bytes,
            }
        )
        return self.session_id

    def receive(self, payload: AirlockPayload) -> AirlockReceipt:
        """Receive, verify, and quarantine a single payload, then slam the gate shut."""
        if self._state == AirlockState.CLOSED:
            raise AirlockClosedError(
                "airlock gate is permanently closed; subsequent frame rejected"
            )
        if self._state != AirlockState.OPEN:
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": payload.sender,
                    "receiver": payload.receiver,
                    "filename": payload.metadata.filename,
                    "reason": "gate_not_open",
                }
            )
            self._close_gate("rejected:gate_not_open")
            raise AirlockClosedError("airlock gate is not open")

        part_path: Path | None = None
        final_path: Path | None = None
        close_reason = "error:unexpected"
        filename = payload.metadata.filename

        try:
            if (
                payload.sender != self._sender
                or payload.receiver != self._receiver
                or payload.sender not in self.config.allowed_senders
                or payload.receiver not in self.config.allowed_receivers
            ):
                raise AirlockAuthError("payload peer does not match authorized session")

            if payload.metadata.quarantined is not True:
                raise AirlockValidationError("payload metadata must enforce quarantined=True")

            _validate_safe_filename(filename)

            if payload.metadata.size_bytes > self.config.max_bytes:
                raise AirlockSizeError(
                    f"declared size {payload.metadata.size_bytes} exceeds cap "
                    f"{self.config.max_bytes}"
                )
            if len(payload.data) > self.config.max_bytes:
                raise AirlockSizeError(
                    f"payload size {len(payload.data)} exceeds cap {self.config.max_bytes}"
                )
            if len(payload.data) != payload.metadata.size_bytes:
                raise AirlockSizeError(
                    f"payload size {len(payload.data)} does not match declared "
                    f"size_bytes {payload.metadata.size_bytes}"
                )

            qdir = Path(self.config.quarantine_dir)
            qdir.mkdir(parents=True, exist_ok=True)
            qdir_resolved = qdir.resolve()

            dest_name = (
                filename
                if filename.endswith(QUARANTINE_SUFFIX)
                else f"{filename}{QUARANTINE_SUFFIX}"
            )
            candidate = qdir / dest_name
            if candidate.is_symlink():
                raise AirlockValidationError("refusing to overwrite symlink in quarantine dir")
            if candidate.resolve().parent != qdir_resolved:
                raise AirlockValidationError("destination escapes quarantine directory")

            part_path = qdir / f".{self.session_id}.{dest_name}.part"
            if part_path.is_symlink():
                raise AirlockValidationError("refusing symlink partial file")

            hasher = hashlib.sha256()
            written = 0
            data_view = memoryview(payload.data)
            with open(part_path, "wb") as f:
                for offset in range(0, len(data_view), _CHUNK_SIZE):
                    chunk = data_view[offset : offset + _CHUNK_SIZE]
                    written += len(chunk)
                    if written > self.config.max_bytes:
                        raise AirlockSizeError("streamed payload exceeded max_bytes")
                    hasher.update(chunk)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())

            digest = hasher.hexdigest()
            if not hmac.compare_digest(digest, payload.metadata.sha256):
                raise AirlockIntegrityError(
                    f"sha256 mismatch: expected {payload.metadata.sha256}, got {digest}"
                )

            os.replace(part_path, candidate)
            part_path = None
            final_path = candidate

            if os.name != "nt":
                os.chmod(final_path, 0o600)

            ack_payload = {
                "type": "airlock_ack",
                "session_id": self.session_id,
                "filename": dest_name,
                "sha256": digest,
                "size_bytes": written,
                "quarantined": True,
                "status": "verified",
            }
            if self._transport is not None and hasattr(self._transport, "send_ack"):
                self._transport.send_ack(ack_payload)

            self._log(
                {
                    "event": "airlock_delivered",
                    "session_id": self.session_id,
                    "sender": payload.sender,
                    "receiver": payload.receiver,
                    "filename": dest_name,
                    "quarantine_path": str(final_path),
                    "sha256": digest,
                    "size_bytes": written,
                    "quarantined": True,
                }
            )
            close_reason = "verified_ack_complete"
            return AirlockReceipt(
                session_id=self.session_id,
                sender=payload.sender,
                receiver=payload.receiver,
                filename=dest_name,
                quarantine_path=str(final_path),
                sha256=digest,
                size_bytes=written,
                quarantined=True,
                ack="verified",
                gate_state="CLOSED",
            )
        except AirlockError as exc:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": payload.sender,
                    "receiver": payload.receiver,
                    "filename": filename,
                    "reason": str(exc),
                }
            )
            close_reason = f"rejected:{type(exc).__name__}"
            raise
        except Exception as exc:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            self._log(
                {
                    "event": "airlock_rejected",
                    "session_id": self.session_id,
                    "sender": payload.sender,
                    "receiver": payload.receiver,
                    "filename": filename,
                    "reason": f"internal_error:{type(exc).__name__}",
                }
            )
            close_reason = f"error:{type(exc).__name__}"
            raise AirlockError(f"airlock transfer failed: {exc}") from exc
        finally:
            self._close_gate(close_reason)


class AirlockTransfer:
    """High-level one-shot air-lock transfer runner bound to a single AirlockGate."""

    def __init__(
        self,
        config: AirlockConfig,
        *,
        audit_log: ChainLog | None = None,
        transport: Any | None = None,
        session_id: str | None = None,
    ) -> None:
        self.transport = transport if transport is not None else MemoryAirlockTransport()
        self.gate = AirlockGate(
            config,
            audit_log=audit_log,
            transport=self.transport,
            session_id=session_id,
        )

    def execute(self, payload: AirlockPayload) -> AirlockReceipt:
        """Open the gate, transfer one payload, and immediately close the gate."""
        self.gate.open(sender=payload.sender, receiver=payload.receiver)
        return self.gate.receive(payload)
