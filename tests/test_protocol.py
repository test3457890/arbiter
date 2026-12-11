import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from arbiter.agents.runner import should_wake
from arbiter.protocol import (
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
KEY = b"k" * 32


def env(**kw):
    base = {"from_": "node-a", "to": "node-b", "type": "chat", "body": "hi"}
    base.update(kw)
    return new_envelope(**base)


def test_sign_and_verify():
    e = sign(env(), KEY)
    assert e.sig.startswith("hmac-sha256:")
    assert verify(e, KEY)
    assert not verify(e, b"x" * 32)


def test_tamper_breaks_signature():
    e = sign(env(), KEY)
    for change in ({"body": "evil"}, {"to": "node-c"}, {"requires_ai": True}, {"risk": "high"}):
        assert not verify(e.model_copy(update=change), KEY)


def test_roundtrip_json_and_schema():
    e = sign(env(), KEY)
    data = json.loads(e.to_json())
    assert "from" in data and "from_" not in data
    jsonschema.validate(data, SCHEMA)
    again = parse(e.to_json())
    assert again == e and verify(again, KEY)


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
    raw = make_frame("deliver", KEY, ref=e.id, envelope=e)
    f = open_frame(raw, KEY)
    assert f["kind"] == "deliver" and f["envelope"]["from"] == "node-a"
    with pytest.raises(FrameError):
        open_frame(raw, b"y" * 32)
    forged = json.loads(raw)
    forged["info"] = "trust me"
    with pytest.raises(FrameError):
        open_frame(json.dumps(forged), KEY)
    with pytest.raises(FrameError):
        open_frame("not json", KEY)


def test_wake_rule():
    assert should_wake(env(requires_ai=True))
    assert should_wake(env(requires_ai=True, type="task"))
    assert not should_wake(env())
    assert not should_wake(env(requires_ai=True, type="result"))
    assert not should_wake(env(requires_ai=True, type="status"))
