"""Arbiter command-line entry points."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import ssl
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from websockets.exceptions import ConnectionClosed, WebSocketException

from arbiter.client.actions import Prepared
from arbiter.client.approval import ask_async, confirm_yes
from arbiter.enroll import (
    check_join_paths,
    load_invite,
    load_join_request,
    safety_code,
    secure_websocket_host,
    write_invite,
    write_join_request,
)
from arbiter.hub.auth import (
    HUB_IDENTITY_FILE,
    HUB_PUBLIC_FILE,
    KeyStore,
    load_hub_public,
    load_node_key,
    load_or_create_hub_key,
    node_key_path,
    validate_role,
)
from arbiter.keys import (
    new_private_key,
    public_from_hex,
    public_hex,
    read_private_key,
    write_private_key,
)
from arbiter.policy.engine import Decision
from arbiter.protocol import ACTION_PREFIX, STATUS_PROBE, Envelope, FrameError
from arbiter.tls import (
    TLS_CERT_FILE,
    TLS_KEY_FILE,
    cert_fingerprint,
    client_ssl_context,
    create_hub_cert,
    hub_ssl_context,
    is_loopback,
)

DEFAULT_URL = "wss://127.0.0.1:8765"


def _keys_path(args: argparse.Namespace) -> Path:
    return Path(args.data) / "keys.json"


def _hub_cert_path(args: argparse.Namespace) -> Path | None:
    if urlsplit(args.url).scheme != "wss":
        return None
    return Path(os.environ.get("ARBITER_HUB_CERT", Path(args.data) / TLS_CERT_FILE))


def _client_ssl_context(cert_path: Path | None) -> ssl.SSLContext | None:
    if cert_path is None:
        return None
    try:
        return client_ssl_context(cert_path)
    except FileNotFoundError:
        raise SystemExit(f"No pinned hub certificate. Copy {TLS_CERT_FILE} to {cert_path}.") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot load pinned hub certificate at {cert_path}: {exc}") from None


def _safe_text(text: str) -> str:
    """Show control characters (terminal escapes) as \\xNN so peer text cannot fake a prompt."""
    return "".join(
        ch if ch in "\n\t" or not (ord(ch) < 32 or 127 <= ord(ch) <= 159) else f"\\x{ord(ch):02x}"
        for ch in text
    )


def _print_env(env: Envelope) -> None:
    tag = f"{env.type}"
    if env.requires_ai:
        tag += ", ai"
    print(f"\n[{env.from_} -> {env.to} | {tag}] {_safe_text(env.body)}", flush=True)


class _ChatApproval:
    """Deliver a reply from the chat's stdin reader to the active local prompt.

    One prompt at a time across status probes and actions, so an answer always
    goes to the prompt the operator is reading.
    """

    def __init__(self) -> None:
        self._answer: asyncio.Future[str] | None = None
        self._prompt_lock = asyncio.Lock()

    async def confirm(self, request: Envelope, decision: Decision) -> bool:
        async with self._prompt_lock:
            return await ask_async(
                STATUS_PROBE, f"Reply 'ready' to {request.from_} in session {request.session}",
                [], True, decision, self._ask_line,
            )

    async def confirm_action(
        self, request: Envelope, decision: Decision, prepared: Prepared,
    ) -> bool:
        what = f"{prepared.what_happens} (session {request.session})"
        async with self._prompt_lock:
            return await ask_async(
                prepared.action, what, prepared.touches, True, decision, self._ask_line,
            )

    async def _ask_line(self, question: str) -> str:
        answer = asyncio.get_running_loop().create_future()
        self._answer = answer
        try:
            print(question, end="", flush=True)
            return await answer
        finally:
            self._answer = None

    def accept(self, line: str) -> bool:
        if self._answer is None or self._answer.done():
            return False
        self._answer.set_result(line)
        return True


# ---------- commands ----------

def cmd_keygen(args: argparse.Namespace) -> int:
    try:
        path = node_key_path(args.data, args.node)
        key = new_private_key()
        write_private_key(path, key, overwrite=args.force)
    except FileExistsError:
        print(f"Private key already exists at {path}. Use --force to replace it.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    public = public_hex(key)
    print(f"Private key saved to {path}")
    print(f"Node public key: {public}")
    print(f"arbiter add-node {args.node} --role ROLE --public {public}")
    return 0


def cmd_add_node(args: argparse.Namespace) -> int:
    try:
        KeyStore(_keys_path(args)).add(args.node, args.role, args.public, replace=args.replace)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Enrolled '{args.node}' as '{args.role}'. Restart the hub if it is running.")
    return 0


def cmd_remove_node(args: argparse.Namespace) -> int:
    try:
        KeyStore(_keys_path(args)).remove(args.node)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Removed '{args.node}'. Restart the hub if it is running.")
    return 0


def cmd_hub_key(args: argparse.Namespace) -> int:
    key = load_or_create_hub_key(args.data)
    print(f"Hub public key: {public_hex(key)}")
    print(f"Copy {Path(args.data) / HUB_PUBLIC_FILE} to each node's data folder.")
    return 0


def _enrollment_error(reason: str | Exception) -> int:
    print(f"Error: {reason}", file=sys.stderr)
    return 1


def cmd_invite(args: argparse.Namespace) -> int:
    data = Path(args.data)
    out = args.out if args.out is not None else data / "invite.json"
    try:
        fingerprint = write_invite(data, args.hub_url, out)
    except (OSError, ValueError, TypeError) as exc:
        return _enrollment_error(exc)
    print(f"Invite saved to {out}")
    print(f"Hub TLS certificate SHA-256 fingerprint: {fingerprint}")
    print(f"Hub safety code: {safety_code(fingerprint)}")
    return 0


def cmd_join(args: argparse.Namespace) -> int:
    data = Path(args.data)
    try:
        invite = load_invite(args.invite)
        check_join_paths(data, args.node, invite, replace_hub=args.replace_hub, force=args.force)
        print(f"Hub URL: {invite['hub_url']}")
        print(f"Hub safety code: {safety_code(invite['tls_fingerprint'])}")
        if not args.yes and not confirm_yes("Compare with the code from the hub. Match? Type yes: "):
            return _enrollment_error("join declined")
        request, fingerprint = write_join_request(
            data, args.node, invite, replace_hub=args.replace_hub, force=args.force,
        )
    except (OSError, ValueError, TypeError) as exc:
        return _enrollment_error(exc)
    print(f"Join request saved to {request}")
    print(f"Node key safety code: {safety_code(fingerprint)}")
    print("Carry the request to the hub's data folder and substitute the node's role for ROLE.")
    print(f"arbiter approve-join data/{request.name} --role ROLE")
    return 0


def cmd_approve_join(args: argparse.Namespace) -> int:
    try:
        request = load_join_request(args.file)
        validate_role(args.role)
        node = request["node"]
        store = KeyStore(_keys_path(args))
        if node in store.nodes and not args.replace:
            raise ValueError("node already enrolled. Use --replace to replace its enrollment")
        print(f"Node: {node}")
        print(f"Role: {args.role}")
        print(f"Node key safety code: {safety_code(request['key_fingerprint'])}")
        if not args.yes and not confirm_yes("Compare with the code from the node. Match? Type yes: "):
            return _enrollment_error("enrollment declined")
        store.add(node, args.role, request["node_public"], replace=args.replace)
    except (OSError, ValueError) as exc:
        return _enrollment_error(exc)
    print(f"Enrolled '{node}' as '{args.role}'. Restart the hub if it is running.")
    return 0


async def _check_connection(args: argparse.Namespace) -> int:
    from arbiter.client.node import HubRefused, Node

    data = Path(args.data)
    try:
        secure_websocket_host(args.url)
        key_path = node_key_path(data, args.node)
        key = read_private_key(key_path)
        hub_public = public_from_hex((data / HUB_PUBLIC_FILE).read_text(encoding="ascii").strip())
        ssl_context = client_ssl_context(data / TLS_CERT_FILE)
    except FileNotFoundError:
        return _enrollment_error("missing local node key or hub pins. Run arbiter join first")
    except (OSError, ValueError) as exc:
        return _enrollment_error(exc)

    node = Node(args.node, key, args.url, hub_public=hub_public, ssl_context=ssl_context)
    try:
        async with asyncio.timeout(5):
            await node.connect(timeout=5, check_only=True)
    except ssl.SSLCertVerificationError:
        return _enrollment_error("TLS pin mismatch or certificate is invalid for this URL")
    except FrameError as exc:
        return _enrollment_error(f"hub signing key or registration reply did not verify ({exc})")
    except HubRefused as exc:
        return _enrollment_error(_safe_text(str(exc)))
    except TimeoutError:
        return _enrollment_error("hub unreachable or registration timed out")
    except (OSError, WebSocketException):
        return _enrollment_error("hub unreachable or closed the connection during registration")
    finally:
        await node.close()

    pinned, = ssl_context.get_ca_certs(binary_form=True)
    fingerprint = hashlib.sha256(pinned).digest().hex(":")
    print(f"OK. Hub TLS certificate SHA-256 fingerprint: {fingerprint}")
    return 0


def cmd_check_connection(args: argparse.Namespace) -> int:
    return asyncio.run(_check_connection(args))


def cmd_hub_tls(args: argparse.Namespace) -> int:
    try:
        cert_path = create_hub_cert(args.data, args.name, overwrite=args.force)
    except FileExistsError as exc:
        print(f"TLS file already exists at {exc}. Use --force to replace the pair.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Hub TLS certificate saved to {cert_path}")
    print(f"Hub TLS certificate SHA-256 fingerprint: {cert_fingerprint(cert_path)}")
    print(f"Copy {TLS_CERT_FILE} to each node's data folder. Keep {TLS_KEY_FILE} on the hub.")
    return 0


def cmd_hub(args: argparse.Namespace) -> int:
    from arbiter.hub.server import Hub

    ssl_context = None
    scheme = "ws"
    if args.no_tls:
        if not is_loopback(args.host):
            raise SystemExit("--no-tls is only allowed on loopback")
    else:
        try:
            ssl_context = hub_ssl_context(args.data)
            fingerprint = cert_fingerprint(Path(args.data) / TLS_CERT_FILE)
        except (OSError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        scheme = "wss"
        print(f"Hub TLS certificate SHA-256 fingerprint: {fingerprint}")
    hub = Hub(args.data, host=args.host, port=args.port, ssl_context=ssl_context)
    host = f"[{args.host}]" if ":" in args.host else args.host
    print(f"Hub on {scheme}://{host}:{args.port}  data: {args.data}  (Ctrl+C to stop)")
    try:
        asyncio.run(hub.serve_forever())
    except KeyboardInterrupt:
        print("Hub stopped.")
    return 0


async def _chat(args: argparse.Namespace, read_line: Callable[[], str] | None = None) -> None:
    from arbiter.client.node import HubRefused, Node

    cert_path = _hub_cert_path(args)
    ssl_context = _client_ssl_context(cert_path)
    key = load_node_key(args.node, args.data)
    hub_public = load_hub_public(args.data)
    approval = _ChatApproval() if (args.respond_status or args.respond_actions) else None
    status_probe = None
    actions = None
    if approval is not None:
        from arbiter.log.chain import ChainLog
        from arbiter.policy.engine import PolicyEngine

        policy = PolicyEngine.from_files(args.scope, args.actions)
        if args.respond_status:
            from arbiter.client.status_probe import StatusProbe

            audit_path = Path(args.data) / f"status-probe-{uuid4().hex}.log.jsonl"
            status_probe = StatusProbe(policy, ChainLog(audit_path), approve=approval.confirm)
            print(f"Status probe audit: {audit_path}")
        if args.respond_actions:
            from arbiter.client.actions import ActionGate

            data = Path(args.data)
            audit_path = data / f"actions-{uuid4().hex}.log.jsonl"
            protected_paths = [
                data, node_key_path(data, args.node), data / HUB_IDENTITY_FILE, _keys_path(args),
                data / TLS_KEY_FILE, data / TLS_CERT_FILE, args.scope, args.actions,
            ]
            if cert_path is not None and cert_path != data / TLS_CERT_FILE:
                protected_paths.append(cert_path)
            actions = ActionGate(
                policy, ChainLog(audit_path), approve=approval.confirm_action,
                protected_paths=protected_paths,
            )
            print(f"Action audit: {audit_path}")

    node = Node(
        args.node, key, args.url, on_message=_print_env, hub_public=hub_public,
        status_probe=status_probe, actions=actions, ssl_context=ssl_context,
    )
    await node.connect()
    to = args.to
    print(f"Connected as {args.node}. Sending to {to}.")
    print("/to NODE  /ai TEXT  /hs TEXT  /status  /do ACTION JSON  /quit")
    read_line = read_line or sys.stdin.readline
    try:
        while True:
            line = await asyncio.to_thread(read_line)
            if not line:
                break
            line = line.strip()
            if line == "/quit":
                break
            if approval is not None and approval.accept(line):
                continue
            if not line:
                continue
            if line.startswith("/to "):
                to = line[4:].strip()
                print(f"now sending to {to}")
                continue
            kw: dict = {}
            if line.startswith("/ai "):
                line, kw = line[4:], {"requires_ai": True}
            elif line.startswith("/hs "):
                line, kw = line[4:], {"type": "handshake", "intent": "handshake"}
            elif line == "/status":
                line, kw = "", {"type": "status", "intent": STATUS_PROBE}
            elif line.startswith("/do "):
                action, _, arguments = line[4:].strip().partition(" ")
                line = arguments.strip() or "{}"
                kw = {"type": "task", "intent": ACTION_PREFIX + action}
            try:
                await node.send(to, line, session=args.session, **kw)
            except HubRefused as exc:
                print(f"refused by hub: {exc}")
            except (ConnectionClosed, OSError, ValueError) as exc:
                print(f"error: {exc}")
    finally:
        await node.close()


def cmd_chat(args: argparse.Namespace) -> int:
    try:
        asyncio.run(_chat(args))
    except KeyboardInterrupt:
        pass
    return 0


async def _send(args: argparse.Namespace) -> int:
    from arbiter.client.node import HubRefused, Node

    ssl_context = _client_ssl_context(_hub_cert_path(args))
    key = load_node_key(args.node, args.data)
    async with Node(
        args.node, key, args.url, hub_public=load_hub_public(args.data), ssl_context=ssl_context,
    ) as node:
        try:
            env = await node.send(
                args.to, args.text, type=args.type, intent=args.intent,
                session=args.session, requires_ai=args.ai,
            )
        except HubRefused as exc:
            print(f"refused by hub: {exc}")
            return 2
    print(f"stored by hub: {env.id}")
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    return asyncio.run(_send(args))


async def _agent(args: argparse.Namespace) -> None:
    from arbiter.agents.base import EchoStubAgent
    from arbiter.agents.runner import AgentRunner

    ssl_context = _client_ssl_context(_hub_cert_path(args))
    key = load_node_key(args.node, args.data)
    runner = AgentRunner(
        args.node, key, args.url, EchoStubAgent(), hub_public=load_hub_public(args.data),
        ssl_context=ssl_context,
    )
    await runner.start()
    print(f"Agent {args.node} sleeping. Wakes only on requires_ai chat/task. Ctrl+C to stop.")
    try:
        last = (0, 0)
        while True:
            await asyncio.sleep(1)
            now = (runner.wakes, runner.skipped)
            if now != last:
                print(f"wakes={runner.wakes} skipped (no AI needed)={runner.skipped}", flush=True)
                last = now
    finally:
        await runner.stop()


def cmd_agent(args: argparse.Namespace) -> int:
    try:
        asyncio.run(_agent(args))
    except KeyboardInterrupt:
        pass
    return 0


def cmd_verify_log(args: argparse.Namespace) -> int:
    from arbiter.log.chain import verify_chain

    ok, line, reason = verify_chain(args.path)
    print(("OK: " if ok else f"BROKEN at line {line}: ") + reason)
    return 0 if ok else 1


def cmd_kill(args: argparse.Namespace) -> int:
    p = Path(args.data) / "KILL"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("frozen by arbiter kill\n", encoding="utf-8")
    print(f"Hub frozen. All messages refused until: arbiter unkill  ({p})")
    return 0


def cmd_unkill(args: argparse.Namespace) -> int:
    p = Path(args.data) / "KILL"
    p.unlink(missing_ok=True)
    print("Hub unfrozen.")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from arbiter.ui.server import run_ui_server

    return run_ui_server(
        Path(args.data),
        port=int(args.port),
        open_browser=not bool(args.no_browser),
    )


def cmd_policy_check(args: argparse.Namespace) -> int:
    from arbiter.policy.engine import PolicyEngine

    eng = PolicyEngine.from_files(args.scope, args.actions)
    d = eng.check(args.role, args.action, target=args.target,
                  paths=args.path or [], services=args.service or [])
    verdict = "ALLOW" if d.allowed else "DENY"
    extra = ""
    if d.allowed:
        extra = " (second confirm)" if d.needs_second_confirm else (
            " (needs approval)" if d.needs_approval else "")
    print(f"{verdict}: {d.reason}{extra}")
    return 0 if d.allowed else 1


def cmd_exercise(args: argparse.Namespace) -> int:
    import json

    from arbiter.exercise import (
        ExerciseConfig,
        list_exercise_cases,
        review_exercise_audit,
        run_exercise,
    )

    if args.list:
        print(json.dumps(list_exercise_cases(), indent=2))
        return 0
    if args.audit_review:
        summary = review_exercise_audit(args.audit_review)
        print(json.dumps(summary, indent=2))
        return 0 if summary["chain_valid"] else 1
    if args.run:
        if not args.workspace:
            raise SystemExit("--workspace is required when using --run")
        try:
            cfg = ExerciseConfig(host=args.host)
            report = run_exercise(args.workspace, config=cfg, reset=True)
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        print(json.dumps(
            {
                "session": report["session"],
                "audit_log": report["audit_log"],
                "chain_valid": report["audit_summary"]["chain_valid"],
                "outcome_counts": report["audit_summary"]["outcome_counts"],
            },
            indent=2,
        ))
        return 0 if report["audit_summary"]["chain_valid"] else 1
    raise SystemExit("Specify --list, --run --workspace DIR, or --audit-review LOG_PATH")


def cmd_reference_plan(args: argparse.Namespace) -> int:
    import json

    from arbiter.reference_plan import review_file

    try:
        print(json.dumps(review_file(args.file), indent=2))
        return 0
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        # Do not echo paths, scope, or contents from rejected local input.
        print("Reference plan rejected. Verify the file, scope and route in Jarvis.", file=sys.stderr)
        return 1


# ---------- parser ----------

def _default_cfg(name: str) -> str:
    real = Path("config") / f"{name}.yaml"
    return str(real if real.exists() else Path("config") / f"{name}.example.yaml")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="arbiter", description="Arbiter prototype hub and client.")
    p.add_argument("--data", default="data", help="data folder (keys, store, log)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("keygen", help="create a node private key on this node")
    s.add_argument("node")
    s.add_argument("--force", action="store_true", help="replace an existing private key")
    s.set_defaults(func=cmd_keygen)

    s = sub.add_parser("add-node", help="enroll a node public key on the hub")
    s.add_argument("node")
    s.add_argument("--role", required=True)
    s.add_argument("--public", required=True, help="node public key in hex")
    s.add_argument("--replace", action="store_true", help="replace an existing enrollment")
    s.set_defaults(func=cmd_add_node)

    s = sub.add_parser("remove-node", help="remove an enrollment from the hub")
    s.add_argument("node")
    s.set_defaults(func=cmd_remove_node)

    sub.add_parser("hub-key", help="create or print the hub public key").set_defaults(func=cmd_hub_key)

    s = sub.add_parser("hub-tls", help="create the hub TLS certificate and key")
    s.add_argument("--name", action="append", required=True, help="DNS name or IP address for TLS")
    s.add_argument("--force", action="store_true", help="replace the existing certificate and key")
    s.set_defaults(func=cmd_hub_tls)

    s = sub.add_parser("invite", help="write a public hub invite")
    s.add_argument("--hub-url", required=True, help="wss:// URL for nodes to reach the hub")
    s.add_argument("--out", type=Path, help="output file (default: invite.json in the data folder)")
    s.set_defaults(func=cmd_invite)

    s = sub.add_parser("join", help="pin the invited hub and create a local node key")
    s.add_argument("node")
    s.add_argument("--invite", required=True, type=Path)
    s.add_argument("--force", action="store_true", help="replace an existing node private key")
    s.add_argument("--replace-hub", action="store_true", help="replace existing hub pins")
    s.add_argument("--yes", action="store_true", help="skip safety code confirmation (tests only)")
    s.set_defaults(func=cmd_join)

    s = sub.add_parser("approve-join", help="enroll a public key from a node join request")
    s.add_argument("file", type=Path)
    s.add_argument("--role", required=True)
    s.add_argument("--replace", action="store_true", help="replace an existing enrollment")
    s.add_argument("--yes", action="store_true", help="skip safety code confirmation (tests only)")
    s.set_defaults(func=cmd_approve_join)

    s = sub.add_parser("check-connection", help="check a node's pinned TLS connection to the hub")
    s.add_argument("node")
    s.add_argument("--url", default=DEFAULT_URL)
    s.set_defaults(func=cmd_check_connection)

    s = sub.add_parser("hub", help="run the hub")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-tls", action="store_true", help="allow plain WebSockets on loopback only")
    s.set_defaults(func=cmd_hub)

    for name, func, helptext in (("chat", cmd_chat, "interactive chat"),
                                 ("send", cmd_send, "send one message")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("node")
        s.add_argument("--to", required=True)
        s.add_argument("--url", default=DEFAULT_URL)
        s.add_argument("--session", default="default")
        if name == "send":
            s.add_argument("text")
            s.add_argument("--ai", action="store_true", help="set requires_ai (wakes agents)")
            s.add_argument("--type", default="chat")
            s.add_argument("--intent", default="say")
        else:
            s.add_argument("--respond-status", action="store_true", help="enable local status probes")
            s.add_argument(
                "--respond-actions", action="store_true",
                help="answer action requests, checked by local policy and approval",
            )
            s.add_argument("--scope", default=_default_cfg("scope"))
            s.add_argument("--actions", default=_default_cfg("actions"))
        s.set_defaults(func=func)

    s = sub.add_parser("agent", help="run the wake-on-message stub agent")
    s.add_argument("node")
    s.add_argument("--url", default=DEFAULT_URL)
    s.set_defaults(func=cmd_agent)

    s = sub.add_parser("verify-log", help="check the log hash chain")
    s.add_argument("path", nargs="?", default="data/hub.log.jsonl")
    s.set_defaults(func=cmd_verify_log)

    sub.add_parser("kill", help="freeze the hub").set_defaults(func=cmd_kill)
    sub.add_parser("unkill", help="unfreeze the hub").set_defaults(func=cmd_unkill)

    s = sub.add_parser("ui", help="open the local loopback web control plane on a dynamic port")
    s.add_argument("--port", type=int, default=0, help="0 chooses a random ephemeral loopback port (default)")
    s.add_argument("--no-browser", action="store_true", help="do not open an app window automatically")
    s.set_defaults(func=cmd_ui)

    s = sub.add_parser("reference-plan", help="review one local Jarvis route plan; never dispatch")
    s.add_argument("file", type=Path)
    s.set_defaults(func=cmd_reference_plan)

    s = sub.add_parser("policy-check", help="ask the policy engine about an action")
    s.add_argument("role")
    s.add_argument("action")
    s.add_argument("--target")
    s.add_argument("--path", action="append")
    s.add_argument("--service", action="append")
    s.add_argument("--scope", default=_default_cfg("scope"))
    s.add_argument("--actions", default=_default_cfg("actions"))
    s.set_defaults(func=cmd_policy_check)

    s = sub.add_parser("exercise", help="run loopback-only synthetic comm-integrity teaching cases")
    s.add_argument("--list", action="store_true", help="list the synthetic teaching cases")
    s.add_argument("--run", action="store_true", help="run the exercise in an isolated workspace")
    s.add_argument("--workspace", help="isolated output directory for --run")
    s.add_argument("--host", default="127.0.0.1", help="loopback host only (default: 127.0.0.1)")
    s.add_argument("--audit-review", help="verify and summarize an exercise audit JSONL file")
    s.set_defaults(func=cmd_exercise)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
