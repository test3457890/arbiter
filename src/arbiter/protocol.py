"""Message envelopes and hub frames with canonical JSON and Ed25519 signatures.

Client to hub: an Envelope signed by the sending node.
Hub to client: a frame addressed to one node and signed by the hub. Clients
verify with the pinned hub public key and check the recipient.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, field_validator

from arbiter import keys

NODE_ID_RE = r"^[a-z0-9][a-z0-9-]{0,62}$"
TO_RE = r"^([a-z0-9][a-z0-9-]{0,62}|role:[a-z0-9-]{1,32}|broadcast)$"
MAX_BODY = 1500
MAX_FRAME_BYTES = 64 * 1024
SIG_PREFIX = keys.SIG_PREFIX
STATUS_PROBE = "status_probe"
CONNECTION_CHECK = "check-connection"
ACTION_PREFIX = "action:"

MessageType = Literal[
    "chat", "task", "result", "status", "handshake", "approval_request", "approval", "error"
]
Risk = Literal["none", "low", "high"]
FrameKind = Literal["registered", "ack", "deliver", "error"]


def now_rfc3339() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("timestamp must include a timezone (use Z)")
    return dt.astimezone(UTC)


def _check_uuid(value: str) -> str:
    if str(uuid.UUID(value)) != value:
        raise ValueError("id must be a lowercase canonical UUID")
    return value


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=255)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=0)
    stored_at: str = Field(max_length=512)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    id: str
    ts: str
    from_: str = Field(alias="from", pattern=NODE_ID_RE)
    to: str = Field(pattern=TO_RE)
    session: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    type: MessageType
    intent: str = Field(default="", max_length=80)
    body: str = Field(default="", max_length=MAX_BODY)
    attachments: list[Attachment] = Field(default_factory=list, max_length=16)
    summary_ref: str | None = Field(default=None, max_length=256)
    reply_to: str | None = None
    requires_ai: bool = False
    risk: Risk = "none"
    sig: str = ""

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _check_uuid(v)

    @field_validator("reply_to")
    @classmethod
    def _reply_to(cls, v: str | None) -> str | None:
        return None if v is None else _check_uuid(v)

    @field_validator("ts")
    @classmethod
    def _ts(cls, v: str) -> str:
        parse_ts(v)
        return v

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, mode="json")

    def to_json(self) -> str:
        return self.model_dump_json(by_alias=True)

    @property
    def is_status_probe(self) -> bool:
        return self.type == "status" and self.intent == STATUS_PROBE

    @property
    def is_action_request(self) -> bool:
        """A request for a local action on the recipient: `task` with intent `action:NAME`."""
        return self.type == "task" and self.intent.startswith(ACTION_PREFIX)

    @property
    def action_name(self) -> str:
        return self.intent[len(ACTION_PREFIX):] if self.is_action_request else ""


def canonical(data: dict[str, Any]) -> bytes:
    """Stable bytes for signing: sorted keys, no spaces, UTF-8."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def envelope_bytes(env: Envelope) -> bytes:
    d = env.to_dict()
    d.pop("sig", None)
    return canonical(d)


def sign(env: Envelope, private_key: Ed25519PrivateKey) -> Envelope:
    return env.model_copy(update={"sig": keys.sign_bytes(private_key, envelope_bytes(env))})


def verify(env: Envelope, public_key: Ed25519PublicKey) -> bool:
    return keys.verify_bytes(public_key, envelope_bytes(env), env.sig)


def new_envelope(**fields: Any) -> Envelope:
    """Build an envelope with a fresh id and timestamp. Pass from_=..., to=..., etc."""
    fields.setdefault("id", str(uuid.uuid4()))
    fields.setdefault("ts", now_rfc3339())
    fields.setdefault("session", "default")
    fields.setdefault("type", "chat")
    return Envelope(**fields)


def parse(raw: str | bytes) -> Envelope:
    """Parse and validate. Raises pydantic.ValidationError on bad input."""
    return Envelope.model_validate_json(raw)


class FrameError(Exception):
    """A hub frame failed to parse or verify."""


def make_frame(
    kind: FrameKind,
    hub_private: Ed25519PrivateKey,
    *,
    node: str,
    ref: str | None = None,
    info: str = "",
    envelope: Envelope | None = None,
    sender_role: str | None = None,
) -> str:
    frame: dict[str, Any] = {
        "kind": kind,
        "node": node,
        "ref": ref,
        "info": info,
        "envelope": envelope.to_dict() if envelope else None,
    }
    if sender_role is not None:
        frame["sender_role"] = sender_role
    frame["hub_sig"] = keys.sign_bytes(hub_private, canonical(frame))
    return json.dumps(frame, ensure_ascii=False)


def open_frame(raw: str | bytes, hub_public: Ed25519PublicKey, node: str) -> dict[str, Any]:
    try:
        frame = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise FrameError("frame is not JSON") from exc
    if not isinstance(frame, dict) or "hub_sig" not in frame:
        raise FrameError("frame has no hub_sig")
    sig = frame.pop("hub_sig")
    if not keys.verify_bytes(hub_public, canonical(frame), sig):
        raise FrameError("bad hub signature")
    if frame.get("node") != node:
        raise FrameError("frame is for another node")
    return frame
