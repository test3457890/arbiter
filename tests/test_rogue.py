"""T13: rogue node tests. Spoof, replay, flood, out-of-scope requests.

A rogue here is a registered node (it has its own valid key and role) or an
outsider (no key) trying to get something it is not allowed. Every test checks
that the control holds AND that nothing ran: no action executor call, no
approval prompt, no delivery. If a control is removed, the test fails.
"""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, ConnectionClosedError

from arbiter.client import actions as actions_mod
from arbiter.client.actions import ActionGate
from arbiter.client.node import HubRefused, Node
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import RATE_LIMIT, Hub
from arbiter.keys import new_private_key
from arbiter.log.chain import ChainLog, verify_chain
from arbiter.policy.engine import PolicyEngine
from arbiter.protocol import (
    STATUS_PROBE,
    FrameError,
    make_frame,
    new_envelope,
    sign,
)
from arbiter.tls import client_ssl_context, create_hub_cert, hub_ssl_context

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = yaml.safe_load((ROOT / "config/actions.example.yaml").read_text(encoding="utf-8"))


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=40))


async def settle(pred, timeout=5.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


class Lab:
    """Hub on a random localhost port. node-a defender, rogue attacker, station gate node."""

    def __init__(self, tmp_path, *, tls=False):
        self.tmp = tmp_path
        self.keys = {
            "node-a": enroll_local(tmp_path, "node-a", "defender"),
            "rogue": enroll_local(tmp_path, "rogue", "attacker"),
            "station": enroll_local(tmp_path, "station", "station"),
            "insider": enroll_local(tmp_path, "insider", "defender"),
        }
        server_tls = self.client_tls = None
        if tls:
            cert = create_hub_cert(tmp_path, ["127.0.0.1"])
            server_tls = hub_ssl_context(tmp_path)
            self.client_tls = client_ssl_context(cert)
        self.hub = Hub(tmp_path, port=0, ssl_context=server_tls)

    @property
    def url(self):
        return f"{'wss' if self.client_tls else 'ws'}://127.0.0.1:{self.hub.port}"

    def node(self, name, inbox=None, **kw):
        cb = (lambda e: inbox.append(e)) if inbox is not None else None
        return Node(
            name, self.keys[name], self.url, on_message=cb, hub_public=self.hub.public_key,
            ssl_context=self.client_tls, **kw,
        )


@pytest.fixture(params=[False, True], ids=["ws", "wss"])
def transport_lab(tmp_path, request):
    return Lab(tmp_path, tls=request.param)


class CountingApprover:
    def __init__(self, answer=False):
        self.answer = answer
        self.calls = 0
        self.active = 0
        self.max_active = 0

    async def __call__(self, env, decision, prepared):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.05)  # long enough for a second prompt to overlap if the lock broke
        self.active -= 1
        return self.answer


def make_gate(tmp_path, approver):
    shared = tmp_path / "shared"
    shared.mkdir(exist_ok=True)
    (shared / "notes.txt").write_bytes(b"lab notes\n")
    now = datetime.now(UTC)
    policy = PolicyEngine({
        "authorized_by": "test operator",
        "window": {"start": now - timedelta(hours=1), "end": now + timedelta(hours=1)},
        "read_roots": [str(shared)],
        "roles": {"defender": ["read_file", "run_readonly_diag"]},
    }, ACTIONS)

    async def runner_must_not_run(argv, timeout):
        raise AssertionError("diagnostic must not run")

    audit = tmp_path / "rogue-actions.log.jsonl"
    gate = ActionGate(
        policy, ChainLog(audit), approve=approver,
        protected_paths=[tmp_path / "keys.json"], run_cmd=runner_must_not_run,
    )
    return gate, shared, audit


def audit_events(path):
    if not path.exists():
        return []
    assert verify_chain(path)[0]
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["event"]["event"] for line in lines]


# ======================= spoof =======================

def test_spoof_register_with_wrong_key_does_not_kick_real_node(transport_lab):
    async def go():
        lab = transport_lab
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("node-a", inbox), lab.node("insider") as insider:
                with pytest.raises(ConnectionClosedError, match="4001"):
                    await Node(
                        "node-a", new_private_key(), lab.url, hub_public=lab.hub.public_key,
                        ssl_context=lab.client_tls,
                    ).connect()
                # the real node-a is still the registered connection and still gets mail
                await insider.send("node-a", "still you?")
                await settle(lambda: len(inbox) == 1)
                assert inbox[0].body == "still you?"
        finally:
            await lab.hub.stop()

    run(go())


def test_spoof_unknown_node_cannot_register(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        try:
            with pytest.raises(ConnectionClosedError, match="4001"):
                await Node(
                    "ghost", new_private_key(), lab.url, hub_public=lab.hub.public_key,
                ).connect()
            assert "ghost" not in lab.hub.conns
        finally:
            await lab.hub.stop()

    run(go())


@pytest.mark.parametrize("shift_s", [-600, 600])
def test_spoof_stale_or_future_register_refused(tmp_path, shift_s):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        try:
            ts = (datetime.now(UTC) + timedelta(seconds=shift_s)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            reg = new_envelope(from_="rogue", to="hub", type="status", intent="register")
            reg = sign(reg.model_copy(update={"ts": ts}), lab.keys["rogue"])
            async with connect(lab.url) as ws:
                await ws.send(reg.to_json())
                with pytest.raises(ConnectionClosed) as closed:
                    await asyncio.wait_for(ws.recv(), 3)
            assert closed.value.rcvd.code == 4001
            assert "stale or future" in closed.value.rcvd.reason
            assert "rogue" not in lab.hub.conns
        finally:
            await lab.hub.stop()

    run(go())


def test_spoof_first_frame_must_be_register(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("node-a", inbox):
                async with connect(lab.url) as ws:
                    # first frame is a chat, not a register: hub closes the connection
                    env = sign(new_envelope(from_="rogue", to="node-a", body="hi"), lab.keys["rogue"])
                    await ws.send(env.to_json())
                    with pytest.raises(ConnectionClosed) as closed:
                        await asyncio.wait_for(ws.recv(), 3)
                    assert closed.value.rcvd.code == 4000
                await asyncio.sleep(0.2)
                assert inbox == []
        finally:
            await lab.hub.stop()

    run(go())


def test_spoof_fake_hub_cannot_complete_registration():
    """A rogue hub lacks the private key matching the node's pinned public key."""
    pinned_hub = new_private_key().public_key()

    async def fake_hub(ws):
        reg = json.loads(await ws.recv())
        await ws.send(make_frame(
            "registered", new_private_key(), node="node-a", ref=reg["id"], info="hello",
        ))
        await asyncio.sleep(1)

    async def go():
        async with serve(fake_hub, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            node = Node("node-a", new_private_key(), f"ws://127.0.0.1:{port}", hub_public=pinned_hub)
            with pytest.raises(FrameError):
                await node.connect()
            if node.ws is not None:
                await node.ws.close()

    run(go())


def test_spoof_replayed_registered_frame_from_old_session_refused():
    """A correctly signed 'registered' frame captured earlier does not answer a new register."""
    hub_key = new_private_key()
    old = make_frame(
        "registered", hub_key, node="station", ref="00000000-0000-4000-8000-0000000000aa",
        info="hello",
    )

    async def replaying_hub(ws):
        await ws.recv()
        await ws.send(old)
        await asyncio.sleep(1)

    async def go():
        async with serve(replaying_hub, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            node = Node(
                "station", new_private_key(), f"ws://127.0.0.1:{port}",
                hub_public=hub_key.public_key(),
            )
            with pytest.raises(HubRefused, match="does not match this register"):
                await node.connect()
            assert node._reader is None
            await node.ws.close()

    run(go())


def test_spoof_forged_delivery_with_fake_sender_role_is_ignored(tmp_path):
    """Deliveries not signed by the hub, or with sender_role changed after signing, never reach the gate."""
    hub_key = new_private_key()
    approver = CountingApprover(True)
    gate, shared, audit = make_gate(tmp_path, approver)
    forged = new_envelope(
        from_="rogue", to="station", type="task", intent="action:read_file",
        body=json.dumps({"path": str(shared / "notes.txt")}),
    )
    signed_as_attacker = json.loads(make_frame(
        "deliver", hub_key, node="station", ref=forged.id, envelope=forged, sender_role="attacker",
    ))
    signed_as_attacker["sender_role"] = "defender"  # changed after the hub signed it

    async def mitm_hub(ws):
        reg = json.loads(await ws.recv())
        await ws.send(make_frame(
            "registered", hub_key, node="station", ref=reg["id"], info="hello",
        ))
        await ws.send(make_frame(
            "deliver", new_private_key(), node="station", ref=forged.id,
            envelope=forged, sender_role="defender",
        ))
        await ws.send(json.dumps(signed_as_attacker))
        await asyncio.sleep(2)

    async def go():
        async with serve(mitm_hub, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            node = Node(
                "station", new_private_key(), f"ws://127.0.0.1:{port}",
                hub_public=hub_key.public_key(), actions=gate,
            )
            await node.connect()
            try:
                await settle(lambda: node.bad_frames == 2)
                await asyncio.sleep(0.2)
            finally:
                await node.close()
        assert approver.calls == 0
        assert audit_events(audit) == []

    with patch.object(actions_mod, "_read_excerpt") as reader:
        run(go())
    reader.assert_not_called()


def test_spoof_tampered_body_refused_and_not_delivered(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("rogue") as rogue, lab.node("node-a", inbox):
                env = sign(new_envelope(from_="rogue", to="node-a", body="benign"), rogue.private_key)
                tampered = env.model_copy(update={"body": "something else"})
                with pytest.raises(HubRefused, match="bad signature"):
                    await _send_presigned(rogue, tampered)
                await asyncio.sleep(0.2)
                assert inbox == []
        finally:
            await lab.hub.stop()

    run(go())


async def _send_presigned(node, env, timeout=5):
    """Send an envelope exactly as given (no re-signing) and wait for the hub's answer."""
    fut = asyncio.get_running_loop().create_future()
    node._acks[env.id] = fut
    await node.ws.send(env.to_json())
    return await asyncio.wait_for(fut, timeout)


# ======================= replay =======================

def test_replay_of_captured_register_refused(transport_lab):
    async def go():
        lab = transport_lab
        await lab.hub.start()
        try:
            reg = sign(
                new_envelope(from_="node-a", to="hub", type="status", intent="register"),
                lab.keys["node-a"],
            )
            async with connect(lab.url, ssl=lab.client_tls) as ws:
                await ws.send(reg.to_json())
                assert json.loads(await ws.recv())["kind"] == "registered"
            # an eavesdropper replays the same register frame
            async with connect(lab.url, ssl=lab.client_tls) as ws:
                await ws.send(reg.to_json())
                with pytest.raises(ConnectionClosed) as closed:
                    await asyncio.wait_for(ws.recv(), 3)
                assert closed.value.rcvd.code == 4001 and "replay" in closed.value.rcvd.reason
        finally:
            await lab.hub.stop()

    run(go())


def test_replay_of_other_nodes_envelope_over_rogue_connection_refused(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with (
                lab.node("node-a") as victim,
                lab.node("rogue") as rogue,
                lab.node("station", inbox),
            ):
                captured = await victim.send("station", "from node-a")
                await settle(lambda: len(inbox) == 1)
                with pytest.raises(HubRefused, match="from does not match"):
                    await _send_presigned(rogue, captured)
                await asyncio.sleep(0.2)
                assert len(inbox) == 1
        finally:
            await lab.hub.stop()

    run(go())


def test_replay_of_action_request_runs_once(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        approver = CountingApprover(True)
        gate, shared, audit = make_gate(tmp_path, approver)
        inbox = []
        await lab.hub.start()
        try:
            async with lab.node("station", actions=gate), lab.node("insider", inbox) as insider:
                sent = await insider.send(
                    "station", json.dumps({"path": str(shared / "notes.txt")}),
                    type="task", intent="action:read_file",
                )
                await settle(lambda: len(inbox) == 1)
                with pytest.raises(HubRefused, match="replay"):
                    await _send_presigned(insider, sent)
                await asyncio.sleep(0.3)
                assert len(inbox) == 1 and approver.calls == 1
        finally:
            await lab.hub.stop()
        assert audit_events(audit) == ["action_allowed"]

    run(go())


def test_replay_old_request_with_fresh_timestamp_needs_new_signature(tmp_path):
    """Changing ts to look fresh breaks the signature; the hub refuses it."""
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("node-a") as a, lab.node("station", inbox):
                old = await a.send("station", "old")
                await settle(lambda: len(inbox) == 1)
                refreshed = old.model_copy(update={
                    "id": "00000000-0000-4000-8000-000000000001",
                    "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                })
                with pytest.raises(HubRefused, match="bad signature"):
                    await _send_presigned(a, refreshed)
                assert len(inbox) == 1
        finally:
            await lab.hub.stop()

    run(go())


@pytest.mark.parametrize("shift_s", [-600, 600])
def test_replay_with_stale_or_future_timestamp_refused(tmp_path, shift_s):
    """Correctly signed by the rogue's own key, but outside the 300 s window."""
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("rogue") as rogue, lab.node("station", inbox):
                ts = (datetime.now(UTC) + timedelta(seconds=shift_s)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                env = new_envelope(from_="rogue", to="station", body="late").model_copy(update={"ts": ts})
                with pytest.raises(HubRefused, match="stale or future timestamp"):
                    await _send_presigned(rogue, sign(env, rogue.private_key))
                await asyncio.sleep(0.2)
                assert inbox == []
        finally:
            await lab.hub.stop()

    run(go())


def test_replay_after_hub_restart_refused(tmp_path):
    """Seen ids live in SQLite, so a restart does not reopen the replay window."""
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("node-a") as a, lab.node("station", inbox):
                captured = await a.send("station", "once")
                await settle(lambda: len(inbox) == 1)
        finally:
            await lab.hub.stop()
        hub2 = Hub(tmp_path, port=0)
        await hub2.start()
        try:
            url = f"ws://127.0.0.1:{hub2.port}"
            async with Node("node-a", lab.keys["node-a"], url, hub_public=hub2.public_key) as a2:
                with pytest.raises(HubRefused, match="replay"):
                    await _send_presigned(a2, captured)
        finally:
            await hub2.stop()

    run(go())


# ======================= flood =======================

def test_flood_is_rate_limited_and_does_not_starve_others(tmp_path):
    total = RATE_LIMIT * 10

    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        victim_inbox = []
        try:
            async with (
                lab.node("rogue") as rogue,
                lab.node("node-a") as a,
                lab.node("station", victim_inbox),
            ):
                acked = []
                for i in range(total):
                    e = sign(new_envelope(from_="rogue", to="station", body=f"spam {i}"), rogue.private_key)
                    fut = asyncio.get_running_loop().create_future()
                    rogue._acks[e.id] = fut
                    acked.append(fut)
                    await rogue.ws.send(e.to_json())
                # wait until the hub has answered every spam frame (ack or rate limited)
                await settle(
                    lambda: sum(f.done() for f in acked) + rogue.errors.count("rate limited") == total,
                    timeout=10,
                )
                stored = sum(f.done() for f in acked)
                assert rogue.errors.count("rate limited") > 0
                assert stored < total
                # an honest node still gets through while the rogue is throttled
                await a.send("station", "honest")
                await settle(lambda: any(e.body == "honest" for e in victim_inbox))
                await settle(lambda: len(victim_inbox) == stored + 1)
                # the rogue is not locked out forever: after the window it can send again
                await asyncio.sleep(1.1)
                await rogue.send("station", "after the window")
        finally:
            await lab.hub.stop()
        assert verify_chain(tmp_path / "hub.log.jsonl")[0]

    run(go())


def test_flood_of_action_requests_never_runs_without_approval(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        approver = CountingApprover(False)  # operator says no to everything
        gate, shared, audit = make_gate(tmp_path, approver)
        await lab.hub.start()
        replies = []
        try:
            async with lab.node("station", actions=gate), lab.node("insider", replies) as insider:
                body = json.dumps({"path": str(shared / "notes.txt")})
                results = await asyncio.gather(*[
                    insider.send("station", body, type="task", intent="action:read_file", timeout=3)
                    for _ in range(RATE_LIMIT * 2)
                ], return_exceptions=True)
                accepted = [r for r in results if not isinstance(r, Exception)]
                refused = [r for r in results if isinstance(r, Exception)]
                assert accepted, "some requests should have been accepted by the hub"
                # every refusal is the rate limit (its error has no ref, so the send times out)
                assert all(isinstance(r, TimeoutError) for r in refused)
                assert insider.errors.count("rate limited") == len(refused)
                await settle(lambda: len(replies) == len(accepted), timeout=10)
                assert all(r.body == "denied: local operator declined approval" for r in replies)
                assert approver.max_active == 1  # one prompt at a time
        finally:
            await lab.hub.stop()
        events = audit_events(audit)
        assert events == ["action_denied"] * len(replies)

    with patch.object(actions_mod, "_read_excerpt") as reader:
        run(go())
    reader.assert_not_called()


def test_flood_while_frozen_stores_nothing(tmp_path):
    async def go():
        lab = Lab(tmp_path)
        await lab.hub.start()
        inbox = []
        try:
            async with lab.node("rogue") as rogue, lab.node("station", inbox):
                before = lab.hub.store.counts()["messages"]
                (tmp_path / "KILL").write_text("x")
                for i in range(RATE_LIMIT):
                    e = sign(new_envelope(from_="rogue", to="station", body=f"x{i}"), rogue.private_key)
                    await rogue.ws.send(e.to_json())
                await settle(lambda: rogue.errors.count("hub frozen (kill switch)") == RATE_LIMIT)
                assert lab.hub.store.counts()["messages"] == before
                assert inbox == []
                (tmp_path / "KILL").unlink()
                await asyncio.sleep(0.3)
                assert inbox == []  # nothing was queued to leak out after the unfreeze
        finally:
            await lab.hub.stop()

    run(go())


# ======================= out of scope =======================

BLOCKED = "C:/Windows/win.ini" if os.name == "nt" else "/etc/passwd"

OUT_OF_SCOPE = [
    # (sender, action, args or a path key, expected text in the reply)
    ("rogue", "read_file", "notes", "denied: role 'attacker' may not use 'read_file'"),
    ("rogue", "run_readonly_diag", {"name": "ipconfig"},
     "denied: role 'attacker' may not use 'run_readonly_diag'"),
    ("insider", "lab_scan", {"target": "8.8.8.8"},
     "denied: malformed action arguments"),
    ("insider", "lab_scan", "notes",
     "denied: role 'defender' may not use 'lab_scan'"),
    ("insider", "run_shell", {"cmd": "whoami"},
     "denied: action 'run_shell' is not available on this node"),
    ("insider", "run_readonly_diag", {"name": "cmd /c whoami"},
     "denied: malformed action arguments"),
    ("insider", "read_file", "outside", "outside read_roots"),
    ("insider", "read_file", "keys", "outside read_roots"),
    ("insider", "read_file", "blocked", "hard-blocked"),
]


@pytest.mark.parametrize(("sender", "action", "body", "expected"), OUT_OF_SCOPE)
def test_out_of_scope_requests_refused_and_nothing_runs(tmp_path, sender, action, body, expected):
    async def go():
        lab = Lab(tmp_path)
        approver = CountingApprover(True)  # even a careless operator never sees these
        gate, shared, audit = make_gate(tmp_path, approver)
        outside = tmp_path / "outside.txt"
        outside.write_text("private", encoding="utf-8")
        paths = {
            "notes": shared / "notes.txt", "outside": outside,
            "keys": tmp_path / "keys.json", "blocked": BLOCKED,
        }
        text = json.dumps({"path": str(paths[body])} if isinstance(body, str) else body)
        replies = []
        await lab.hub.start()
        try:
            async with lab.node("station", actions=gate), lab.node(sender, replies) as s:
                await s.send("station", text, type="task", intent=f"action:{action}")
                await settle(lambda: len(replies) == 1)
                assert replies[0].body.startswith("denied: ")
                assert expected in replies[0].body
                assert approver.calls == 0
        finally:
            await lab.hub.stop()
        assert audit_events(audit) == ["action_denied"]

    with patch.object(actions_mod, "_read_excerpt") as reader:
        run(go())
    reader.assert_not_called()


@pytest.mark.parametrize(("to", "kw", "reason"), [
    ("role:station", {"type": "task", "intent": "action:read_file"}, "action request requires a direct"),
    ("broadcast", {"type": "task", "intent": "action:read_file"}, "action request requires a direct"),
    ("broadcast", {"type": "status", "intent": STATUS_PROBE}, "status probe requires a direct"),
    ("station", {"type": "task", "intent": "attack scan"}, "DEFENDER READY"),
    ("nobody", {"type": "chat"}, "no recipients"),
])
def test_out_of_scope_routing_refused_by_hub(tmp_path, to, kw, reason):
    async def go():
        lab = Lab(tmp_path)
        approver = CountingApprover(True)
        gate, shared, audit = make_gate(tmp_path, approver)
        await lab.hub.start()
        try:
            async with lab.node("station", actions=gate), lab.node("rogue") as rogue:
                with pytest.raises(HubRefused, match=reason):
                    await rogue.send(to, json.dumps({"path": str(shared / "notes.txt")}), **kw)
                await asyncio.sleep(0.2)
                assert approver.calls == 0
        finally:
            await lab.hub.stop()
        assert audit_events(audit) == []

    run(go())
