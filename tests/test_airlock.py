import hashlib
import json
import socket
from pathlib import Path

import pytest
from pydantic import ValidationError

from arbiter.airlock import (
    DEFAULT_MAX_BYTES,
    QUARANTINE_SUFFIX,
    AirlockAuthError,
    AirlockClosedError,
    AirlockConfig,
    AirlockDisabledError,
    AirlockGate,
    AirlockIntegrityError,
    AirlockMetadata,
    AirlockPayload,
    AirlockSizeError,
    AirlockState,
    AirlockTransfer,
    MemoryAirlockTransport,
)
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.protocol import MAX_BODY, MAX_FRAME_BYTES


def _read_events(log_path: Path) -> list[dict]:
    lines = [line for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line)["event"] for line in lines]


def _make_config(
    tmp_path: Path,
    *,
    enabled: bool = True,
    max_bytes: int = DEFAULT_MAX_BYTES,
    allowed_senders: list[str] | None = None,
    allowed_receivers: list[str] | None = None,
) -> AirlockConfig:
    return AirlockConfig(
        enabled=enabled,
        allowed_senders=allowed_senders if allowed_senders is not None else ["node-alpha"],
        allowed_receivers=allowed_receivers if allowed_receivers is not None else ["node-bravo"],
        max_bytes=max_bytes,
        quarantine_dir=tmp_path / "quarantine",
        audit_log_path=tmp_path / "airlock.log.jsonl",
    )


def test_existing_arbiter_limits_untouched():
    assert MAX_FRAME_BYTES == 64 * 1024
    assert MAX_BODY == 1500


def test_disabled_by_default_and_example_yaml():
    cfg = AirlockConfig()
    assert cfg.enabled is False
    assert cfg.max_bytes == 25 * 1024 * 1024

    example_path = Path(__file__).resolve().parent.parent / "config" / "airlock.example.yaml"
    loaded = AirlockConfig.from_yaml(example_path)
    assert loaded.enabled is False
    assert loaded.max_bytes == 25 * 1024 * 1024
    assert loaded.allowed_senders == []
    assert loaded.allowed_receivers == []


def test_disabled_channel_fails_closed(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=False)
    transport = MemoryAirlockTransport()
    transfer = AirlockTransfer(cfg, transport=transport)
    payload = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="node-bravo",
        filename="report.bin",
        data=b"classified-bytes",
    )

    with pytest.raises(AirlockDisabledError):
        transfer.execute(payload)

    assert transfer.gate.state == AirlockState.CLOSED
    assert transport.is_closed is True
    assert not (tmp_path / "quarantine").exists()

    ok, _, _ = verify_chain(cfg.audit_log_path)
    assert ok is True
    events = _read_events(cfg.audit_log_path)
    assert [e["event"] for e in events] == ["airlock_rejected", "airlock_gate_closed"]
    assert events[0]["reason"] == "airlock_disabled"
    assert events[1]["transport_closed"] is True


def test_successful_one_shot_transfer_and_immediate_gate_closure(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True, max_bytes=1024)
    transport = MemoryAirlockTransport()
    transfer = AirlockTransfer(cfg, transport=transport)
    raw_bytes = b"hello from airlock artifact\n" * 10
    payload = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="node-bravo",
        filename="capture.tar.gz",
        data=raw_bytes,
    )

    receipt = transfer.execute(payload)

    assert receipt.ack == "verified"
    assert receipt.quarantined is True
    assert receipt.gate_state == "CLOSED"
    assert receipt.filename == f"capture.tar.gz{QUARANTINE_SUFFIX}"
    assert receipt.sha256 == hashlib.sha256(raw_bytes).hexdigest()
    assert receipt.size_bytes == len(raw_bytes)

    qfile = Path(receipt.quarantine_path)
    assert qfile.exists()
    assert qfile.name.endswith(QUARANTINE_SUFFIX)
    assert qfile.read_bytes() == raw_bytes
    assert list((tmp_path / "quarantine").iterdir()) == [qfile]

    # Transport received verified ACK and was immediately severed.
    assert len(transport.acks) == 1
    assert transport.acks[0]["sha256"] == receipt.sha256
    assert transport.acks[0]["status"] == "verified"
    assert transport.is_closed is True
    assert transfer.gate.state == AirlockState.CLOSED

    # Any second frame or session reuse is hard-rejected.
    second_payload = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="node-bravo",
        filename="second.bin",
        data=b"should-never-pass",
    )
    with pytest.raises(AirlockClosedError):
        transfer.gate.receive(second_payload)
    with pytest.raises(AirlockClosedError):
        transfer.execute(second_payload)
    with pytest.raises(AirlockClosedError):
        transfer.gate.open(sender="node-alpha", receiver="node-bravo")
    with pytest.raises(AirlockClosedError):
        transport.send_frame(b"sneaky-second-frame")

    assert list((tmp_path / "quarantine").iterdir()) == [qfile]

    # Hash-chained audit log is valid and records the full lifecycle.
    ok, _, _ = verify_chain(cfg.audit_log_path)
    assert ok is True
    events = _read_events(cfg.audit_log_path)
    assert [e["event"] for e in events] == [
        "airlock_opened",
        "airlock_delivered",
        "airlock_gate_closed",
    ]
    assert events[0]["session_id"] == receipt.session_id
    assert events[1]["sha256"] == receipt.sha256
    assert events[1]["quarantined"] is True
    assert events[2]["transport_closed"] is True
    assert events[2]["reason"] == "verified_ack_complete"


def test_real_socket_transport_is_closed_immediately(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True)
    sock_a, sock_b = socket.socketpair()
    try:
        gate = AirlockGate(cfg, transport=sock_a)
        gate.open(sender="node-alpha", receiver="node-bravo")
        payload = AirlockPayload.from_bytes(
            sender="node-alpha",
            receiver="node-bravo",
            filename="sample.bin",
            data=b"socket-test-data",
        )
        receipt = gate.receive(payload)
        assert receipt.gate_state == "CLOSED"
        assert gate.state == AirlockState.CLOSED
        assert sock_a.fileno() == -1  # socket severed immediately
    finally:
        sock_a.close()
        sock_b.close()


def test_hash_mismatch_deletes_partial_and_closes_gate(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True)
    transport = MemoryAirlockTransport()
    transfer = AirlockTransfer(cfg, transport=transport)

    bad_meta = AirlockMetadata(
        filename="corrupt.bin",
        sha256="0" * 64,
        size_bytes=12,
        quarantined=True,
    )
    payload = AirlockPayload(
        sender="node-alpha",
        receiver="node-bravo",
        metadata=bad_meta,
        data=b"actual-bytes",
    )

    with pytest.raises(AirlockIntegrityError):
        transfer.execute(payload)

    assert transfer.gate.state == AirlockState.CLOSED
    assert transport.is_closed is True
    assert transport.acks == []
    assert list((tmp_path / "quarantine").iterdir()) == []

    with pytest.raises(AirlockClosedError):
        transfer.gate.receive(payload)

    ok, _, _ = verify_chain(cfg.audit_log_path)
    assert ok is True
    events = _read_events(cfg.audit_log_path)
    assert [e["event"] for e in events] == [
        "airlock_opened",
        "airlock_rejected",
        "airlock_gate_closed",
    ]
    assert "sha256 mismatch" in events[1]["reason"]


def test_oversized_payload_fails_closed_and_leaves_no_files(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True, max_bytes=64)
    transport = MemoryAirlockTransport()
    transfer = AirlockTransfer(cfg, transport=transport)

    big_data = b"x" * 65
    payload = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="node-bravo",
        filename="too_big.bin",
        data=big_data,
    )

    with pytest.raises(AirlockSizeError):
        transfer.execute(payload)

    assert transfer.gate.state == AirlockState.CLOSED
    assert transport.is_closed is True
    assert not (tmp_path / "quarantine").exists()

    ok, _, _ = verify_chain(cfg.audit_log_path)
    assert ok is True
    events = _read_events(cfg.audit_log_path)
    assert [e["event"] for e in events] == [
        "airlock_opened",
        "airlock_rejected",
        "airlock_gate_closed",
    ]


def test_spoofed_declared_size_fails_closed(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True, max_bytes=64)
    transport = MemoryAirlockTransport()
    transfer = AirlockTransfer(cfg, transport=transport)

    big_data = b"y" * 100
    spoofed_meta = AirlockMetadata(
        filename="spoof.bin",
        sha256=hashlib.sha256(big_data).hexdigest(),
        size_bytes=10,
        quarantined=True,
    )
    payload = AirlockPayload(
        sender="node-alpha",
        receiver="node-bravo",
        metadata=spoofed_meta,
        data=big_data,
    )

    with pytest.raises(AirlockSizeError):
        transfer.execute(payload)

    assert transfer.gate.state == AirlockState.CLOSED
    assert transport.is_closed is True


def test_unauthorized_sender_and_receiver_fail_closed(tmp_path: Path):
    cfg = _make_config(tmp_path, enabled=True)

    # Unauthorized sender
    t1 = MemoryAirlockTransport()
    tr1 = AirlockTransfer(cfg, transport=t1)
    p1 = AirlockPayload.from_bytes(
        sender="rogue-node",
        receiver="node-bravo",
        filename="probe.bin",
        data=b"nope",
    )
    with pytest.raises(AirlockAuthError):
        tr1.execute(p1)
    assert tr1.gate.state == AirlockState.CLOSED
    assert t1.is_closed is True

    # Unauthorized receiver
    t2 = MemoryAirlockTransport()
    tr2 = AirlockTransfer(cfg, transport=t2)
    p2 = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="rogue-receiver",
        filename="probe.bin",
        data=b"nope",
    )
    with pytest.raises(AirlockAuthError):
        tr2.execute(p2)
    assert tr2.gate.state == AirlockState.CLOSED
    assert t2.is_closed is True

    ok, _, _ = verify_chain(cfg.audit_log_path)
    assert ok is True
    events = _read_events(cfg.audit_log_path)
    reasons = [e["reason"] for e in events if e["event"] == "airlock_rejected"]
    assert reasons == ["unauthorized_sender", "unauthorized_receiver"]


def test_peer_mismatch_after_open_fails_closed(tmp_path: Path):
    cfg = _make_config(
        tmp_path,
        enabled=True,
        allowed_senders=["node-alpha", "node-charlie"],
        allowed_receivers=["node-bravo"],
    )
    transport = MemoryAirlockTransport()
    gate = AirlockGate(cfg, transport=transport)
    gate.open(sender="node-alpha", receiver="node-bravo")

    switched = AirlockPayload.from_bytes(
        sender="node-charlie",
        receiver="node-bravo",
        filename="switch.bin",
        data=b"impersonation",
    )
    with pytest.raises(AirlockAuthError):
        gate.receive(switched)

    assert gate.state == AirlockState.CLOSED
    assert transport.is_closed is True
    assert not (tmp_path / "quarantine").exists()


def test_filename_traversal_and_quarantined_flag_enforced(tmp_path: Path):
    valid_hash = hashlib.sha256(b"x").hexdigest()
    for bad_name in ("../escape.sh", "dir/file.bin", "dir\\file.bin", "bad\x00.txt", ".hidden"):
        with pytest.raises(ValidationError):
            AirlockMetadata(filename=bad_name, sha256=valid_hash, size_bytes=1, quarantined=True)

    with pytest.raises(ValidationError):
        AirlockMetadata(filename="ok.bin", sha256=valid_hash, size_bytes=1, quarantined=False)

    # Already-suffixed filename is kept with single .quarantine suffix.
    cfg = _make_config(tmp_path, enabled=True)
    log = ChainLog(tmp_path / "custom.jsonl")
    transfer = AirlockTransfer(cfg, audit_log=log)
    payload = AirlockPayload.from_bytes(
        sender="node-alpha",
        receiver="node-bravo",
        filename="already.quarantine",
        data=b"data",
    )
    receipt = transfer.execute(payload)
    assert receipt.filename == "already.quarantine"
    assert Path(receipt.quarantine_path).name == "already.quarantine"
    assert verify_chain(tmp_path / "custom.jsonl")[0] is True
