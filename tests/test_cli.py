import asyncio
import shutil

from arbiter.cli import _send, build_parser, main
from arbiter.client.node import Node
from arbiter.hub.auth import KeyStore, load_hub_public, load_node_key, node_key_path
from arbiter.hub.server import Hub
from arbiter.keys import public_hex
from arbiter.tls import TLS_CERT_FILE, cert_fingerprint, client_ssl_context, hub_ssl_context


def test_keygen_add_node_and_send_through_real_hub(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ARBITER_KEY", raising=False)
    monkeypatch.delenv("ARBITER_HUB_KEY", raising=False)
    hub_data = tmp_path / "hub" / "data"
    hub_cli = ["--data", str(hub_data)]
    assert main([*hub_cli, "hub-key"]) == 0
    hub_public_file = hub_data / "hub.pub"
    hub_output = capsys.readouterr().out
    assert str(hub_public_file) in hub_output
    assert hub_public_file.read_text(encoding="ascii").strip() in hub_output
    assert main([*hub_cli, "hub-tls", "--name", "127.0.0.1", "--name", "localhost"]) == 0
    hub_cert = hub_data / TLS_CERT_FILE
    tls_output = capsys.readouterr().out
    assert str(hub_cert) in tls_output
    assert cert_fingerprint(hub_cert) in tls_output

    nodes = {}
    for node, role in [("node-a", "defender"), ("node-b", "attacker")]:
        data = tmp_path / node / "data"
        nodes[node] = data
        assert main(["--data", str(data), "keygen", node]) == 0
        output = capsys.readouterr().out
        private_hex = node_key_path(data, node).read_text(encoding="ascii").strip()
        assert private_hex not in output
        public = public_hex(load_node_key(node, data))
        command = f"arbiter add-node {node} --role ROLE --public {public}"
        assert command in output.splitlines()
        assert main([*hub_cli, *command.replace("ROLE", role).split()[1:]]) == 0
        assert not node_key_path(hub_data, node).exists()
        shutil.copyfile(hub_public_file, data / "hub.pub")

    custom_pin = nodes["node-a"] / "lab-hub.crt"
    shutil.copyfile(hub_cert, custom_pin)
    shutil.copyfile(hub_cert, nodes["node-b"] / TLS_CERT_FILE)
    monkeypatch.setenv("ARBITER_HUB_CERT", str(custom_pin))

    async def go():
        hub = Hub(hub_data, port=0, ssl_context=hub_ssl_context(hub_data))
        await hub.start()
        url = f"wss://127.0.0.1:{hub.port}"
        received = asyncio.get_running_loop().create_future()
        try:
            receiver = Node(
                "node-b", load_node_key("node-b", nodes["node-b"]), url,
                on_message=received.set_result, hub_public=load_hub_public(nodes["node-b"]),
                ssl_context=client_ssl_context(nodes["node-b"] / TLS_CERT_FILE),
            )
            async with receiver:
                args = build_parser().parse_args([
                    "--data", str(nodes["node-a"]), "send", "node-a", "--to", "node-b",
                    "--url", url, "hello from the CLI",
                ])
                assert await _send(args) == 0
                message = await asyncio.wait_for(received, 3)
                assert message.from_ == "node-a"
                assert message.body == "hello from the CLI"
                assert hub.store.has(message.id)
        finally:
            await hub.stop()

    asyncio.run(go())
    assert "stored by hub:" in capsys.readouterr().out
    assert main([*hub_cli, "remove-node", "node-a"]) == 0
    assert KeyStore(hub_data / "keys.json").all_nodes() == ["node-b"]


def test_keygen_refuses_to_overwrite_without_force(tmp_path, capsys):
    args = ["--data", str(tmp_path), "keygen", "node-a"]
    assert main(args) == 0
    path = node_key_path(tmp_path, "node-a")
    original = path.read_bytes()
    capsys.readouterr()
    assert main(args) == 1
    assert "already exists" in capsys.readouterr().err
    assert path.read_bytes() == original
    assert main([*args, "--force"]) == 0
    assert path.read_bytes() != original
