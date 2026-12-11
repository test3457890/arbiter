import pytest

from arbiter.keys import (
    new_private_key,
    private_from_hex,
    private_to_hex,
    public_from_hex,
    public_hex,
    read_private_key,
    sign_bytes,
    verify_bytes,
    write_private_key,
)


def test_ed25519_signature_and_raw_key_round_trip():
    key = new_private_key()
    raw_private = private_to_hex(key)
    raw_public = public_hex(key)
    assert len(raw_private) == len(raw_public) == 64
    assert public_hex(private_from_hex(raw_private)) == raw_public
    assert public_hex(key.public_key()) == raw_public

    data = b"envelope bytes"
    public = public_from_hex(raw_public)
    sig = sign_bytes(key, data)
    assert sig.startswith("ed25519:")
    assert len(sig.removeprefix("ed25519:")) == 128
    assert verify_bytes(public, data, sig)
    assert not verify_bytes(public, data + b"!", sig)
    assert not verify_bytes(new_private_key().public_key(), data, sig)


@pytest.mark.parametrize("signature", [
    "other:" + "ab" * 64,
    "ed25519:" + "xz" * 64,
    "ed25519:" + "ab" * 63,
    "ed25519:" + "ab" * 65,
    "ed25519:" + "  " * 64,
    "ed25519:" + "ab" * 64,
    "",
    "garbage",
    None,
    ["ed25519:"],
])
def test_verify_rejects_bad_signatures(signature):
    assert not verify_bytes(new_private_key().public_key(), b"data", signature)


def test_private_key_file_refuses_overwrite_unless_requested(tmp_path):
    path = tmp_path / "node-keys" / "node-a.key"
    original, replacement = new_private_key(), new_private_key()
    write_private_key(path, original)
    with pytest.raises(FileExistsError):
        write_private_key(path, replacement)
    assert private_to_hex(read_private_key(path)) == private_to_hex(original)
    write_private_key(path, replacement, overwrite=True)
    assert private_to_hex(read_private_key(path)) == private_to_hex(replacement)
