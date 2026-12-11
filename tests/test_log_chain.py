import json

from arbiter.log.chain import ChainLog, verify_chain
from arbiter.log.redact import redact


def _write(tmp_path, n=5):
    p = tmp_path / "log.jsonl"
    log = ChainLog(p)
    for i in range(n):
        log.append({"event": "test", "i": i})
    return p


def test_chain_valid(tmp_path):
    p = _write(tmp_path)
    assert verify_chain(p) == (True, None, "ok, 5 lines")


def test_chain_resumes_after_reopen(tmp_path):
    p = _write(tmp_path, 3)
    ChainLog(p).append({"event": "after restart"})
    ok, _, reason = verify_chain(p)
    assert ok and reason == "ok, 4 lines"


def test_edit_detected(tmp_path):
    p = _write(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[2])
    rec["event"]["i"] = 99
    lines[2] = json.dumps(rec, sort_keys=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_chain(p)[:2] == (False, 3)


def test_deleted_middle_line_detected(tmp_path):
    p = _write(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    del lines[1]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_chain(p)[:2] == (False, 2)


def test_recomputed_hash_still_detected(tmp_path):
    # attacker edits a line AND fixes its own hash: the next line's prev catches it
    import hashlib

    from arbiter.protocol import canonical

    p = _write(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    rec["event"]["i"] = 42
    body = {k: v for k, v in rec.items() if k != "hash"}
    rec["hash"] = hashlib.sha256(canonical(body)).hexdigest()
    lines[1] = json.dumps(rec, sort_keys=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_chain(p)[:2] == (False, 3)


def test_known_gap_tail_truncation_not_detected(tmp_path):
    # Documented gap (threat-model.md): deleting the tail still verifies.
    p = _write(tmp_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    p.write_text("\n".join(lines[:3]) + "\n", encoding="utf-8")
    assert verify_chain(p)[0] is True


def test_secrets_redacted_in_log(tmp_path):
    p = tmp_path / "log.jsonl"
    ChainLog(p).append({"body": "login password=hunter2 and api_key: sk-abcdefghijklmnop1234"})
    text = p.read_text(encoding="utf-8")
    assert "hunter2" not in text and "sk-abcdefghijklmnop1234" not in text
    assert verify_chain(p)[0]


def test_redact_patterns():
    s = (
        "Authorization: Bearer abc.def.ghi\n"
        "AKIAABCDEFGHIJKLMNOP\n"
        "ghp_" + "a" * 36 + "\n"
        "token = 'quoted secret'\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
    )
    out = redact(s)
    for leaked in ("abc.def.ghi", "AKIAABCDEFGHIJKLMNOP", "a" * 36, "quoted secret", "MIIE"):
        assert leaked not in out
    assert redact("nothing secret here") == "nothing secret here"
