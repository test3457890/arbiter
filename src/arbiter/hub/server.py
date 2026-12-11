"""WebSocket hub.

Each connection must first send a signed `status/register` envelope. After that, every
message is checked (see docs/protocol.md), stored, acked to the sender, then delivered.
An ack means the message is in SQLite, so it survives a hub restart.
"""

from __future__ import annotations

import asyncio
import ssl
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import ValidationError
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from arbiter.hub.auth import KeyStore, load_or_create_hub_key
from arbiter.hub.store import Store
from arbiter.keys import public_hex
from arbiter.log.chain import ChainLog
from arbiter.protocol import (
    CONNECTION_CHECK,
    MAX_FRAME_BYTES,
    Envelope,
    make_frame,
    parse,
    parse_ts,
    verify,
)
from arbiter.tls import is_loopback

TS_WINDOW_S = 300
RATE_LIMIT = 20  # messages per second per connection
REGISTER_TIMEOUT_S = 10


class Hub:
    def __init__(
        self, data_dir: str | Path, host: str = "127.0.0.1", port: int = 8765,
        ssl_context: ssl.SSLContext | None = None,
    ):
        if ssl_context is None and not is_loopback(host):
            raise ValueError("a hub on a non-loopback address must use TLS")
        self.data = Path(data_dir)
        self.data.mkdir(parents=True, exist_ok=True)
        self.host, self.port = host, port
        self.ssl_context = ssl_context
        self.keys = KeyStore(self.data / "keys.json")
        self._private_key = load_or_create_hub_key(self.data)
        self.public_key = self._private_key.public_key()
        self.public_hex = public_hex(self.public_key)
        self.store = Store(self.data / "hub.db")
        self.log = ChainLog(self.data / "hub.log.jsonl")
        self.kill_file = self.data / "KILL"
        self.conns: dict[str, ServerConnection] = {}
        self._server: Server | None = None

    # ---------- lifecycle ----------

    async def start(self) -> Server:
        self._server = await serve(
            self.handler, self.host, self.port, max_size=MAX_FRAME_BYTES, ssl=self.ssl_context,
        )
        self.port = self._server.sockets[0].getsockname()[1]  # real port if 0 was given
        self.log.append({"event": "hub_start", "host": self.host, "port": self.port})
        return self._server

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        self.log.append({"event": "hub_stop"})
        self.store.close()

    async def serve_forever(self) -> None:
        await self.start()
        try:
            await asyncio.Future()
        finally:
            await self.stop()

    # ---------- helpers ----------

    def _frozen(self) -> bool:
        return self.kill_file.exists()

    def _refuse(self, reason: str, node: str | None, env: Envelope | None = None) -> None:
        self.log.append({
            "event": "refused", "reason": reason, "conn_node": node,
            "id": env.id if env else None, "from": env.from_ if env else None,
        })

    async def _send_error(self, ws, node: str, ref: str | None, info: str) -> None:
        try:
            await ws.send(make_frame("error", self._private_key, node=node, ref=ref, info=info))
        except ConnectionClosed:
            pass

    def _check_fresh(self, env: Envelope) -> str | None:
        age = abs((datetime.now(UTC) - parse_ts(env.ts)).total_seconds())
        if age > TS_WINDOW_S:
            return "stale or future timestamp"
        if self.store.has(env.id):
            return "replay"
        return None

    def _recipients(self, env: Envelope) -> list[str]:
        known = self.keys.all_nodes()
        if env.to == "broadcast":
            return [n for n in known if n != env.from_]
        if env.to.startswith("role:"):
            role = env.to[5:]
            return [n for n in known if n != env.from_ and self.keys.role(n) == role]
        return [env.to] if env.to in known and env.to != env.from_ else []

    async def _deliver(self, env: Envelope, node: str) -> None:
        ws = self.conns.get(node)
        key = self.keys.public(node)
        if ws is None or key is None or self._frozen():
            return  # stays pending; a frozen hub delivers nothing, queued or new
        needs_role = env.is_status_probe or env.is_action_request
        sender_role = self.keys.role(env.from_) if needs_role else None
        try:
            await ws.send(make_frame(
                "deliver", self._private_key, node=node, ref=env.id,
                envelope=env, sender_role=sender_role,
            ))
            self.store.mark_delivered(env.id, node)
        except ConnectionClosed:
            pass  # stays pending, delivered on reconnect

    # ---------- connection ----------

    async def handler(self, ws: ServerConnection) -> None:
        node = await self._register(ws)
        if node is None:
            return
        key = self.keys.public(node)
        assert key is not None
        stamps: deque[float] = deque()
        try:
            for env in self.store.pending(node):
                await self._deliver(env, node)
            async for raw in ws:
                now = time.monotonic()
                stamps.append(now)
                while stamps and now - stamps[0] > 1.0:
                    stamps.popleft()
                if len(stamps) > RATE_LIMIT:
                    self._refuse("rate limited", node)
                    await self._send_error(ws, node, None, "rate limited")
                    continue
                await self._on_message(ws, node, key, raw)
        except ConnectionClosed:
            pass
        finally:
            if self.conns.get(node) is ws:
                del self.conns[node]
            self.log.append({"event": "disconnect", "node": node})

    async def _register(self, ws: ServerConnection) -> str | None:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=REGISTER_TIMEOUT_S)
            env = parse(raw)
        except (TimeoutError, ValidationError, ValueError, ConnectionClosed):
            self._refuse("bad or missing register", None)
            await ws.close(4000, "register first")
            return None
        is_register = env.type == "status" and env.intent == "register"
        check_only = is_register and env.to == "hub" and env.body == CONNECTION_CHECK
        key = self.keys.public(env.from_)
        if key is None or not verify(env, key):
            self._refuse("register: unknown node or bad signature", None, env)
            if check_only:
                # One reply for both cases, so a caller cannot list enrolled node ids.
                await self._send_error(ws, env.from_, env.id, "node not enrolled or wrong node key")
            await ws.close(4001, "auth failed")
            return None
        if not is_register:
            self._refuse("first message was not register", env.from_, env)
            await ws.close(4000, "register first")
            return None
        problem = self._check_fresh(env)
        if problem:
            self._refuse(f"register: {problem}", env.from_, env)
            if check_only:
                await self._send_error(ws, env.from_, env.id, problem)
            await ws.close(4001, problem)
            return None
        if check_only and self._frozen():
            self._refuse("hub frozen", env.from_, env)
            await self._send_error(ws, env.from_, env.id, "hub frozen (kill switch)")
            return None
        self.store.save(env, [])  # records the id so the register cannot be replayed
        if check_only:
            await ws.send(make_frame(
                "registered", self._private_key, node=env.from_, ref=env.id, info=CONNECTION_CHECK,
            ))
            self.log.append({"event": "connection_check", "node": env.from_})
            return None
        old = self.conns.get(env.from_)
        if old is not None:
            await old.close(4002, "replaced by a newer connection")
        self.conns[env.from_] = ws
        await ws.send(make_frame(
            "registered", self._private_key, node=env.from_, ref=env.id, info="hello " + env.from_,
        ))
        self.log.append({"event": "register", "node": env.from_, "role": self.keys.role(env.from_)})
        return env.from_

    async def _on_message(self, ws, node: str, key: Ed25519PublicKey, raw: str | bytes) -> None:
        try:
            env = parse(raw)
        except (ValidationError, ValueError):
            self._refuse("malformed", node)
            await self._send_error(ws, node, None, "malformed")
            return
        if self._frozen():
            self._refuse("hub frozen", node, env)
            await self._send_error(ws, node, env.id, "hub frozen (kill switch)")
            return
        if env.from_ != node:
            self._refuse("spoof: from does not match connection", node, env)
            await self._send_error(ws, node, env.id, "from does not match connection")
            return
        if not verify(env, key):
            self._refuse("bad signature", node, env)
            await self._send_error(ws, node, env.id, "bad signature")
            return
        problem = self._check_fresh(env)
        if problem:
            self._refuse(problem, node, env)
            await self._send_error(ws, node, env.id, problem)
            return
        if (
            env.type == "task"
            and env.intent.strip().lower().startswith("attack")
            and not self.store.defender_ready(env.session)
        ):
            self._refuse("no DEFENDER READY handshake", node, env)
            await self._send_error(ws, node, env.id, "no DEFENDER READY handshake in session")
            return
        recipients = self._recipients(env)
        if not recipients:
            self._refuse("no recipients", node, env)
            await self._send_error(ws, node, env.id, "no recipients")
            return
        if (env.is_status_probe or env.is_action_request) and recipients != [env.to]:
            kind = "status probe" if env.is_status_probe else "action request"
            reason = f"{kind} requires a direct recipient"
            self._refuse(reason, node, env)
            await self._send_error(ws, node, env.id, reason)
            return

        self.store.save(env, recipients)
        try:
            await ws.send(make_frame("ack", self._private_key, node=node, ref=env.id, info="stored"))
        except ConnectionClosed:
            pass  # the sender left, but the message is stored: still log and deliver it
        self.log.append({
            "event": "routed", "id": env.id, "from": env.from_, "to": env.to,
            "session": env.session, "type": env.type, "intent": env.intent,
            "requires_ai": env.requires_ai, "recipients": recipients,
            "body_excerpt": env.body[:200],
        })
        for r in recipients:
            await self._deliver(env, r)
