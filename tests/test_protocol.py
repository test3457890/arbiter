import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from arbiter.agents.runner import should_wake
from arbiter.keys import new_private_key
from arbiter.protocol import (
    SIG_PREFIX,
    FrameError,
    make_frame,
    new_envelope,
    open_frame,
    parse,
    sign,
    verify,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/message.schema.json").read_text(encoding="utf-8"))
KEY = new_private_key()
PUBLIC = KEY.public_key()
HUB_KEY = new_private_key()
HUB_PUBLIC = HUB_KEY.public_key()


def env(**kw):
    base = {"from_": "node-a", "to": "node-b", "type": "chat", "body": "hi"}
    base.update(kw)
    return new_envelope(**base)


def test_sign_and_verify():
    e = sign(env(), KEY)
    assert e.sig.startswith(SIG_PREFIX)
    assert verify(e, PUBLIC)
    assert not verify(e, new_private_key().public_key())


def test_tamper_breaks_signature():
    e = sign(env(), KEY)
    for change in ({"body": "evil"}, {"to": "node-c"}, {"requires_ai": True}, {"risk": "high"}):
        assert not verify(e.model_copy(update=change), PUBLIC)


def test_roundtrip_json_and_schema():
    e = sign(env(), KEY)
    data = json.loads(e.to_json())
    assert "from" in data and "from_" not in data
    jsonschema.validate(data, SCHEMA)
    again = parse(e.to_json())
    assert again == e and verify(again, PUBLIC)


@pytest.mark.parametrize("bad", [
    {"body": "x" * 1501},
    {"from_": "Node A"},
    {"to": "role:"},
    {"to": "../etc"},
    {"type": "shell"},
    {"risk": "extreme"},
    {"id": "not-a-uuid"},
    {"ts": "2026-12-20T15:00:00"},  # no timezone
    {"session": "a b"},
])
def test_bad_envelopes_rejected(bad):
    with pytest.raises(ValidationError):
        env(**bad)


def test_unknown_field_rejected():
    data = json.loads(sign(env(), KEY).to_json())
    data["run"] = "calc.exe"
    with pytest.raises(ValidationError):
        parse(json.dumps(data))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(data, SCHEMA)


def test_frame_roundtrip_and_forgery():
    e = env()
    raw = make_frame("deliver", HUB_KEY, node="node-b", ref=e.id, envelope=e)
    f = open_frame(raw, HUB_PUBLIC, "node-b")
    assert f["kind"] == "deliver" and f["envelope"]["from"] == "node-a"
    assert f["node"] == "node-b"
    with pytest.raises(FrameError):
        open_frame(raw, new_private_key().public_key(), "node-b")
    forged = json.loads(raw)
    forged["info"] = "trust me"
    with pytest.raises(FrameError):
        open_frame(json.dumps(forged), HUB_PUBLIC, "node-b")
    with pytest.raises(FrameError):
        open_frame("not json", HUB_PUBLIC, "node-b")


def test_genuine_frame_cannot_be_opened_by_another_node():
    raw = make_frame("deliver", HUB_KEY, node="node-a")
    assert open_frame(raw, HUB_PUBLIC, "node-a")["node"] == "node-a"
    with pytest.raises(FrameError, match="frame is for another node"):
        open_frame(raw, HUB_PUBLIC, "node-b")
    frame = json.loads(raw)
    frame["node"] = "node-b"
    with pytest.raises(FrameError, match="bad hub signature"):
        open_frame(json.dumps(frame), HUB_PUBLIC, "node-b")


def test_wake_rule():
    assert should_wake(env(requires_ai=True))
    assert should_wake(env(requires_ai=True, type="task"))
    assert not should_wake(env())
    assert not should_wake(env(requires_ai=True, type="result"))
    assert not should_wake(env(requires_ai=True, type="status"))
