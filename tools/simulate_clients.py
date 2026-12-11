"""Spin up N fake clients against a local hub and measure delivery and latency.

Starts its own hub in a temp data folder and uses TLS by default. Checks the pass criteria in
docs/stress-test.md. The hub's own delivery table is the truth: every message the
hub stored (acked or not) must reach exactly the node it was for, and every ack the
senders saw must be in the store. The hub log hash chain must verify and run from
hub_start to hub_stop with one routed event per stored message. No warnings or
errors may be logged, no task errors left unread, no hub error or bad frame seen
by a client. `--kill K` drops K random clients mid-run and reconnects
them a second later, so messages sent to them wait in the offline queue.

    python tools/simulate_clients.py --nodes 6 --messages 50
    python tools/simulate_clients.py --nodes 20 --messages 50 --kill 5

CPU and peak memory are for this whole process (hub and all clients together).
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import logging
import os
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class _ErrorCounter(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(f"{record.name}: {record.getMessage()}")


def peak_memory_mb() -> float | None:
    """Peak resident memory of this process, standard library only."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        c = Counters()
        c.cb = ctypes.sizeof(c)
        psapi = ctypes.WinDLL("psapi")
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        ok = psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.PeakWorkingSetSize / 2**20 if ok else None
    try:
        import resource
    except ImportError:
        return None
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return kb / 1024 if sys.platform != "darwin" else kb / 2**20


async def run(
    nodes: int, messages: int, rate: float, kill: int, seed: int | None, *, tls: bool = True,
) -> dict:
    from arbiter.client.node import HubRefused, Node
    from arbiter.hub.auth import enroll_local
    from arbiter.hub.server import Hub
    from arbiter.log.chain import verify_chain
    from arbiter.tls import client_ssl_context, create_hub_cert, hub_ssl_context

    rng = random.Random(seed)
    errors = _ErrorCounter()
    logging.getLogger().addHandler(errors)
    loop_errors: list[str] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda _loop, ctx: loop_errors.append(str(ctx.get("exception") or ctx.get("message")))
    )

    with tempfile.TemporaryDirectory() as tmp:
        names = [f"sim-{i}" for i in range(1, nodes + 1)]
        keys = {n: enroll_local(tmp, n, "sim") for n in names}
        server_tls = client_tls = None
        if tls:
            cert_path = create_hub_cert(tmp, ["127.0.0.1"])
            server_tls = hub_ssl_context(tmp)
            client_tls = client_ssl_context(cert_path)
        hub = Hub(tmp, port=0, ssl_context=server_tls)
        await hub.start()
        url = f"{'wss' if tls else 'ws'}://127.0.0.1:{hub.port}"

        sent_at: dict[str, float] = {}
        latencies: list[float] = []
        received: set[tuple[str, str]] = set()  # (message id, node that got it)
        acked_ids: set[str] = set()
        refused = 0
        reconnects = 0

        def handler_for(node_id: str):
            def on_msg(env):
                received.add((env.id, node_id))
                t0 = sent_at.get(env.body)
                if t0 is not None:
                    latencies.append((time.perf_counter() - t0) * 1000)
            return on_msg

        clients = {
            n: Node(
                n, keys[n], url, on_message=handler_for(n), hub_public=hub.public_key,
                ssl_context=client_tls,
            )
            for n in names
        }
        for c in clients.values():
            await c.connect()

        delay = 1.0 / rate if rate > 0 else 0

        async def worker(c: Node):
            nonlocal refused
            peers = [n for n in names if n != c.id]
            for i in range(messages):
                tag = f"{c.id}:{i}"
                sent_at[tag] = time.perf_counter()
                try:
                    env = await c.send(rng.choice(peers), tag, session="sim")
                    acked_ids.add(env.id)
                except (ConnectionClosed, HubRefused, OSError, TimeoutError):
                    refused += 1
                if delay:
                    await asyncio.sleep(delay)

        async def chaos():
            nonlocal reconnects
            await asyncio.sleep(messages * delay / 2)
            for victim in rng.sample(names, min(kill, nodes)):
                await clients[victim].close()
            await asyncio.sleep(1.0)
            for victim in [n for n in names if clients[n]._reader is None or clients[n]._reader.done()]:
                await clients[victim].connect()
                reconnects += 1

        def expected() -> set[tuple[str, str]]:
            # The hub's own record of what it must deliver, and to whom. This includes
            # messages it stored whose ack the sender never saw.
            rows = hub.store.db.execute("SELECT msg_id, node FROM deliveries").fetchall()
            return {(m, n) for m, n in rows}

        cpu0, t_start = time.process_time(), time.perf_counter()
        jobs = [worker(c) for c in clients.values()]
        if kill:
            jobs.append(chaos())
        await asyncio.gather(*jobs)
        # let the last deliveries land, up to 5 s
        for _ in range(50):
            if expected() <= received:
                break
            await asyncio.sleep(0.1)
        elapsed = time.perf_counter() - t_start
        cpu = time.process_time() - cpu0

        must_deliver = expected()
        stored_ids = {m for m, _ in must_deliver}
        client_errors = [f"{c.id}: hub error {e}" for c in clients.values() for e in c.errors]
        client_errors += [f"{c.id}: {c.bad_frames} bad frames" for c in clients.values() if c.bad_frames]
        for c in clients.values():
            await c.close()
        counts = hub.store.counts()
        await hub.stop()
        gc.collect()
        await asyncio.sleep(0.1)  # let any unread task errors reach the handler
        log_path = Path(tmp) / "hub.log.jsonl"
        log_ok, _bad_line, log_msg = verify_chain(log_path)
        events = [json.loads(line)["event"] for line in log_path.read_text(encoding="utf-8").splitlines()]
        routed = {e["id"] for e in events if e.get("event") == "routed"}
        if log_ok and (events[0].get("event") != "hub_start" or events[-1].get("event") != "hub_stop"):
            log_ok, log_msg = False, "log does not run from hub_start to hub_stop"
        if log_ok and routed != stored_ids:
            log_ok, log_msg = False, f"log has {len(routed)} routed events, hub stored {len(stored_ids)}"
        db_kb = (Path(tmp) / "hub.db").stat().st_size / 1024

    logging.getLogger().removeHandler(errors)
    lost = must_deliver - received
    wrong = {(m, n) for m, n in received if (m, n) not in must_deliver}
    lat = sorted(latencies)
    total = nodes * messages
    result = {
        "nodes": nodes, "msgs_per_node": messages, "rate": rate, "kill": kill, "tls": tls,
        "elapsed_s": round(elapsed, 2), "acked": len(acked_ids), "refused": refused,
        "stored": len(stored_ids), "stored_not_acked": len(stored_ids - acked_ids),
        "delivered": len(received), "lost": len(lost), "wrong_recipient": len(wrong),
        "reconnects": reconnects,
        "p50_ms": round(statistics.median(lat), 1) if lat else None,
        "p95_ms": round(lat[max(0, int(len(lat) * 0.95) - 1)], 1) if lat else None,
        "max_ms": round(lat[-1], 1) if lat else None,
        "cpu_pct_one_core": round(100 * cpu / elapsed, 1) if elapsed else None,
        "peak_mem_mb": round(m, 1) if (m := peak_memory_mb()) else None,
        "db_kb": round(db_kb, 1), "store": counts,
        "log_chain": f"{'ok' if log_ok else 'BROKEN'}: {log_msg}",
        "errors": errors.records + loop_errors + client_errors,
    }
    problems = []
    if lost:
        problems.append("stored message not delivered to its recipient")
    if wrong:
        problems.append("message delivered to a node it was not for")
    if not acked_ids <= stored_ids:
        problems.append("acked message missing from the hub store")
    if acked_ids and len(acked_ids) + refused != total:
        problems.append("sends do not add up")
    if not acked_ids:
        problems.append("nothing was acked")
    if not kill and refused:
        problems.append("sends refused with no chaos")
    if not log_ok:
        problems.append("hub log check failed")
    if result["errors"]:
        problems.append("errors logged")
    result["problems"] = problems
    result["passed"] = not problems
    return result

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=6)
    ap.add_argument("--messages", type=int, default=50, help="messages per node")
    ap.add_argument("--rate", type=float, default=10.0,
                    help="msgs per second per node (hub limit is 20)")
    ap.add_argument("--kill", type=int, default=0,
                    help="clients to drop and reconnect mid-run (chaos)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--tls", action=argparse.BooleanOptionalAction, default=True,
                    help="use TLS (default), or plain loopback with --no-tls")
    ap.add_argument("--json", action="store_true", help="print one JSON line")
    a = ap.parse_args()
    r = asyncio.run(run(a.nodes, a.messages, a.rate, a.kill, a.seed, tls=a.tls))
    if a.json:
        print(json.dumps(r))
    else:
        print(f"transport={'wss' if r['tls'] else 'ws'} "
              f"nodes={r['nodes']} msgs/node={r['msgs_per_node']} kill={r['kill']} "
              f"elapsed={r['elapsed_s']}s")
        print(f"acked={r['acked']} refused={r['refused']} stored={r['stored']} "
              f"(not acked {r['stored_not_acked']}) delivered={r['delivered']} lost={r['lost']} "
              f"wrong_recipient={r['wrong_recipient']} reconnects={r['reconnects']}")
        print(f"latency ms: p50={r['p50_ms']} p95={r['p95_ms']} max={r['max_ms']}")
        print(f"cpu={r['cpu_pct_one_core']}% of one core, peak mem={r['peak_mem_mb']} MB, "
              f"db={r['db_kb']} KB, store={r['store']}")
        print(f"hub log: {r['log_chain']}, logged errors: {len(r['errors'])}")
        for e in r["errors"][:5]:
            print(f"  error: {e}")
        print("PASS" if r["passed"] else "FAIL: " + "; ".join(r["problems"]))
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
