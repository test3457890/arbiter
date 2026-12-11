"""A node connects to the hub, registers, sends signed envelopes and gets deliveries.

`send()` waits for the hub's ack (message stored) or raises HubRefused.
Incoming deliveries go to `on_message`, run as tasks so a handler can itself send
and wait for an ack without blocking the reader.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import Any, Self

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.uri import parse_uri

from arbiter.client.actions import ActionGate
from arbiter.client.status_probe import StatusProbe
from arbiter.protocol import (
    CONNECTION_CHECK,
    MAX_FRAME_BYTES,
    STATUS_PROBE,
    Envelope,
    FrameError,
    new_envelope,
    open_frame,
    sign,
)
from arbiter.tls import check_pinned_client_context, is_loopback

Handler = Callable[[Envelope], Awaitable[None] | None]
logger = logging.getLogger(__name__)
# websockets 15 added automatic proxy discovery and the option to turn it off.
_SUPPORTS_PROXY = "proxy" in inspect.signature(connect).parameters


class HubRefused(Exception):
    """The hub refused a request. str(exc) is the hub's reason."""


class Node:
    def __init__(
        self, node_id: str, private_key: Ed25519PrivateKey, url: str,
        on_message: Handler | None = None, *,
        hub_public: Ed25519PublicKey,
        status_probe: StatusProbe | None = None,
        actions: ActionGate | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ):
        self.id = node_id
        self.private_key = private_key
        self.hub_public = hub_public
        self.url = url
        self.ssl_context = ssl_context
        self.on_message = on_message
        self._status_probe = status_probe
        self._actions = actions
        self.ws: ClientConnection | None = None
        self._acks: dict[str, asyncio.Future[str]] = {}
        self._reader: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self.errors: list[str] = []  # hub errors with no matching pending send
        self.bad_frames = 0

    async def connect(self, timeout: float = 10, *, check_only: bool = False) -> None:
        uri = parse_uri(self.url)
        options: dict[str, Any] = {"ssl": self.ssl_context, "max_size": MAX_FRAME_BYTES}
        if uri.secure:
            if self.ssl_context is None:
                raise ValueError("wss requires an SSL context with the pinned hub certificate")
            check_pinned_client_context(self.ssl_context)
        else:
            if not is_loopback(uri.host):
                raise ValueError("plain ws is only allowed on loopback")
            # An explicit host prevents cross-origin redirects. Keep plaintext off proxies.
            options["host"] = uri.host
            if _SUPPORTS_PROXY:
                options["proxy"] = None
        if check_only:
            options.update(open_timeout=timeout, close_timeout=1, ping_interval=None)
        self.ws = await connect(self.url, **options)
        if self.ssl_context is not None and uri.secure:
            transport_tls = self.ws.transport.get_extra_info("ssl_object")
            pinned, = self.ssl_context.get_ca_certs(binary_form=True)
            if transport_tls is None or transport_tls.getpeercert(binary_form=True) != pinned:
                await self.ws.close()
                raise ssl.SSLCertVerificationError("hub presented a different certificate")
        reg = new_envelope(
            from_=self.id, to="hub", type="status", intent="register",
            body=CONNECTION_CHECK if check_only else "",
        )
        reg = sign(reg, self.private_key)
        await self.ws.send(reg.to_json())
        raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
        frame = open_frame(raw, self.hub_public, self.id)
        registered = frame.get("kind") == "registered"
        if (registered or check_only) and frame.get("ref") != reg.id:
            raise HubRefused("hub reply does not match this register")
        if not registered:
            raise HubRefused(frame.get("info") or "register failed")
        if check_only:
            if frame.get("info") != CONNECTION_CHECK:
                raise HubRefused("hub needs an update to support check-connection")
            return
        self._reader = asyncio.create_task(self._read_loop())

    async def close(self) -> None:
        try:
            if self.ws is not None:
                await self.ws.close()
            if self._reader is not None:
                self._reader.cancel()
                (result,) = await asyncio.gather(self._reader, return_exceptions=True)
                if isinstance(result, Exception):
                    logger.warning("Node reader failed during shutdown (%s)", type(result).__name__)
        finally:
            for task in list(self._tasks):
                task.cancel()

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _read_loop(self) -> None:
        assert self.ws is not None
        try:
            async for raw in self.ws:
                try:
                    frame = open_frame(raw, self.hub_public, self.id)
                except FrameError:
                    self.bad_frames += 1
                    continue
                kind, ref = frame.get("kind"), frame.get("ref")
                if kind == "ack" and ref in self._acks:
                    fut = self._acks.pop(ref)
                    if not fut.done():
                        fut.set_result(frame.get("info", ""))
                elif kind == "error":
                    info = frame.get("info") or "error"
                    if ref in self._acks:
                        fut = self._acks.pop(ref)
                        if not fut.done():
                            fut.set_exception(HubRefused(info))
                    else:
                        self.errors.append(info)
                elif kind == "deliver" and frame.get("envelope"):
                    env = Envelope.model_validate(frame["envelope"])
                    if (
                        self.on_message is not None
                        or (self._status_probe and env.is_status_probe)
                        or (self._actions and env.is_action_request)
                    ):
                        t = asyncio.create_task(self._dispatch(env, frame.get("sender_role")))
                        self._tasks.add(t)
                        t.add_done_callback(self._tasks.discard)
        except ConnectionClosed:
            pass
        finally:
            for fut in self._acks.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection to hub closed"))
            self._acks.clear()

    async def _dispatch(self, env: Envelope, sender_role: object = None) -> None:
        if env.is_status_probe and self._status_probe is not None:
            body = await self._status_probe.respond(env, self.id, sender_role)
            await self.send(
                env.from_, body, type="result", intent=STATUS_PROBE,
                session=env.session, reply_to=env.id,
            )
        elif env.is_action_request and self._actions is not None:
            body = await self._actions.respond(env, self.id, sender_role)
            await self.send(
                env.from_, body, type="result", intent=env.intent,
                session=env.session, reply_to=env.id,
            )
        elif self.on_message is not None:
            result = self.on_message(env)
            if inspect.isawaitable(result):
                await result

    async def send_envelope(self, env: Envelope, timeout: float = 10) -> Envelope:
        if self.ws is None:
            raise ConnectionError("not connected")
        signed = sign(env, self.private_key)
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._acks[signed.id] = fut
        try:
            await self.ws.send(signed.to_json())
            await asyncio.wait_for(fut, timeout=timeout)
        except BaseException:
            # Nobody will await this ack now. Drop it (only if it is still ours) and mark
            # any error the reader already set as read, so no "never retrieved" warning.
            if self._acks.get(signed.id) is fut:
                del self._acks[signed.id]
            if fut.done() and not fut.cancelled():
                fut.exception()
            else:
                fut.cancel()
            raise
        return signed

    async def send(
        self,
        to: str,
        body: str = "",
        *,
        type: str = "chat",
        intent: str = "say",
        session: str = "default",
        requires_ai: bool = False,
        risk: str = "none",
        reply_to: str | None = None,
        timeout: float = 10,
    ) -> Envelope:
        env = new_envelope(
            from_=self.id, to=to, body=body, type=type, intent=intent, session=session,
            requires_ai=requires_ai, risk=risk, reply_to=reply_to,
        )
        return await self.send_envelope(env, timeout=timeout)
