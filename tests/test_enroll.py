import asyncio
import hashlib
import io
import json
import shutil

import pytest

from arbiter.cli import main
from arbiter.client.node import Node
from arbiter.hub.auth import HUB_PUBLIC_FILE, KeyStore, node_key_path
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key, public_hex, read_private_key
from arbiter.tls import (
    TLS_CERT_FILE,
    cert_fingerprint,
    client_ssl_context,
    create_hub_cert,
    hub_ssl_context,
)

NODE = "new-node"
URL = "wss://127.0.0.1:8765"


def cli(data, *args):
    return main(["--data", str(data), *(str(arg) for arg in args)])


@pytest.fixture
def folders(tmp_path, monkeypatch):
    hub, node = tmp_path / "hub" / "data", tmp_path / "node" / "data"
    for var in ("ARBITER_KEY", "ARBITER_HUB_KEY", "ARBITER_HUB_CERT"):
        monkeypatch.delenv(var, raising=False)
    assert cli(hub, "hub-key") == 0
    assert cli(hub, "hub-tls", "--name", "127.0.0.1") == 0
    return hub, node


def invite(hub, url=URL):
    assert cli(hub, "invite", "--hub-url", url) == 0
    return hub / "invite.json"


def join(node, file):
    assert cli(node, "join", NODE, "--invite", file, "--yes") == 0
    return node / f"join-{NODE}.json"


def approve(hub, request):
    assert cli(hub, "approve-join", request, "--role", "client", "--yes") == 0


def short_code(fingerprint):
    return fingerprint[:29]  # 10 bytes


def change_json(path, **fields):
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_enrollment_round_trip_with_live_tls_hub(folders, monkeypatch, capsys):
    hub_data, node_data = folders
    monkeypatch.setattr("sys.stdin", io.StringIO("yes\nyes\n"))
    peer_key = new_private_key()
    KeyStore(hub_data / "keys.json").add("peer", "client", public_hex(peer_key))

    async def run():
        hub = Hub(hub_data, port=0, ssl_context=hub_ssl_context(hub_data))
        await hub.start()
        try:
            port = hub.port
            url = f"wss://127.0.0.1:{port}"
            hub_invite = invite(hub_data, url)
            node_data.mkdir(parents=True)
            node_invite = node_data / hub_invite.name
            shutil.copyfile(hub_invite, node_invite)
            assert cli(node_data, "join", NODE, "--invite", node_invite) == 0
            node_request = node_data / f"join-{NODE}.json"
            hub_request = hub_data / node_request.name
            shutil.copyfile(node_request, hub_request)
            assert cli(hub_data, "approve-join", hub_request, "--role", "client") == 0
            assert KeyStore(hub_data / "keys.json").role(NODE) == "client"
            assert await asyncio.to_thread(
                cli, node_data, "check-connection", NODE, "--url", url,
            ) == 1
        finally:
            await hub.stop()

        hub = Hub(hub_data, port=port, ssl_context=hub_ssl_context(hub_data))
        await hub.start()
        try:
            assert await asyncio.to_thread(
                cli, node_data, "check-connection", NODE, "--url", url,
            ) == 0
            assert hub.store.counts() == {"messages": 1, "pending": 0}
            assert hub.conns == {}
            inbox = asyncio.Queue()
            async with Node(
                "peer", peer_key, url, on_message=inbox.put_nowait, hub_public=hub.public_key,
                ssl_context=client_ssl_context(hub_data / TLS_CERT_FILE),
            ):
                assert await asyncio.to_thread(
                    cli, node_data, "send", NODE, "hello over TLS", "--to", "peer", "--url", url,
                ) == 0
                message = await asyncio.wait_for(inbox.get(), 3)
                assert (message.from_, message.body) == (NODE, "hello over TLS")
        finally:
            await hub.stop()
        return hub_invite, node_invite, node_request, hub_request

    transfers = asyncio.run(run())
    captured = capsys.readouterr()
    output = captured.out + captured.err
    fingerprint = cert_fingerprint(hub_data / TLS_CERT_FILE)
    node_public = public_hex(read_private_key(node_key_path(node_data, NODE)))
    key_fingerprint = hashlib.sha256(bytes.fromhex(node_public)).digest().hex(":")
    assert output.count(f"Hub safety code: {short_code(fingerprint)}") == 2
    assert output.count(f"Node key safety code: {short_code(key_fingerprint)}") == 2
    assert f"arbiter approve-join data/join-{NODE}.json --role ROLE" in output
    assert "Restart the hub" in output
    assert "not enrolled" in output
    assert f"OK. Hub TLS certificate SHA-256 fingerprint: {fingerprint}" in output
    assert output.count("Type yes:") == 2
    assert json.loads(transfers[-1].read_bytes())["node_public"] == node_public
    private = node_key_path(node_data, NODE).read_text(encoding="ascii").strip()
    assert private not in output
    assert not node_key_path(hub_data, NODE).exists()
    for file in [*transfers, *(p for p in hub_data.rglob("*") if p.is_file())]:
        content = file.read_bytes()
        assert private.encode() not in content
        assert bytes.fromhex(private) not in content


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("tls_cert", "swapped", "certificate fingerprint"),
    ("tls_cert", "bad PEM", "one PEM hub TLS certificate"),
    ("tls_fingerprint", "00:" * 31 + "00", "certificate fingerprint"),
    ("hub_url", "ws://127.0.0.1", "must use wss"),
    ("hub_url", "wss://localhost", "no SAN"),
    ("hub_url", "wss://127.0.0.1:8766", "invite signature"),
    ("hub_url", "wss://user:pass@127.0.0.1", "no credentials"),
    ("hub_public", "bad key", "invalid hub Ed25519 public key"),
    ("hub_public", "other key", "invite signature"),
    ("version", True, "unsupported enrollment file version"),
    ("created_at", "yesterday", "invalid enrollment creation time"),
])
def test_join_rejects_tampered_invite(folders, tmp_path, capsys, field, value, reason):
    hub, node = folders
    file = invite(hub)
    if value == "swapped":
        cert = create_hub_cert(tmp_path / "other" / "data", ["127.0.0.1"])
        value = cert.read_text(encoding="ascii")
    elif value == "other key":
        value = public_hex(new_private_key())
    change_json(file, **{field: value})
    assert cli(node, "join", NODE, "--invite", file, "--yes") == 1
    assert reason in capsys.readouterr().err
    assert not node.exists()


def test_invite_custom_output_preserves_existing_files(folders, capsys):
    hub, _ = folders
    custom = hub / "lab-invite.json"
    assert cli(hub, "invite", "--hub-url", URL, "--out", custom) == 0
    data = custom.read_bytes()
    assert cli(hub, "invite", "--hub-url", URL, "--out", custom) == 1
    assert "output already exists" in capsys.readouterr().err
    assert custom.read_bytes() == data
    assert not (hub / "invite.json").exists()


def test_declining_either_prompt_leaves_disk_unchanged(folders, monkeypatch, capsys):
    hub, node = folders
    file = invite(hub)
    monkeypatch.setattr("sys.stdin", io.StringIO("no\nno\n"))
    assert cli(node, "join", NODE, "--invite", file) == 1
    assert not node.exists()
    request = join(node, file)
    assert cli(hub, "approve-join", request, "--role", "client") == 1
    assert not (hub / "keys.json").exists()
    output = capsys.readouterr().err
    assert "join declined" in output
    assert "enrollment declined" in output


@pytest.mark.parametrize("pin", [HUB_PUBLIC_FILE, TLS_CERT_FILE])
def test_join_requires_explicit_hub_pin_replacement(folders, tmp_path, pin, capsys):
    hub, node = folders
    node.mkdir(parents=True)
    if pin == TLS_CERT_FILE:
        cert = create_hub_cert(tmp_path / "other" / "data", ["127.0.0.1"])
        shutil.copyfile(cert, node / pin)
    else:
        (node / pin).write_text(public_hex(new_private_key()), encoding="ascii")
    before = (node / pin).read_bytes()
    file = invite(hub)
    assert cli(node, "join", NODE, "--invite", file, "--yes") == 1
    assert "--replace-hub" in capsys.readouterr().err
    assert (node / pin).read_bytes() == before
    assert not node_key_path(node, NODE).exists()
    assert cli(node, "join", NODE, "--invite", file, "--yes", "--replace-hub") == 0
    assert (node / pin).read_bytes() != before


def test_join_requires_force_to_replace_node_key(folders, capsys):
    hub, node = folders
    file = invite(hub)
    request = join(node, file)
    key = node_key_path(node, NODE)
    before = key.read_bytes(), request.read_bytes()
    assert cli(node, "join", NODE, "--invite", file, "--yes") == 1
    assert "--force" in capsys.readouterr().err
    assert (key.read_bytes(), request.read_bytes()) == before
    assert cli(node, "join", NODE, "--invite", file, "--yes", "--force") == 0
    assert key.read_bytes() != before[0]
    assert request.read_bytes() != before[1]


def test_join_refuses_to_create_node_key_in_hub_data(folders, capsys):
    hub, _ = folders
    file = invite(hub)
    assert cli(hub, "join", NODE, "--invite", file, "--yes") == 1
    assert "this data folder belongs to a hub" in capsys.readouterr().err
    assert not (hub / "node-keys").exists()
    assert not (hub / f"join-{NODE}.json").exists()


def test_failed_key_write_restores_existing_node_files(folders, monkeypatch):
    hub, node = folders
    file = invite(hub)
    request = join(node, file)
    paths = [node / HUB_PUBLIC_FILE, node / TLS_CERT_FILE, request, node_key_path(node, NODE)]
    before = [path.read_bytes() for path in paths]

    def fail(*args, **kwargs):
        raise PermissionError("cannot publish private key")

    monkeypatch.setattr("arbiter.enroll.write_private_key", fail)
    assert cli(node, "join", NODE, "--invite", file, "--yes", "--force") == 1
    assert [path.read_bytes() for path in paths] == before
    assert not (node / ".join-setup").exists()


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("node", "other-node", "join request signature"),
    ("node", "hub", "bad node id"),
    ("node_public", "f" * 64, "node public key fingerprint"),
    ("key_fingerprint", "00", "node public key fingerprint"),
])
def test_approve_rejects_tampered_join_request(folders, capsys, field, value, reason):
    hub, node = folders
    request = join(node, invite(hub))
    change_json(request, **{field: value})
    assert cli(hub, "approve-join", request, "--role", "client", "--yes") == 1
    assert reason in capsys.readouterr().err
    assert not (hub / "keys.json").exists()


def test_approve_requires_explicit_replacement(folders, capsys):
    hub, node = folders
    request = join(node, invite(hub))
    approve(hub, request)
    capsys.readouterr()
    assert cli(hub, "approve-join", request, "--role", "other", "--yes") == 1
    out = capsys.readouterr()
    assert "Use --replace" in out.err
    assert "safety code" not in out.out  # refused before asking the human
    assert KeyStore(hub / "keys.json").role(NODE) == "client"
    assert cli(hub, "approve-join", request, "--role", "other", "--replace", "--yes") == 0
    assert KeyStore(hub / "keys.json").role(NODE) == "other"


@pytest.mark.parametrize(("problem", "reason"), [
    ("cert", "TLS pin mismatch"),
    ("not-enrolled", "node not enrolled or wrong node key"),
    ("wrong-node-key", "node not enrolled or wrong node key"),
    ("wrong-hub-key", "hub signing key"),
    ("frozen", "hub frozen"),
    ("unreachable", "hub unreachable"),
])
def test_check_connection_reports_refusal(folders, capsys, problem, reason):
    hub_data, node_data = folders
    request = join(node_data, invite(hub_data))
    if problem != "not-enrolled":
        approve(hub_data, request)
    if problem == "cert":
        assert cli(hub_data, "hub-tls", "--name", "127.0.0.1", "--force") == 0
    if problem == "wrong-node-key":
        KeyStore(hub_data / "keys.json").add(NODE, "client", public_hex(new_private_key()), replace=True)
    if problem == "wrong-hub-key":
        (node_data / HUB_PUBLIC_FILE).write_text(public_hex(new_private_key()), encoding="ascii")

    async def run():
        hub = Hub(hub_data, port=0, ssl_context=hub_ssl_context(hub_data))
        await hub.start()
        if problem == "frozen":
            assert cli(hub_data, "kill") == 0
        if problem == "unreachable":
            await hub.stop()
        try:
            assert await asyncio.to_thread(
                cli, node_data, "check-connection", NODE, "--url", f"wss://127.0.0.1:{hub.port}",
            ) == 1
            if problem in {"cert", "not-enrolled", "wrong-node-key", "frozen"}:
                assert hub.store.counts() == {"messages": 0, "pending": 0}
        finally:
            if problem != "unreachable":
                await hub.stop()

    asyncio.run(run())
    assert reason in capsys.readouterr().err


def test_connection_check_does_not_replace_an_active_session(folders):
    hub_data, node_data = folders
    approve(hub_data, join(node_data, invite(hub_data)))

    async def run():
        hub = Hub(hub_data, port=0, ssl_context=hub_ssl_context(hub_data))
        await hub.start()
        try:
            url = f"wss://127.0.0.1:{hub.port}"
            async with Node(
                NODE, read_private_key(node_key_path(node_data, NODE)), url,
                hub_public=hub.public_key, ssl_context=client_ssl_context(node_data / TLS_CERT_FILE),
            ):
                registered = hub.conns[NODE]
                assert await asyncio.to_thread(
                    cli, node_data, "check-connection", NODE, "--url", url,
                ) == 0
                assert hub.conns[NODE] is registered
        finally:
            await hub.stop()

    asyncio.run(run())


def test_existing_store_instances_keep_newer_enrollments(tmp_path):
    path = tmp_path / "data" / "keys.json"
    first, second = KeyStore(path), KeyStore(path)
    first.add("first", "client", public_hex(new_private_key()))
    second.add("second", "client", public_hex(new_private_key()))
    assert KeyStore(path).all_nodes() == ["first", "second"]


def test_keystore_refuses_edit_while_locked(tmp_path):
    path = tmp_path / "data" / "keys.json"
    store = KeyStore(path)
    store.add("first", "client", public_hex(new_private_key()))
    path.with_suffix(".lock").mkdir()
    with pytest.raises(ValueError, match="enrollment edit is active"):
        store.add("second", "client", public_hex(new_private_key()))
    with pytest.raises(ValueError, match="enrollment edit is active"):
        store.remove("first")
    assert KeyStore(path).all_nodes() == ["first"]


def test_node_refuses_other_cert_issued_by_pinned_key(folders, tmp_path):
    """The pin is one exact certificate, not a CA for anything its key signs."""
    from datetime import UTC, datetime, timedelta
    from ipaddress import ip_address

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    from arbiter.tls import TLS_KEY_FILE

    hub_data, node_data = folders
    approve(hub_data, join(node_data, invite(hub_data)))
    ca_cert = x509.load_pem_x509_certificate((hub_data / TLS_CERT_FILE).read_bytes())
    ca_key = serialization.load_pem_private_key((hub_data / TLS_KEY_FILE).read_bytes(), None)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "other")]))
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False)
        # Newer Python rejects a leaf without this before the pin is ever checked.
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
        .sign(ca_key, hashes.SHA256())
    )
    other = tmp_path / "leaf"
    other.mkdir()
    (other / "leaf.crt").write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (other / "leaf.key").write_bytes(leaf_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    import ssl

    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    server_ctx.load_cert_chain(other / "leaf.crt", other / "leaf.key")

    async def run():
        hub = Hub(hub_data, port=0, ssl_context=server_ctx)
        await hub.start()
        try:
            node = Node(
                NODE, read_private_key(node_key_path(node_data, NODE)), f"wss://127.0.0.1:{hub.port}",
                hub_public=hub.public_key, ssl_context=client_ssl_context(node_data / TLS_CERT_FILE),
            )
            with pytest.raises(ssl.SSLCertVerificationError, match="different certificate"):
                await node.connect(timeout=5)
            assert NODE not in hub.conns
        finally:
            await hub.stop()

    asyncio.run(run())


def test_safety_code_is_80_bits():
    from arbiter.enroll import safety_code

    fingerprint = hashlib.sha256(b"x").digest().hex(":")
    code = safety_code(fingerprint)
    assert len(code.split(":")) == 10
    assert fingerprint.startswith(code)


@pytest.mark.parametrize("kind", ["duplicate", "too-large"])
def test_join_rejects_malformed_invite_file(folders, capsys, kind):
    hub, node = folders
    file = invite(hub)
    text = file.read_text(encoding="utf-8")
    if kind == "duplicate":
        file.write_text(text.replace('"version": 1,', '"version": 1, "version": 1,', 1), encoding="utf-8")
    else:
        file.write_text(text[:-2] + ', "pad": "' + "a" * 70000 + '"}', encoding="utf-8")
    assert cli(node, "join", NODE, "--invite", file, "--yes") == 1
    assert "valid enrollment JSON file under 64 KiB" in capsys.readouterr().err
    assert not node_key_path(node, NODE).exists()


def test_connection_check_is_logged_and_keeps_plaintext_session(folders):
    """On a loopback --no-tls hub too, a check never replaces a live session."""
    hub_data, node_data = folders
    approve(hub_data, join(node_data, invite(hub_data)))
    key = read_private_key(node_key_path(node_data, NODE))

    async def run():
        hub = Hub(hub_data, port=0)
        await hub.start()
        try:
            url = f"ws://127.0.0.1:{hub.port}"
            async with Node(NODE, key, url, hub_public=hub.public_key):
                registered = hub.conns[NODE]
                checker = Node(NODE, key, url, hub_public=hub.public_key)
                await checker.connect(timeout=5, check_only=True)
                await checker.close()
                assert hub.conns[NODE] is registered
        finally:
            await hub.stop()

    asyncio.run(run())
    events = [json.loads(line)["event"]["event"] for line in
              (hub_data / "hub.log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "connection_check" in events
