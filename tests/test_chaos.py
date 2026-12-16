"""T14 chaos-under-load tests: malformed JSON, oversized frames, hub restart mid-run.

Each test exercises chaotic traffic concurrently with honest clients and verifies:
- zero lost stored messages and zero wrong recipients
- hub refuses or closes bad traffic cleanly without crashing
- the hash-chained hub log stays valid from start to stop
"""

import asyncio
import json
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from arbiter.client.node import Node
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import Hub
from arbiter.log.chain import verify_chain
from arbiter.protocol import MAX_BODY, MAX_FRAME_BYTES, new_envelope, sign


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=40))


async def settle(pred, timeout=8.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def _stored_deliveries(hub: Hub) -> set[tuple[str, str]]:
    rows = hub.store.db.execute("SELECT msg_id, node FROM deliveries").fetchall()
    return {(m, n) for m, n in rows}


def _log_events(path: Path) -> list[dict]:
    ok, bad_line, msg = verify_chain(path)
    assert ok, f"hub log chain broken at line {bad_line}: {msg}"
    return [json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines()]


def test_chaos_malformed_json_frames_under_load(tmp_path):
    """Malformed frames from a chaotic client never disrupt honest traffic or the log chain."""
    async def go():
        names = ["honest-1", "honest-2", "honest-3", "chaos-1"]
        keys = {n: enroll_local(tmp_path, n, "sim") for n in names}
        hub = Hub(tmp_path, port=0)
        await hub.start()
        url = f"ws://127.0.0.1:{hub.port}"

        received: set[tuple[str, str]] = set()
        acked: set[str] = set()

        def on_msg(node_id: str):
            def _cb(env):
                received.add((env.id, node_id))
            return _cb

        try:
            async with (
                Node("honest-1", keys["honest-1"], url, on_message=on_msg("honest-1"), hub_public=hub.public_key) as h1,
                Node("honest-2", keys["honest-2"], url, on_message=on_msg("honest-2"), hub_public=hub.public_key) as h2,
                Node("honest-3", keys["honest-3"], url, on_message=on_msg("honest-3"), hub_public=hub.public_key) as h3,
                Node("chaos-1", keys["chaos-1"], url, hub_public=hub.public_key) as chaos,
            ):
                honest = [h1, h2, h3]

                async def honest_sender(src: Node, dst_name: str):
                    for i in range(15):
                        env = await src.send(dst_name, f"{src.id}:{i}", session="chaos")
                        acked.add(env.id)
                        await asyncio.sleep(0.01)

                malformed_payloads = [
                    "not json at all",
                    "{truncated",
                    "[]",
                    "null",
                    "42",
                    json.dumps({"from": "chaos-1", "to": "honest-1"}),  # missing required fields
                    json.dumps({"id": "bad-uuid", "from": "chaos-1", "to": "honest-1", "type": "chat"}),
                    json.dumps({"extra": "field", "body": "x"}),
                ]

                async def chaos_sender():
                    for payload in malformed_payloads:
                        await chaos.ws.send(payload)
                        await asyncio.sleep(0.01)
                    # Also test an unauthenticated connection sending malformed register
                    async with connect(url) as raw_ws:
                        await raw_ws.send("{not valid register json")
                        with pytest.raises(ConnectionClosed) as closed:
                            await asyncio.wait_for(raw_ws.recv(), 3)
                        assert closed.value.rcvd.code == 4000

                await asyncio.gather(
                    honest_sender(h1, "honest-2"),
                    honest_sender(h2, "honest-3"),
                    honest_sender(h3, "honest-1"),
                    chaos_sender(),
                )

                must_deliver = _stored_deliveries(hub)
                await settle(lambda: must_deliver <= received)
                await settle(lambda: chaos.errors.count("malformed") == len(malformed_payloads))

                assert len(acked) == 45
                assert must_deliver == received
                assert all(c.errors == [] and c.bad_frames == 0 for c in honest)
        finally:
            await hub.stop()

        events = _log_events(tmp_path / "hub.log.jsonl")
        refused_malformed = [
            e for e in events if e.get("event") == "refused" and e.get("reason") == "malformed"
        ]
        assert len(refused_malformed) == len(malformed_payloads)

    run(go())


def test_chaos_oversized_frames_and_bodies_under_load(tmp_path):
    """Oversized frames (> MAX_FRAME_BYTES) and oversized bodies (> MAX_BODY) never affect honest nodes."""
    async def go():
        names = ["honest-1", "honest-2", "oversize-1", "oversize-2"]
        keys = {n: enroll_local(tmp_path, n, "sim") for n in names}
        hub = Hub(tmp_path, port=0)
        await hub.start()
        url = f"ws://127.0.0.1:{hub.port}"

        received: set[tuple[str, str]] = set()
        acked: set[str] = set()

        def on_msg(node_id: str):
            def _cb(env):
                received.add((env.id, node_id))
            return _cb

        try:
            async with (
                Node("honest-1", keys["honest-1"], url, on_message=on_msg("honest-1"), hub_public=hub.public_key) as h1,
                Node("honest-2", keys["honest-2"], url, on_message=on_msg("honest-2"), hub_public=hub.public_key) as h2,
                Node("oversize-1", keys["oversize-1"], url, hub_public=hub.public_key) as big_body,
            ):
                async def honest_sender(src: Node, dst_name: str):
                    for i in range(15):
                        env = await src.send(dst_name, f"{src.id}:{i}", session="oversize")
                        acked.add(env.id)
                        await asyncio.sleep(0.01)

                async def send_oversized_body():
                    # Valid JSON and under MAX_FRAME_BYTES, but body > MAX_BODY
                    base = sign(
                        new_envelope(from_="oversize-1", to="honest-1", body="x"),
                        keys["oversize-1"],
                    ).to_dict()
                    base["body"] = "A" * (MAX_BODY + 500)
                    for _ in range(3):
                        await big_body.ws.send(json.dumps(base))
                        await asyncio.sleep(0.01)

                async def send_oversized_ws_frame():
                    # Register cleanly, then send a frame larger than MAX_FRAME_BYTES
                    reg = sign(
                        new_envelope(from_="oversize-2", to="hub", type="status", intent="register"),
                        keys["oversize-2"],
                    )
                    async with connect(url, max_size=None) as raw_ws:
                        await raw_ws.send(reg.to_json())
                        reg_reply = json.loads(await raw_ws.recv())
                        assert reg_reply["kind"] == "registered"
                        await raw_ws.send("X" * (MAX_FRAME_BYTES + 2048))
                        with pytest.raises(ConnectionClosed) as closed:
                            await asyncio.wait_for(raw_ws.recv(), 5)
                        assert closed.value.rcvd is not None
                        assert closed.value.rcvd.code == 1009  # Message Too Big

                await asyncio.gather(
                    honest_sender(h1, "honest-2"),
                    honest_sender(h2, "honest-1"),
                    send_oversized_body(),
                    send_oversized_ws_frame(),
                )

                must_deliver = _stored_deliveries(hub)
                await settle(lambda: must_deliver <= received)
                await settle(lambda: big_body.errors.count("malformed") == 3)

                assert len(acked) == 30
                assert must_deliver == received
                assert h1.errors == [] and h2.errors == []
                assert h1.bad_frames == 0 and h2.bad_frames == 0
        finally:
            await hub.stop()

        events = _log_events(tmp_path / "hub.log.jsonl")
        assert sum(
            1 for e in events if e.get("event") == "refused" and e.get("reason") == "malformed"
        ) == 3

    run(go())


def test_chaos_hub_restart_mid_run_and_client_reconnect(tmp_path):
    """Hub restarts mid-run: clients reconnect, offline/stored messages survive, zero loss."""
    async def go():
        names = ["node-1", "node-2", "node-3", "offline-4"]
        keys = {n: enroll_local(tmp_path, n, "sim") for n in names}
        hub1 = Hub(tmp_path, port=0)
        await hub1.start()
        url1 = f"ws://127.0.0.1:{hub1.port}"

        received: set[tuple[str, str]] = set()
        acked: set[str] = set()
        reconnected = 0

        def on_msg(node_id: str):
            def _cb(env):
                received.add((env.id, node_id))
            return _cb

        clients = {
            n: Node(n, keys[n], url1, on_message=on_msg(n), hub_public=hub1.public_key)
            for n in ["node-1", "node-2", "node-3"]
        }
        for c in clients.values():
            await c.connect()

        # Phase 1: send messages including some to offline-4 (queued in SQLite)
        for src_name, dst_name in [("node-1", "node-2"), ("node-2", "node-3"), ("node-3", "node-1")]:
            for i in range(5):
                env = await clients[src_name].send(dst_name, f"pre:{src_name}:{i}", session="restart")
                acked.add(env.id)
        for i in range(4):
            env = await clients["node-1"].send("offline-4", f"queued:{i}", session="restart")
            acked.add(env.id)

        # Start concurrent traffic while hub1 shuts down mid-run
        restart_ready = asyncio.Event()
        new_url_holder: list[str] = []

        async def worker(c: Node, dst: str):
            nonlocal reconnected
            for i in range(10):
                try:
                    env = await c.send(dst, f"mid:{c.id}:{i}", session="restart", timeout=2)
                    acked.add(env.id)
                except (ConnectionClosed, ConnectionError, OSError, TimeoutError):
                    await restart_ready.wait()
                    await c.close()
                    c.url = new_url_holder[0]
                    await c.connect()
                    reconnected += 1
                    env = await c.send(dst, f"post:{c.id}:{i}", session="restart", timeout=5)
                    acked.add(env.id)
                await asyncio.sleep(0.02)

        async def restart_hub():
            await asyncio.sleep(0.06)
            await hub1.stop()
            hub2 = Hub(tmp_path, port=0)
            await hub2.start()
            new_url_holder.append(f"ws://127.0.0.1:{hub2.port}")
            restart_ready.set()
            return hub2

        hub2_task = asyncio.create_task(restart_hub())
        await asyncio.gather(
            worker(clients["node-1"], "node-2"),
            worker(clients["node-2"], "node-3"),
            worker(clients["node-3"], "node-1"),
        )
        hub2 = await hub2_task

        try:
            # Connect any client that finished before restart or was still on old url
            for c in clients.values():
                if c.url != new_url_holder[0] or c._reader is None or c._reader.done():
                    await c.close()
                    c.url = new_url_holder[0]
                    await c.connect()
                    reconnected += 1

            # Connect offline-4 after restart; it must receive all queued pre-restart messages
            offline = Node(
                "offline-4", keys["offline-4"], new_url_holder[0],
                on_message=on_msg("offline-4"), hub_public=hub2.public_key,
            )
            await offline.connect()
            try:
                must_deliver = _stored_deliveries(hub2)
                await settle(lambda: must_deliver <= received)
                assert must_deliver == received
                assert acked <= {m for m, _ in must_deliver}
                assert reconnected >= 3
                offline_msgs = [m for m, n in received if n == "offline-4"]
                assert len(offline_msgs) == 4
            finally:
                await offline.close()
        finally:
            for c in clients.values():
                await c.close()
            await hub2.stop()

        events = _log_events(tmp_path / "hub.log.jsonl")
        assert sum(1 for e in events if e.get("event") == "hub_start") == 2
        assert sum(1 for e in events if e.get("event") == "hub_stop") == 2

    run(go())
