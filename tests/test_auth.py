import asyncio
import json
import os
from pathlib import Path

import pytest

from arbiter.hub.auth import KeyStore, load_hub_public, load_node_key, node_key_path
from arbiter.hub.server import Hub
from arbiter.keys import new_private_key, private_from_hex, private_to_hex, public_hex
from arbiter.protocol import new_envelope, sign, verify


def test_keystore_enrolls_only_public_keys_and_roles(tmp_path):
    path = tmp_path / "keys.json"
    key = new_private_key()
    key_hex = public_hex(key)
    KeyStore(path).add("node-a", "defender", key_hex)

    store = KeyStore(path)
    assert store.all_nodes() == ["node-a"]
    assert public_hex(store.public("node-a")) == key_hex
    assert store.role("node-a") == "defender"
    assert store.public("unknown") is None
    assert store.role("unknown") is None
    saved = path.read_text(encoding="utf-8")
    assert json.loads(saved) == {"nodes": {"node-a": {"public": key_hex, "role": "defender"}}}
    assert private_to_hex(key) not in saved
    assert '"key"' not in saved and '"private"' not in saved


def test_keystore_requires_explicit_replacement_and_can_remove(tmp_path):
    path = tmp_path / "keys.json"
    store = KeyStore(path)
    first, second = (public_hex(new_private_key()) for _ in range(2))
    store.add("node-a", "defender", first)
    with pytest.raises(ValueError, match="node already enrolled with a different key"):
        store.add("node-a", "defender", second)
    with pytest.raises(ValueError, match="node already enrolled"):
        store.add("node-a", "attacker", first)
    assert store.role("node-a") == "defender"
    assert public_hex(store.public("node-a")) == first

    store.add("node-a", "attacker", second, replace=True)
    reloaded = KeyStore(path)
    assert reloaded.role("node-a") == "attacker"
    assert public_hex(reloaded.public("node-a")) == second
    reloaded.remove("node-a")
    assert KeyStore(path).all_nodes() == []


@pytest.mark.parametrize("node, role, public", [
    ("node-a", "defender", "z" * 64),
    ("node-a", "defender", "ab" * 31),
    ("../node-a", "defender", None),
    ("hub", "defender", None),
    ("node-a", "bad role", None),
])
def test_keystore_refuses_invalid_enrollment(tmp_path, node, role, public):
    store = KeyStore(tmp_path / "keys.json")
    with pytest.raises(ValueError):
        store.add(node, role, public if public is not None else public_hex(new_private_key()))
    assert store.all_nodes() == []
    assert not store.path.exists()


def test_keystore_refuses_old_shared_secret_file(tmp_path):
    path = tmp_path / "keys.json"
    old = json.dumps({"nodes": {"node-a": {"key": "ab" * 32, "role": "defender"}}})
    path.write_text(old, encoding="utf-8")
    with pytest.raises(ValueError, match="old shared secrets.*re-enroll"):
        KeyStore(path)
    assert path.read_text(encoding="utf-8") == old


def test_hub_identity_persists_and_cannot_forge_a_node(tmp_path, monkeypatch):
    chmod_calls = []
    real_chmod = Path.chmod

    def track_chmod(path, mode):
        chmod_calls.append((path.parent, mode))
        real_chmod(path, mode)

    monkeypatch.setattr(Path, "chmod", track_chmod)
    node_key = new_private_key()
    KeyStore(tmp_path / "keys.json").add("node-a", "defender", public_hex(node_key))

    async def go():
        hub = Hub(tmp_path)
        try:
            identity = tmp_path / "hub-identity.key"
            original = identity.read_bytes()
            assert chmod_calls == [(tmp_path, 0o600)]
            if os.name != "nt":
                assert identity.stat().st_mode & 0o777 == 0o600
            assert hub.public_hex == (tmp_path / "hub.pub").read_text(encoding="ascii").strip()
            assert public_hex(hub.public_key) == hub.public_hex

            enrolled = hub.keys.public("node-a")
            env = new_envelope(from_="node-a", to="node-b", body="test")
            assert verify(sign(env, node_key), enrolled)
            for other in (new_private_key(), private_from_hex(public_hex(enrolled)),
                          private_from_hex(original.decode("ascii").strip())):
                assert not verify(sign(env, other), enrolled)
            saved = json.loads((tmp_path / "keys.json").read_text(encoding="utf-8"))
            assert saved["nodes"]["node-a"] == {"public": public_hex(enrolled), "role": "defender"}
            assert not node_key_path(tmp_path, "node-a").exists()
        finally:
            await hub.stop()

        restarted = Hub(tmp_path)
        try:
            assert restarted.public_hex == hub.public_hex
            assert identity.read_bytes() == original
            assert chmod_calls == [(tmp_path, 0o600)]
        finally:
            await restarted.stop()

    asyncio.run(go())


def test_client_key_loaders_prefer_environment_and_report_missing_files(tmp_path, monkeypatch):
    monkeypatch.delenv("ARBITER_KEY", raising=False)
    monkeypatch.delenv("ARBITER_HUB_KEY", raising=False)
    with pytest.raises(SystemExit, match="arbiter keygen node-a"):
        load_node_key("node-a", tmp_path)
    with pytest.raises(SystemExit, match=r"Copy hub\.pub"):
        load_hub_public(tmp_path)

    disk, override = new_private_key(), new_private_key()
    path = node_key_path(tmp_path, "node-a")
    path.parent.mkdir()
    path.write_text(private_to_hex(disk), encoding="ascii")
    (tmp_path / "hub.pub").write_text(public_hex(disk), encoding="ascii")
    assert private_to_hex(load_node_key("node-a", tmp_path)) == private_to_hex(disk)
    assert public_hex(load_hub_public(tmp_path)) == public_hex(disk)

    monkeypatch.setenv("ARBITER_KEY", private_to_hex(override))
    monkeypatch.setenv("ARBITER_HUB_KEY", public_hex(override))
    assert private_to_hex(load_node_key("node-a", tmp_path)) == private_to_hex(override)
    assert public_hex(load_hub_public(tmp_path)) == public_hex(override)


# ---- added after the T15a cross-check ----

def test_enroll_local_refuses_existing_private_key(tmp_path):
    from arbiter.hub.auth import enroll_local
    from arbiter.keys import write_private_key

    path = node_key_path(tmp_path, "node-a")
    write_private_key(path, new_private_key())
    before = path.read_text(encoding="ascii")
    with pytest.raises(FileExistsError):
        enroll_local(tmp_path, "node-a", "defender")
    assert path.read_text(encoding="ascii") == before
    assert "node-a" not in KeyStore(tmp_path / "keys.json").nodes


@pytest.mark.parametrize("content", ["[]", '{"nodes": []}', '{"nodes": {"node-a": "x"}}'])
def test_keystore_refuses_malformed_file_clearly(tmp_path, content):
    path = tmp_path / "keys.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="not a valid enrollment file"):
        KeyStore(path)


def test_bad_arbiter_key_env_exits_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("ARBITER_KEY", "not-hex")
    with pytest.raises(SystemExit, match="ARBITER_KEY is not a valid"):
        load_node_key("node-a", tmp_path)


def test_private_key_file_without_hard_links_is_still_exclusive(tmp_path, monkeypatch):
    from arbiter import keys

    def no_hardlinks(self, target):
        raise OSError("hard links not supported")

    monkeypatch.setattr(Path, "hardlink_to", no_hardlinks)
    path = tmp_path / "k" / "node.key"
    key = new_private_key()
    keys.write_private_key(path, key)
    assert private_to_hex(keys.read_private_key(path)) == private_to_hex(key)
    with pytest.raises(FileExistsError):
        keys.write_private_key(path, new_private_key())
    assert not [p for p in path.parent.iterdir() if p != path]  # temp file cleaned up
