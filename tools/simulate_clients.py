"""Spin up N fake clients against a local hub and measure delivery and latency.

Basic version (Phase 1). Chaos options (kill nodes, restart hub, spoof, replay) are
Phase 2. Starts its own hub in a temp data folder unless --url is given.

    python tools/simulate_clients.py --nodes 6 --messages 50
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


async def run(nodes: int, messages: int, rate: float) -> int:
    from arbiter.client.node import HubRefused, Node
    from arbiter.hub.auth import KeyStore
    from arbiter.hub.server import Hub

    with tempfile.TemporaryDirectory() as tmp:
        ks = KeyStore(Path(tmp) / "keys.json")
        names = [f"sim-{i}" for i in range(1, nodes + 1)]
        for n in names:
            ks.generate(n, "sim")
        hub = Hub(tmp, port=0)
        await hub.start()
        url = f"ws://127.0.0.1:{hub.port}"

        sent_at: dict[str, float] = {}
        latencies: list[float] = []
        received: set[str] = set()

        def on_msg(env):
            received.add(env.id)
            t0 = sent_at.get(env.body)
            if t0 is not None:
                latencies.append((time.perf_counter() - t0) * 1000)

        clients = [Node(n, ks.key(n), url, on_message=on_msg) for n in names]
        for c in clients:
            await c.connect()

        acked = 0
        refused = 0
        delay = 1.0 / rate if rate > 0 else 0

        async def worker(c: Node):
            nonlocal acked, refused
            peers = [n for n in names if n != c.id]
            for i in range(messages):
                tag = f"{c.id}:{i}"
                sent_at[tag] = time.perf_counter()
                try:
                    await c.send(random.choice(peers), tag, session="sim")
                    acked += 1
                except (ConnectionClosed, HubRefused, OSError):
                    refused += 1
                if delay:
                    await asyncio.sleep(delay)

        t_start = time.perf_counter()
        await asyncio.gather(*(worker(c) for c in clients))
        await asyncio.sleep(0.5)  # let last deliveries land
        elapsed = time.perf_counter() - t_start

        for c in clients:
            await c.close()
        counts = hub.store.counts()
        await hub.stop()

    lost = acked - len(received)
    print(f"nodes={nodes} msgs/node={messages} elapsed={elapsed:.2f}s")
    print(f"acked={acked} refused={refused} delivered={len(received)} lost_after_ack={lost}")
    if latencies:
        lat = sorted(latencies)
        p95 = lat[int(len(lat) * 0.95) - 1] if len(lat) > 1 else lat[0]
        print(f"latency ms: p50={statistics.median(lat):.1f} p95={p95:.1f} max={lat[-1]:.1f}")
    print(f"store: {counts}")
    return 0 if lost == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=6)
    ap.add_argument("--messages", type=int, default=50, help="messages per node")
    ap.add_argument("--rate", type=float, default=10.0,
                    help="msgs per second per node (hub limit is 20)")
    a = ap.parse_args()
    return asyncio.run(run(a.nodes, a.messages, a.rate))


if __name__ == "__main__":
    raise SystemExit(main())
