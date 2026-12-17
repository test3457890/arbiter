"""Local-only web control plane for standalone Arbiter (`arbiter ui`).

Security boundaries:
- Binds strictly to `127.0.0.1` (never 0.0.0.0).
- Requires a random per-session `X-Arbiter-Token` header on all `/api/*` calls and
  validates the `Host` header against loopback.
- Never reads or exposes private keys (`hub-identity.key`, `hub-tls.key`, `node-keys/`).
- Refuses approvals whenever the `KILL` switch file is present.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import threading
import webbrowser
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from arbiter.cluster import (
    elect_primary,
    load_cluster,
    recommend_primary,
    register_peer,
    scan_local_hardware,
)
from arbiter.handover import load_workforce
from arbiter.keys import new_private_key, public_hex, write_private_key
from arbiter.log.chain import verify_chain
from arbiter.tls import create_hub_cert

_UI_HTML_PATH = Path(__file__).with_name("index.html")
_MAX_BODY = 65_536


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_nodes(data_dir: Path) -> list[dict[str, str]]:
    keys_path = data_dir / "keys.json"
    if not keys_path.exists():
        return []
    try:
        raw = json.loads(keys_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    nodes_obj = raw.get("nodes") if isinstance(raw, dict) and isinstance(raw.get("nodes"), dict) else raw
    if not isinstance(nodes_obj, dict):
        return []
    out: list[dict[str, str]] = []
    for node_id, info in sorted(nodes_obj.items()):
        if not isinstance(info, dict):
            continue
        pub = str(info.get("public") or info.get("pub") or "")
        out.append({
            "id": str(node_id),
            "role": str(info.get("role") or "unknown"),
            "public_prefix": (pub[:16] + "...") if len(pub) > 16 else pub,
        })
    return out


def _read_recent_events(log_path: Path, limit: int = 20) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with open(log_path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                    rows.append({
                        "seq": rec.get("seq"),
                        "ts": rec.get("ts", ""),
                        "event": rec.get("event", {}),
                    })
                except ValueError:
                    continue
    except OSError:
        return []
    return list(reversed(rows[-limit:]))


def _log_summary(log_path: Path) -> dict[str, Any]:
    if not log_path.exists():
        return {"exists": False, "verified": False, "reason": "log not created yet", "events": []}
    ok, bad_line, reason = verify_chain(log_path)
    return {
        "exists": True,
        "verified": ok,
        "bad_line": bad_line,
        "reason": reason,
        "events": _read_recent_events(log_path, limit=20),
    }


def _load_approvals(data_dir: Path) -> list[dict[str, Any]]:
    p = data_dir / "pending_approvals.json"
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)][-100:]
    except (OSError, ValueError):
        pass
    return []


def _save_approvals(data_dir: Path, items: list[dict[str, Any]]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "pending_approvals.json").write_text(
        json.dumps(items[-100:], indent=2, sort_keys=True), encoding="utf-8"
    )


def build_status(data_dir: Path, video_mcp_path: str = "") -> dict[str, Any]:
    data_dir = data_dir.resolve()
    killed = (data_dir / "KILL").exists()
    approvals = _load_approvals(data_dir)
    hub_log = _log_summary(data_dir / "hub.log.jsonl")
    action_log_path = data_dir / "actions.log.jsonl"
    if not action_log_path.exists() and (data_dir / "client.log.jsonl").exists():
        action_log_path = data_dir / "client.log.jsonl"
    action_log = _log_summary(action_log_path)

    mcp_entry = video_mcp_path or "path/to/arbiter-video-mcp/src/arbiter_video_mcp/server.py"
    ai_snippet = json.dumps(
        {
            "mcpServers": {
                "arbiter-video-mcp": {
                    "command": "python",
                    "args": [mcp_entry],
                }
            },
            "arbiter_data_dir": str(data_dir),
        },
        indent=2,
    )

    cluster_state = load_cluster(data_dir)
    recommended = recommend_primary(cluster_state.get("peers") or [])
    workforce = load_workforce(data_dir)
    return {
        "data_dir": str(data_dir),
        "killed": killed,
        "hub_key_ready": (data_dir / "hub.pub").exists(),
        "hub_tls_ready": (data_dir / "hub-tls.crt").exists(),
        "nodes": _load_nodes(data_dir),
        "cluster_peers": cluster_state.get("peers") or [],
        "recommended_primary": recommended["node_id"] if recommended else None,
        "recovery_tasks": (cluster_state.get("recovery_tasks") or [])[-10:],
        "workforce_agents": list((workforce.get("agents") or {}).values()),
        "workforce_tasks": list(reversed((workforce.get("tasks") or [])[-20:])),
        "workforce_handovers": list(reversed((workforce.get("handovers") or [])[-10:])),
        "approvals": list(reversed(approvals)),
        "pending_count": sum(1 for a in approvals if a.get("status") == "pending"),
        "hub_log": hub_log,
        "action_log": action_log,
        "ai_setup_snippet": ai_snippet,
    }


def create_ui_server(
    data_dir: Path,
    *,
    port: int = 0,
    token: str | None = None,
    video_mcp_path: str = "",
) -> tuple[ThreadingHTTPServer, str]:
    """Create a loopback-only HTTP server for the standalone Arbiter console."""
    root = data_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    session_token = token or secrets.token_urlsafe(24)
    html_template = _UI_HTML_PATH.read_text(encoding="utf-8")
    rendered_html = html_template.replace("__ARBITER_TOKEN__", session_token).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0].lower()
            return host in ("127.0.0.1", "localhost")

        def _authed(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-Arbiter-Token") or "", session_token)

        def _send_json(self, payload: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._send_json({"error": "forbidden host"}, 403)
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(rendered_html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'",
                )
                self.end_headers()
                self.wfile.write(rendered_html)
                return
            if self.path == "/api/status":
                if not self._authed():
                    return self._send_json({"error": "unauthorized"}, 403)
                return self._send_json(build_status(root, video_mcp_path=video_mcp_path))
            self._send_json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            if not self._host_ok() or not self._authed():
                return self._send_json({"error": "unauthorized"}, 403)
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if not (0 <= length <= _MAX_BODY):
                    return self._send_json({"error": "invalid content length"}, 400)
                body = self.rfile.read(length)
                data = json.loads(body or b"{}")
                if not isinstance(data, dict):
                    return self._send_json({"error": "expected JSON object"}, 400)
            except ValueError:
                return self._send_json({"error": "bad json"}, 400)

            if self.path == "/api/kill":
                killed = bool(data.get("killed", True))
                kp = root / "KILL"
                if killed:
                    kp.write_text("frozen by arbiter ui\n", encoding="utf-8")
                else:
                    kp.unlink(missing_ok=True)
                return self._send_json(build_status(root, video_mcp_path=video_mcp_path))

            if self.path == "/api/approve":
                req_id = str(data.get("id") or "").strip()
                approve = bool(data.get("approve", False))
                if approve and (root / "KILL").exists():
                    return self._send_json({"error": "cannot approve while KILL switch is active"}, 409)
                items = _load_approvals(root)
                found = next((x for x in items if x.get("id") == req_id), None)
                if found is None:
                    return self._send_json({"error": "approval request not found"}, 404)
                if found.get("status") != "pending":
                    return self._send_json({"error": f"request already {found.get('status')}"}, 409)
                found["status"] = "approved" if approve else "denied"
                found["decided_at"] = _now_iso()
                found["decided_by"] = "arbiter-ui"
                _save_approvals(root, items)
                return self._send_json(build_status(root, video_mcp_path=video_mcp_path))

            if self.path == "/api/init-lab":
                if not (root / "hub-identity.key").exists():
                    key = new_private_key()
                    write_private_key(root / "hub-identity.key", key)
                    (root / "hub.pub").write_text(public_hex(key) + "\n", encoding="utf-8")
                if not (root / "hub-tls.crt").exists():
                    create_hub_cert(root, ["127.0.0.1", "localhost"])
                hw = scan_local_hardware(root)
                register_peer(
                    root,
                    node_id=hw["hostname"],
                    host="127.0.0.1",
                    cpu_cores=hw["cpu_cores"],
                    ram_gb=hw["ram_gb"],
                    disk_free_gb=hw["disk_free_gb"],
                )
                return self._send_json(build_status(root, video_mcp_path=video_mcp_path))

            if self.path == "/api/cluster/elect":
                node_id = str(data.get("node_id") or "").strip()
                try:
                    elect_primary(root, node_id)
                except ValueError as exc:
                    return self._send_json({"error": str(exc)}, 400)
                return self._send_json(build_status(root, video_mcp_path=video_mcp_path))

            self._send_json({"error": "not found"}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, session_token


def _open_app_window(url: str) -> None:
    """Open Arbiter in a clean chromeless desktop app window (Edge/Chrome --app), falling back to default browser."""
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for exe in candidates:
            if exe.is_file():
                try:
                    subprocess.Popen(
                        [str(exe), f"--app={url}"],
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    return
                except OSError:
                    continue
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            try:
                subprocess.Popen([found, f"--app={url}"])
                return
            except OSError:
                continue
    webbrowser.open(url)


def run_ui_server(data_dir: Path, *, port: int = 0, open_browser: bool = True) -> int:
    server, _ = create_ui_server(data_dir, port=port)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"Arbiter local console listening on {url} (dynamic loopback port)")
    if open_browser:
        threading.Timer(0.3, lambda: _open_app_window(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0
