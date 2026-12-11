import asyncio
import hashlib
import ipaddress
import json
import os
import ssl
import stat
from unittest.mock import Mock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidMessage

from arbiter.cli import build_parser, cmd_hub, main
from arbiter.client.node import HubRefused, Node
from arbiter.hub.auth import enroll_local
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key
from arbiter.tls import (
    TLS_CERT_FILE,
    TLS_KEY_FILE,
    cert_fingerprint,
    client_ssl_context,
    create_hub_cert,
    hub_ssl_context,
)


def make_tls_hub(data, name="127.0.0.1"):
    cert = create_hub_cert(data, [name])
    keys = {node: enroll_local(data, node, "test") for node in ("node-a", "node-b")}
    return Hub(data, port=0, ssl_context=hub_ssl_context(data)), cert, keys


def assert_no_register(hub):
    events = [json.loads(line)["event"]["event"] for line in
              (hub.data / "hub.log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events == ["hub_start", "hub_stop"]


def test_wss_registers_sends_and_receives_with_pinned_cert(tmp_path):
    async def go():
        hub, cert, keys = make_tls_hub(tmp_path / "data")
        await hub.start()
        try:
            context = client_ssl_context(cert)
            assert context.get_ca_certs(binary_form=True) == [
                x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(Encoding.DER),
            ]
            url = f"wss://127.0.0.1:{hub.port}"
            inbox = asyncio.Queue()
            a = Node("node-a", keys["node-a"], url, hub_public=hub.public_key, ssl_context=context)
            b = Node(
                "node-b", keys["node-b"], url, on_message=inbox.put_nowait,
                hub_public=hub.public_key, ssl_context=context,
            )
            async with a, b:
                assert a.ws.transport.get_extra_info("ssl_object").version() == "TLSv1.3"
                sent = await a.send("node-b", "over TLS")
                assert await asyncio.wait_for(inbox.get(), 3) == sent
                assert hub.store.has(sent.id)
                hub.kill_file.touch()
                with pytest.raises(HubRefused, match="hub frozen"):
                    await a.send("node-b", "frozen")
        finally:
            await hub.stop()

    asyncio.run(go())


@pytest.mark.parametrize("problem", ["wrong-pin", "wrong-san"])
def test_tls_certificate_refused_before_register(tmp_path, problem):
    async def go():
        name = "localhost" if problem == "wrong-san" else "127.0.0.1"
        hub, cert, keys = make_tls_hub(tmp_path / "hub" / "data", name)
        if problem == "wrong-pin":
            cert = create_hub_cert(tmp_path / "other" / "data", [name])
        await hub.start()
        try:
            node = Node(
                "node-a", keys["node-a"], f"wss://127.0.0.1:{hub.port}",
                hub_public=hub.public_key, ssl_context=client_ssl_context(cert),
            )
            with pytest.raises(ssl.SSLCertVerificationError):
                await node.connect()
            assert node.ws is None
        finally:
            await hub.stop()
        assert_no_register(hub)

    asyncio.run(go())


def test_plain_ws_connection_to_tls_hub_fails_before_register(tmp_path):
    async def go():
        hub, _, _ = make_tls_hub(tmp_path / "data")
        await hub.start()
        try:
            with pytest.raises((OSError, InvalidMessage)):
                async with connect(f"ws://127.0.0.1:{hub.port}", open_timeout=3):
                    pytest.fail("plain WebSocket connected to the TLS hub")
        finally:
            await hub.stop()
        assert_no_register(hub)

    asyncio.run(go())


@pytest.mark.parametrize(("url", "message"), [
    ("ws://192.0.2.1:8765", "plain ws is only allowed on loopback"),
    ("wss://127.0.0.1:8765", "wss requires an SSL context"),
])
def test_node_refuses_invalid_transport_before_connecting(monkeypatch, url, message):
    connect = Mock()
    monkeypatch.setattr("arbiter.client.node.connect", connect)
    key = new_private_key()
    node = Node("node-a", key, url, hub_public=key.public_key())
    with pytest.raises(ValueError, match=message):
        asyncio.run(node.connect())
    connect.assert_not_called()


def test_cli_refuses_plain_ws_for_non_loopback_hub_before_binding(monkeypatch):
    hub = Mock()
    monkeypatch.setattr("arbiter.hub.server.Hub", hub)
    args = build_parser().parse_args(["hub", "--no-tls", "--host", "0.0.0.0"])
    with pytest.raises(SystemExit, match="--no-tls is only allowed on loopback"):
        cmd_hub(args)
    hub.assert_not_called()


def test_cli_hub_starts_with_tls_by_default(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    args = build_parser().parse_args(["--data", str(data), "hub"])
    with pytest.raises(SystemExit, match="run arbiter hub-tls --name NAME"):
        cmd_hub(args)
    cert = create_hub_cert(data, ["127.0.0.1"])
    started = []

    async def serve_forever(hub):
        started.append(hub.ssl_context)
        hub.store.close()

    monkeypatch.setattr(Hub, "serve_forever", serve_forever)
    assert cmd_hub(args) == 0
    assert len(started) == 1 and started[0].minimum_version == ssl.TLSVersion.TLSv1_3
    output = capsys.readouterr().out
    assert "wss://127.0.0.1:8765" in output
    assert cert_fingerprint(cert) in output


@pytest.mark.parametrize("command", [
    ["chat", "node-a", "--to", "node-b"],
    ["send", "node-a", "--to", "node-b", "hello"],
    ["agent", "node-a"],
])
def test_cli_clients_require_a_pinned_certificate_by_default(tmp_path, monkeypatch, command):
    monkeypatch.delenv("ARBITER_HUB_CERT", raising=False)
    with pytest.raises(SystemExit, match="No pinned hub certificate"):
        main(["--data", str(tmp_path / "data"), *command])


def test_hub_certificate_extensions_and_overwrite(tmp_path):
    data = tmp_path / "data"
    cert_path = create_hub_cert(data, ["localhost", "127.0.0.1", "hub.example", "::1"])
    key_path = data / TLS_KEY_FILE
    original_cert, original_key = cert_path.read_bytes(), key_path.read_bytes()
    assert cert_path == data / TLS_CERT_FILE
    cert = x509.load_pem_x509_certificate(original_cert)
    assert cert.subject == cert.issuer
    assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "arbiter-hub"
    assert cert.public_key().curve.name == "secp256r1"
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == ["localhost", "hub.example"]
    assert san.get_values_for_type(x509.IPAddress) == [
        ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1"),
    ]
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value == (
        x509.BasicConstraints(ca=True, path_length=0)
    )
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.digital_signature and usage.key_cert_sign
    eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(eku) == [ExtendedKeyUsageOID.SERVER_AUTH]
    expected_fingerprint = hashlib.sha256(cert.public_bytes(Encoding.DER)).digest().hex(":")
    assert cert_fingerprint(cert_path) == expected_fingerprint
    with pytest.raises(FileExistsError):
        create_hub_cert(data, ["127.0.0.1"])
    assert cert_path.read_bytes() == original_cert
    assert key_path.read_bytes() == original_key
    assert create_hub_cert(data, ["127.0.0.1"], overwrite=True) == cert_path
    assert cert_path.read_bytes() != original_cert
    assert key_path.read_bytes() != original_key
    assert hub_ssl_context(data).minimum_version == ssl.TLSVersion.TLSv1_3


def test_client_trust_store_refuses_multiple_certificates(tmp_path):
    first = create_hub_cert(tmp_path / "first" / "data", ["127.0.0.1"])
    second = create_hub_cert(tmp_path / "second" / "data", ["127.0.0.1"])
    first.write_bytes(first.read_bytes() + second.read_bytes())
    with pytest.raises(ValueError, match="expected exactly one pinned hub certificate"):
        client_ssl_context(first)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits do not describe Windows ACLs")
def test_hub_tls_private_key_has_no_group_or_other_permissions(tmp_path):
    data = tmp_path / "data"
    create_hub_cert(data, ["127.0.0.1"])
    assert stat.S_IMODE((data / TLS_KEY_FILE).stat().st_mode) & 0o077 == 0


# ---- added after the T15b cross-check ----

def _weakened(tmp_path, change):
    from arbiter.tls import client_ssl_context, create_hub_cert

    cert = create_hub_cert(tmp_path / "hub", ["127.0.0.1"])
    ctx = client_ssl_context(cert)
    change(ctx, cert)
    return ctx


@pytest.mark.parametrize("name,change", [
    ("tls12", lambda c, _p: setattr(c, "minimum_version", ssl.TLSVersion.TLSv1_2)),
    ("no-hostname", lambda c, _p: setattr(c, "check_hostname", False)),
    ("system-cas", lambda c, _p: c.load_default_certs()),
])
def test_node_refuses_a_weakened_ssl_context(tmp_path, name, change):
    ctx = _weakened(tmp_path, change)
    if name == "system-cas" and len(ctx.get_ca_certs()) == 1:
        pytest.skip("no system CAs on this machine")
    node = Node("node-a", new_private_key(), "wss://127.0.0.1:1", hub_public=new_private_key().public_key(),
                ssl_context=ctx)
    with pytest.raises(ValueError, match="must pin exactly one hub certificate"):
        asyncio.run(node.connect())


def test_node_refuses_default_system_context(tmp_path):
    node = Node("node-a", new_private_key(), "wss://127.0.0.1:1",
                hub_public=new_private_key().public_key(), ssl_context=ssl.create_default_context())
    with pytest.raises(ValueError, match="must pin exactly one hub certificate"):
        asyncio.run(node.connect())


def test_pinned_client_context_requires_tls13(tmp_path):
    from arbiter.tls import client_ssl_context, create_hub_cert

    ctx = client_ssl_context(create_hub_cert(tmp_path, ["127.0.0.1"]))
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert ctx.hostname_checks_common_name is False


@pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.10"])
def test_hub_class_refuses_plaintext_off_loopback(tmp_path, host):
    with pytest.raises(ValueError, match="must use TLS"):
        Hub(tmp_path, host=host, port=0)


def test_tls12_client_is_refused_by_hub(tmp_path):
    from arbiter.tls import create_hub_cert, hub_ssl_context

    async def go():
        create_hub_cert(tmp_path, ["127.0.0.1"])
        hub = Hub(tmp_path, port=0, ssl_context=hub_ssl_context(tmp_path))
        await hub.start()
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_verify_locations(tmp_path / "hub-tls.crt")
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
            with pytest.raises((ssl.SSLError, OSError)):
                async with connect(f"wss://127.0.0.1:{hub.port}", ssl=ctx):
                    pass
        finally:
            await hub.stop()

    asyncio.run(go())
