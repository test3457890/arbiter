"""Tests for the standalone Arbiter loopback UI server (`arbiter ui`)."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from arbiter.ui.server import create_ui_server


def _req(url: str, *, token: str | None = None, payload: dict | None = None) -> tuple[int, str]:
    headers = {}
    if token is not None:
        headers["X-Arbiter-Token"] = token
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_ui_server_auth_status_kill_init_and_approvals(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "keys.json").write_text(
        json.dumps({"nodes": {"node-a": {"role": "defender", "public": "f" * 64, "private": "SECRET_KEY"}}}),
        encoding="utf-8",
    )
    (data_dir / "pending_approvals.json").write_text(
        json.dumps([
            {
                "id": "req-1",
                "ts": "2026-12-16T20:00:00Z",
                "source": "arbiter-video-mcp",
                "action": "opensky_action",
                "target": "Wondershare Filmora",
                "risk": "low",
                "summary": "Import staged clips",
                "steps": [{"op": "focus_window", "target": "Filmora"}],
                "status": "pending",
            }
        ]),
        encoding="utf-8",
    )

    server, token = create_ui_server(data_dir, port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # HTML serves cleanly with token injected
        code, html = _req(f"{base}/")
        assert code == 200
        assert "ARBITER // LOCAL CONTROL PLANE" in html
        assert token in html

        # API rejects missing token
        code, _ = _req(f"{base}/api/status")
        assert code == 403

        # API returns status without leaking private keys
        code, body = _req(f"{base}/api/status", token=token)
        assert code == 200
        assert "SECRET_KEY" not in body
        status = json.loads(body)
        assert status["pending_count"] == 1
        assert "arbiter-video-mcp" in status["ai_setup_snippet"]

        # Freeze hub -> blocks approval
        code, body = _req(f"{base}/api/kill", token=token, payload={"killed": True})
        assert code == 200
        assert json.loads(body)["killed"] is True

        code, _ = _req(f"{base}/api/approve", token=token, payload={"id": "req-1", "approve": True})
        assert code == 409

        # Unfreeze and approve
        code, body = _req(f"{base}/api/kill", token=token, payload={"killed": False})
        assert code == 200
        assert json.loads(body)["killed"] is False

        code, body = _req(f"{base}/api/approve", token=token, payload={"id": "req-1", "approve": True})
        assert code == 200
        approved = json.loads(body)["approvals"][0]
        assert approved["status"] == "approved"
        assert approved["decided_by"] == "arbiter-ui"

        # One-click init-lab creates hub key, TLS cert, and registers local peer
        code, body = _req(f"{base}/api/init-lab", token=token, payload={})
        assert code == 200
        init_state = json.loads(body)
        assert init_state["hub_key_ready"] is True
        assert init_state["hub_tls_ready"] is True
        assert len(init_state["cluster_peers"]) == 1
    finally:
        server.shutdown()
        server.server_close()
