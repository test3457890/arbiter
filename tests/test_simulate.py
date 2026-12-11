"""T14: the stress tool itself, at a small size, plus the client fix it found."""

import asyncio
import importlib.util
from pathlib import Path

import pytest
from websockets.exceptions import ConnectionClosed

from arbiter.client.node import Node
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("simulate_clients", ROOT / "tools/simulate_clients.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)


@pytest.mark.parametrize(("kill", "tls"), [(0, True), (2, True), (0, False)])
def test_simulate_small_run_passes_criteria(kill, tls):
    r = asyncio.run(sim.run(nodes=4, messages=10, rate=20.0, kill=kill, seed=7, tls=tls))
    assert r["tls"] is tls
    assert r["passed"], r
    assert r["lost"] == 0 and r["wrong_recipient"] == 0
    assert r["log_chain"].startswith("ok")
    assert r["errors"] == []
    assert r["acked"] + r["refused"] == 40
    assert r["delivered"] == r["stored"] >= r["acked"] > 0
    if kill:
        assert r["reconnects"] == 2
    else:
        assert r["refused"] == 0 and r["acked"] == 40


def test_failed_send_leaves_no_dangling_ack(tmp_path):
    """A send on a dropped connection must not leave an ack future that errors unread."""
    async def go():
        a = enroll_local(tmp_path, "node-a", "sim")
        enroll_local(tmp_path, "node-b", "sim")
        hub = Hub(tmp_path, port=0)
        await hub.start()
        unread = []
        asyncio.get_running_loop().set_exception_handler(lambda _l, ctx: unread.append(ctx))
        try:
            node = Node("node-a", a, f"ws://127.0.0.1:{hub.port}", hub_public=hub.public_key)
            await node.connect()
            await node.ws.close()
            with pytest.raises((ConnectionClosed, ConnectionError)):
                await node.send("node-b", "late")
            assert node._acks == {}
            await node.close()
        finally:
            await hub.stop()
        import gc
        gc.collect()
        await asyncio.sleep(0)
        assert unread == []

    asyncio.run(go())


def test_ack_error_set_while_send_is_in_flight_is_marked_read():
    """The reader can fail the ack future while ws.send is still running; that error must not leak."""
    async def go():
        unread = []
        asyncio.get_running_loop().set_exception_handler(lambda _l, ctx: unread.append(ctx))
        node = Node(
            "node-a", new_private_key(), "ws://unused", hub_public=new_private_key().public_key(),
        )

        class RacingSocket:
            async def send(self, _raw):
                for fut in list(node._acks.values()):  # what _read_loop's finally does on close
                    fut.set_exception(ConnectionError("connection to hub closed"))
                raise ConnectionClosed(None, None)

        node.ws = RacingSocket()
        with pytest.raises(ConnectionClosed):
            await node.send("node-b", "x")
        assert node._acks == {}
        import gc
        gc.collect()
        await asyncio.sleep(0)
        assert unread == []

    asyncio.run(go())
