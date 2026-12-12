"""Phase 1 end to end: real hub on a random localhost port, real WebSocket clients."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from queue import Queue
from unittest.mock import patch

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from arbiter.agents.base import AgentAdapter, EchoStubAgent
from arbiter.agents.runner import AgentRunner
from arbiter.cli import _chat, build_parser
from arbiter.client import status_probe
from arbiter.client.node import HubRefused, Node
from arbiter.client.status_probe import StatusProbe
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import PolicyEngine
from arbiter.protocol import SIG_PREFIX, STATUS_PROBE, Envelope, new_envelope, open_frame, sign


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=30))


class Lab:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.keys = {
            "node-a": enroll_local(tmp_path, "node-a", "defender"),
            "node-b": enroll_local(tmp_path, "node-b", "attacker"),
            "node-c": enroll_local(tmp_path, "node-c", "defender"),
            "agent-1": enroll_local(tmp_path, "agent-1", "agent"),
        }
        self.hub = Hub(tmp_path, port=0)

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.hub.port}"

    def node(self, name, inbox=None):
        cb = (lambda e: inbox.append(e)) if inbox is not None else None
        return Node(
            name, self.keys[name], self.url, on_message=cb, hub_public=self.hub.public_key,
        )


async def settle(pred, timeout=3.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def test_two_clients_chat_and_ack(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox_b = []
        async with lab.node("node-a") as a, lab.node("node-b", inbox_b):
            sent = await a.send("node-b", "DEFENDER READY?", session="lab1")
            await settle(lambda: len(inbox_b) == 1)
            got = inbox_b[0]
            assert got.id == sent.id and got.body == "DEFENDER READY?" and got.from_ == "node-a"
        await lab.hub.stop()
        assert verify_chain(tmp_path / "hub.log.jsonl")[0]
    run(go())


def test_status_probe_policy_denial_never_runs_and_is_audited(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        audit_path = tmp_path / "status-probe.log.jsonl"
        now = datetime.now(UTC)
        policy = PolicyEngine({
            "authorized_by": "test operator",
            "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
            "roles": {"defender": [STATUS_PROBE]},
        }, {"actions": {STATUS_PROBE: {"category": "diag", "risk": "none"}}})
        denied_inbox, allowed_inbox = [], []
        await lab.hub.start()
        try:
            responder = Node(
                "node-c", lab.keys["node-c"], lab.url,
                hub_public=lab.hub.public_key,
                status_probe=StatusProbe(policy, ChainLog(audit_path)),
            )
            with patch.object(
                status_probe, "_probe_status", wraps=status_probe._probe_status,
            ) as probe:
                async with (
                    responder,
                    lab.node("node-b", denied_inbox) as denied_sender,
                    lab.node("node-a", allowed_inbox) as allowed_sender,
                ):
                    with pytest.raises(HubRefused, match="requires a direct recipient"):
                        await allowed_sender.send("broadcast", type="status", intent=STATUS_PROBE)

                    denied = await denied_sender.send(
                        "node-c", "defender", type="status", intent=STATUS_PROBE,
                    )
                    await settle(lambda: len(denied_inbox) == 1)
                    reason = "role 'attacker' may not use 'status_probe'"
                    assert denied_inbox[0].reply_to == denied.id
                    assert denied_inbox[0].body == f"denied: {reason}"
                    probe.assert_not_called()
                    assert verify_chain(audit_path)[0]
                    records = audit_path.read_text(encoding="utf-8").splitlines()
                    assert [json.loads(line)["event"] for line in records] == [{
                        "event": "action_denied", "action": STATUS_PROBE, "id": denied.id,
                        "from": "node-b", "to": "node-c", "session": "default",
                        "approval": "not asked", "reason": reason,
                    }]

                    allowed = await allowed_sender.send("node-c", type="status", intent=STATUS_PROBE)
                    await settle(lambda: len(allowed_inbox) == 1)
                    assert allowed_inbox[0].reply_to == allowed.id
                    assert allowed_inbox[0].body == "ready"
                    probe.assert_called_once_with()
                    # An allowed probe is audited too (T16 audit gap fix).
                    assert verify_chain(audit_path)[0]
                    records = audit_path.read_text(encoding="utf-8").splitlines()
                    assert json.loads(records[-1])["event"] == {
                        "event": "action_allowed", "action": STATUS_PROBE, "id": allowed.id,
                        "from": "node-a", "to": "node-c", "session": "default",
                        "approval": "not asked",
                    }
                    assert len(records) == 2
        finally:
            await lab.hub.stop()

    run(go())


def test_status_probe_requires_local_approval_after_policy_check(tmp_path, capsys):
    async def go():
        lab = Lab(tmp_path)
        scope_path = tmp_path / "scope.yaml"
        actions_path = tmp_path / "actions.yaml"
        now = datetime.now(UTC)
        scope_path.write_text(json.dumps({
            "authorized_by": "test operator",
            "window": {
                "start": (now - timedelta(hours=1)).isoformat(),
                "end": (now + timedelta(hours=1)).isoformat(),
            },
            "roles": {"defender": [STATUS_PROBE]},
        }), encoding="utf-8")
        actions_path.write_text(json.dumps({
            "actions": {STATUS_PROBE: {"category": "diag", "risk": "low"}},
        }), encoding="utf-8")
        stdin = Queue()
        output = ""

        def prompt_count():
            nonlocal output
            output += capsys.readouterr().out
            return output.count("Approve? type yes: ")

        await lab.hub.start()
        try:
            args = build_parser().parse_args([
                "--data", str(tmp_path), "chat", "node-c", "--to", "node-a",
                "--url", lab.url, "--respond-status", "--scope", str(scope_path),
                "--actions", str(actions_path),
            ])
            receiver = asyncio.create_task(_chat(args, read_line=stdin.get))
            try:
                await settle(lambda: "node-c" in lab.hub.conns)
                denied_inbox, allowed_inbox = [], []
                with patch.object(
                    status_probe, "_probe_status", wraps=status_probe._probe_status,
                ) as probe:
                    async with (
                        lab.node("node-b", denied_inbox) as denied_sender,
                        lab.node("node-a", allowed_inbox) as allowed_sender,
                    ):
                        denied = await denied_sender.send(
                            "node-c", type="status", intent=STATUS_PROBE,
                        )
                        await settle(lambda: len(denied_inbox) == 1)
                        policy_reason = "role 'attacker' may not use 'status_probe'"
                        assert denied_inbox[0].reply_to == denied.id
                        assert denied_inbox[0].body == f"denied: {policy_reason}"
                        assert prompt_count() == 0
                        probe.assert_not_called()

                        declined = await allowed_sender.send(
                            "node-c", type="status", intent=STATUS_PROBE,
                        )
                        await settle(lambda: prompt_count() == 1)
                        probe.assert_not_called()
                        assert allowed_inbox == []
                        stdin.put("no\n")
                        await settle(lambda: len(allowed_inbox) == 1)
                        decline_reason = "local operator declined approval"
                        assert allowed_inbox[0].reply_to == declined.id
                        assert allowed_inbox[0].body == f"denied: {decline_reason}"
                        probe.assert_not_called()

                        approved = await allowed_sender.send(
                            "node-c", type="status", intent=STATUS_PROBE,
                        )
                        await settle(lambda: prompt_count() == 2)
                        probe.assert_not_called()
                        assert len(allowed_inbox) == 1
                        stdin.put("yes\n")
                        await settle(lambda: len(allowed_inbox) == 2)
                        assert allowed_inbox[1].reply_to == approved.id
                        assert allowed_inbox[1].body == "ready"
                        probe.assert_called_once_with()
                        assert prompt_count() == 2

                (audit_path,) = tmp_path.glob("status-probe-*.log.jsonl")
                assert verify_chain(audit_path)[0]
                records = audit_path.read_text(encoding="utf-8").splitlines()
                events = [json.loads(line)["event"] for line in records]
                # Every request is audited, and the operator's answer is recorded.
                assert [
                    (e["event"], e["id"], e["approval"], e.get("reason")) for e in events
                ] == [
                    ("action_denied", denied.id, "not asked", policy_reason),
                    ("action_denied", declined.id, "no", decline_reason),
                    ("action_allowed", approved.id, "yes", None),
                ]
            finally:
                stdin.put("/quit\n")
                await receiver
        finally:
            await lab.hub.stop()

    run(go())


def test_offline_recipient_gets_message_on_connect(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a:
            await a.send("node-b", "queued while you were away")
        inbox = []
        async with lab.node("node-b", inbox):
            await settle(lambda: len(inbox) == 1)
            assert inbox[0].body == "queued while you were away"
        await lab.hub.stop()
    run(go())


def test_acked_message_survives_hub_restart(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a:
            await a.send("node-b", "survive restart")
        await lab.hub.stop()

        lab.hub = Hub(tmp_path, port=0)
        await lab.hub.start()
        inbox = []
        async with lab.node("node-b", inbox):
            await settle(lambda: len(inbox) == 1)
        await lab.hub.stop()
        assert verify_chain(tmp_path / "hub.log.jsonl")[0]
    run(go())


def test_broadcast_and_role_routing(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        ia, ib, ic, iagent = [], [], [], []
        async with lab.node("node-a", ia) as a, lab.node("node-b", ib) as b, \
                lab.node("node-c", ic), lab.node("agent-1", iagent):
            await b.send("role:defender", "to defenders")
            await settle(lambda: len(ia) == 1 and len(ic) == 1)
            await asyncio.sleep(0.2)
            assert ib == []
            assert iagent == []  # role 'agent' is not 'defender'
            await a.send("broadcast", "to all")
            await settle(lambda: len(ib) == 1 and len(ic) == 2 and len(iagent) == 1)
            assert len(ia) == 1  # sender does not get its own broadcast
        await lab.hub.stop()
    run(go())


def test_spoofed_from_refused(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        async with lab.node("node-b") as rogue, lab.node("node-a", inbox):
            # rogue signs with its own key but claims to be node-a
            fake = new_envelope(from_="node-a", to="node-a", body="trust me")
            with pytest.raises(HubRefused, match="from does not match"):
                await rogue.send_envelope(fake)
            await asyncio.sleep(0.2)
            assert inbox == []
        await lab.hub.stop()
    run(go())


def test_register_with_wrong_key_rejected(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        bad = Node("node-a", new_private_key(), lab.url, hub_public=lab.hub.public_key)
        with pytest.raises(ConnectionClosedError, match="4001.*auth failed"):
            await bad.connect()
        await lab.hub.stop()
    run(go())


def test_unregistered_node_rejected(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        with pytest.raises(ConnectionClosedError, match="4001.*auth failed"):
            await Node("intruder", new_private_key(), lab.url, hub_public=lab.hub.public_key).connect()
        await lab.hub.stop()
    run(go())


def test_replay_and_stale_refused(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a, lab.node("node-b"):
            sent = await a.send("node-b", "once")
            with pytest.raises(HubRefused, match="replay"):
                await a.send_envelope(sent)
            old = (datetime.now(UTC) - timedelta(minutes=10)).strftime(
                "%Y-%m-%dT%H:%M:%S.%fZ")
            with pytest.raises(HubRefused, match="stale"):
                await a.send_envelope(new_envelope(from_="node-a", to="node-b", ts=old))
        await lab.hub.stop()
    run(go())


def test_malformed_and_oversized(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a:
            await a.ws.send("{not json")
            await a.ws.send(json.dumps({"id": "x"}))
            await settle(lambda: a.errors.count("malformed") == 2)
        # 100 KB frame is over the 64 KB cap: hub closes that connection
        b = lab.node("node-b")
        await b.connect()
        await b.ws.send("x" * 100_000)
        await settle(lambda: b.ws.close_code is not None)
        # hub is still alive for others
        inbox = []
        async with lab.node("node-c") as c, lab.node("node-a", inbox):
            await c.send("node-a", "still up")
            await settle(lambda: len(inbox) == 1)
        await lab.hub.stop()
    run(go())


def test_handshake_gate(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as d, lab.node("node-b") as atk:
            with pytest.raises(HubRefused, match="DEFENDER READY"):
                await atk.send("node-a", "nmap", type="task", intent="attack scan", session="p1")
            await d.send("node-b", "DEFENDER READY", type="handshake", session="p1")
            await atk.send("node-a", "nmap", type="task", intent="attack scan", session="p1")
            # handshake in one session does not unlock another
            with pytest.raises(HubRefused):
                await atk.send("node-a", "x", type="task", intent="attack", session="p2")
        await lab.hub.stop()
    run(go())


def test_kill_switch(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a, lab.node("node-b"):
            (tmp_path / "KILL").write_text("x")
            with pytest.raises(HubRefused, match="hub frozen"):
                await a.send("node-b", "blocked")
            # the refused message was never stored
            assert lab.hub.store.counts()["messages"] == 2  # just the two registers
            (tmp_path / "KILL").unlink()
            await a.send("node-b", "back")
        await lab.hub.stop()
    run(go())


def test_rate_limit(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        async with lab.node("node-a") as a, lab.node("node-b"):
            for _ in range(40):
                e = sign(new_envelope(from_="node-a", to="node-b", body="flood"), a.private_key)
                await a.ws.send(e.to_json())
            await settle(lambda: "rate limited" in a.errors)
        await lab.hub.stop()
    run(go())


def test_wake_on_message_agent(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        runner = AgentRunner(
            "agent-1", lab.keys["agent-1"], lab.url, EchoStubAgent(), hub_public=lab.hub.public_key,
        )
        await runner.start()
        inbox = []
        async with lab.node("node-a", inbox) as a:
            await a.send("agent-1", "status ping", type="status")
            await a.send("agent-1", "just chatting")
            await settle(lambda: runner.skipped == 2)
            assert runner.wakes == 0 and inbox == []

            q = await a.send("agent-1", "what is 2+2", requires_ai=True)
            await settle(lambda: len(inbox) == 1)
            reply = inbox[0]
            assert runner.wakes == 1
            assert reply.type == "result" and reply.reply_to == q.id
            assert reply.requires_ai is False and "[stub agent]" in reply.body
        await runner.stop()
        await lab.hub.stop()
    run(go())


def test_agent_recovers_after_adapter_exception(tmp_path):
    class FailOnceAdapter(AgentAdapter):
        def __init__(self):
            self.failed = False

        async def handle(self, env: Envelope, context: str) -> str:
            if not self.failed:
                self.failed = True
                raise RuntimeError("private adapter failure details")
            return f"handled: {env.body}"

    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        runner = AgentRunner(
            "agent-1", lab.keys["agent-1"], lab.url, FailOnceAdapter(), hub_public=lab.hub.public_key,
        )
        inbox = []
        try:
            await runner.start()
            async with lab.node("node-a", inbox) as sender:
                first = await sender.send("agent-1", "first message", requires_ai=True)
                await settle(lambda: len(inbox) == 1)
                error_reply = inbox[0]
                assert error_reply.type == "result"
                assert error_reply.reply_to == first.id
                assert error_reply.body == "agent error: RuntimeError"

                second = await sender.send("agent-1", "next message", requires_ai=True)
                await settle(lambda: len(inbox) == 2)
                next_reply = inbox[1]
                assert next_reply.type == "result"
                assert next_reply.reply_to == second.id
                assert next_reply.body == "handled: next message"
        finally:
            await runner.stop()
            await lab.hub.stop()

    run(go())


def test_two_agents_cannot_loop(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        lab.keys["agent-2"] = enroll_local(tmp_path, "agent-2", "agent")
        await lab.hub.stop()
        lab.hub = Hub(tmp_path, port=0)  # reload keys
        await lab.hub.start()
        r1 = AgentRunner(
            "agent-1", lab.keys["agent-1"], lab.url, EchoStubAgent(), hub_public=lab.hub.public_key,
        )
        r2 = AgentRunner(
            "agent-2", lab.keys["agent-2"], lab.url, EchoStubAgent(), hub_public=lab.hub.public_key,
        )
        await r1.start()
        await r2.start()
        # agent-1 asks agent-2 a real question; agent-2 replies with a result; no more wakes
        await r1.node.send("agent-2", "hello", requires_ai=True)
        await settle(lambda: r2.wakes == 1 and r1.skipped == 1)
        await asyncio.sleep(0.5)
        assert r1.wakes == 0 and r2.wakes == 1
        await r1.stop()
        await r2.stop()
        await lab.hub.stop()
    run(go())


def test_hub_frames_signed_per_node(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        # The client pins the hub public key and verifies the intended recipient.
        async with connect(lab.url) as ws:
            reg = sign(new_envelope(from_="node-a", to="hub", type="status", intent="register"),
                       lab.keys["node-a"])
            await ws.send(reg.to_json())
            raw = await ws.recv()
            frame = json.loads(raw)
            assert frame["kind"] == "registered" and frame["hub_sig"].startswith(SIG_PREFIX)
            assert open_frame(raw, lab.hub.public_key, "node-a")["ref"] == reg.id
        await lab.hub.stop()
    run(go())


def test_node_ignores_genuine_delivery_relayed_to_wrong_recipient(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("node-c") as sender:
                async with connect(lab.url) as capture:
                    reg = new_envelope(from_="node-a", to="hub", type="status", intent="register")
                    await capture.send(sign(reg, lab.keys["node-a"]).to_json())
                    registered = open_frame(await capture.recv(), lab.hub.public_key, "node-a")
                    assert registered["kind"] == "registered"
                    sent = await sender.send("node-a", "intended for node-a")
                    captured = await capture.recv()
                    frame = open_frame(captured, lab.hub.public_key, "node-a")
                    assert frame["kind"] == "deliver" and frame["ref"] == sent.id

                async def relaying_hub(ws):
                    async with connect(lab.url) as upstream:
                        await upstream.send(await ws.recv())
                        await ws.send(await upstream.recv())  # node-b's real registration reply
                        await ws.send(captured)
                        await ws.send(await upstream.recv())  # node-b's real delivery
                        await ws.wait_closed()

                async with serve(relaying_hub, "127.0.0.1", 0) as proxy:
                    port = proxy.sockets[0].getsockname()[1]
                    receiver = Node(
                        "node-b", lab.keys["node-b"], f"ws://127.0.0.1:{port}",
                        on_message=inbox.append, hub_public=lab.hub.public_key,
                    )
                    async with receiver:
                        valid = await sender.send("node-b", "intended for node-b")
                        await settle(lambda: any(env.id == valid.id for env in inbox))
                        assert receiver.bad_frames == 1
                        assert inbox == [valid]
        finally:
            await lab.hub.stop()

    run(go())
