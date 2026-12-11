import hashlib

from arbiter.protocol import MAX_BODY
from arbiter.summarize.compressor import compress


def test_short_output_kept_whole():
    c = compress("line1\nline2")
    assert c.excerpt == "line1\nline2" and not c.truncated and c.lines == 2


def test_long_output_keeps_head_tail_errors():
    lines = [f"ok {i}" for i in range(1000)]
    lines[500] = "ERROR: disk full"
    lines[600] = "Access is denied."
    text = "\n".join(lines)
    c = compress(text)
    assert c.truncated
    assert "ok 0" in c.excerpt and "ok 999" in c.excerpt
    assert "ERROR: disk full" in c.excerpt and "Access is denied." in c.excerpt
    assert "ok 500" not in c.excerpt
    assert c.sha256 == hashlib.sha256(text.encode()).hexdigest()
    assert c.bytes == len(text.encode())


def test_excerpt_fits_in_message_body():
    text = "\n".join("error " + "x" * 500 for _ in range(5000))
    c = compress(text)
    assert len(c.excerpt) <= MAX_BODY


def test_excerpt_is_redacted():
    c = compress("connecting...\npassword=hunter2\ndone")
    assert "hunter2" not in c.excerpt


def test_duplicate_errors_collapsed():
    lines = ["start"] * 20 + ["Error: same thing"] * 500 + ["end"] * 20
    c = compress("\n".join(lines))
    assert c.excerpt.count("Error: same thing") == 1
