"""Wondershare Filmora staging, copy-only .wfp inspection, and OpenHiggsfield client.

Honest Filmora constraint: Wondershare Filmora has no official scripting API or CLI.
This module handles everything that can be done safely without the GUI:
1. Inspecting `.wfp` zip archives read-only.
2. Staging a clean project directory (ordered manifest, SRT captions, copy-only `.wfp`
   duplicate with conservative text substitutions — NEVER modifying the original `.wfp`).
3. Generating a bounded Opensky UI step plan so Filmora's GUI work (importing staged
   assets, applying templates, exporting) runs under Arbiter's policy & human approval.
"""

from __future__ import annotations

import json
import shutil
import urllib.error
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .recipe import BrollRequest, EditRecipe


def _format_srt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def build_srt(recipe: EditRecipe) -> str:
    lines: list[str] = []
    for idx, t in enumerate(recipe.titles, start=1):
        lines.append(str(idx))
        lines.append(f"{_format_srt_ts(t.start_s)} --> {_format_srt_ts(t.start_s + t.duration_s)}")
        lines.append(t.text)
        lines.append("")
    return "\n".join(lines)


def inspect_wfp(wfp_path: str | Path) -> dict[str, Any]:
    """Inspect a Filmora `.wfp` archive read-only without mutating it."""
    p = Path(wfp_path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise ValueError(f".wfp file not found: {p}")
    if not zipfile.is_zipfile(p):
        return {"path": str(p), "valid_zip": False, "entries": []}
    with zipfile.ZipFile(p, "r") as zf:
        entries = [
            {"name": info.filename, "size": info.file_size}
            for info in zf.infolist()[:200]
        ]
    return {"path": str(p), "valid_zip": True, "entry_count": len(entries), "entries": entries}


def copy_patch_wfp(
    template_wfp: str | Path,
    dest_wfp: str | Path,
    text_replacements: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Create a conservative copy-only `.wfp` with optional plain-text placeholder swaps.

    Never touches `template_wfp` in place.
    """
    src = Path(template_wfp).expanduser().resolve()
    dst = Path(dest_wfp).expanduser().resolve()
    if not src.exists() or not src.is_file():
        raise ValueError(f"template .wfp not found: {src}")
    if src == dst:
        raise ValueError("destination .wfp must be a separate copy, never the original file")
    dst.parent.mkdir(parents=True, exist_ok=True)
    replacements = dict(text_replacements or {})
    if not replacements or not zipfile.is_zipfile(src):
        shutil.copy2(src, dst)
        return {"copied_from": str(src), "output_wfp": str(dst), "patched_entries": 0}

    patched = 0
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            if info.filename.lower().endswith((".json", ".xml", ".txt", ".wfpproj")):
                try:
                    text = raw.decode("utf-8")
                    new_text = text
                    for old, new in replacements.items():
                        if old:
                            new_text = new_text.replace(old, new)
                    if new_text != text:
                        patched += 1
                        raw = new_text.encode("utf-8")
                except UnicodeDecodeError:
                    pass
            zout.writestr(info, raw)
    return {"copied_from": str(src), "output_wfp": str(dst), "patched_entries": patched}


def stage_filmora_project(
    recipe: EditRecipe,
    workspace_dir: str | Path,
    *,
    template_wfp: str | Path | None = None,
    title_replacements: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Stage recipe manifest, SRT captions, optional copy-only .wfp, and Opensky step plan."""
    ws = Path(workspace_dir).expanduser().resolve()
    ws.mkdir(parents=True, exist_ok=True)
    manifest_path = ws / "edit_recipe.json"
    manifest_path.write_text(json.dumps(recipe.to_dict(), indent=2), encoding="utf-8")

    srt_path = None
    if recipe.titles:
        srt_path = ws / "captions.srt"
        srt_path.write_text(build_srt(recipe), encoding="utf-8")

    wfp_info = None
    if template_wfp:
        wfp_out = ws / f"{recipe.title.replace(' ', '_')[:40]}_staged.wfp"
        wfp_info = copy_patch_wfp(template_wfp, wfp_out, title_replacements)

    opensky_steps = [
        {"op": "focus_window", "target": "Wondershare Filmora", "value": ""},
        {"op": "send_hotkey", "target": "Wondershare Filmora", "value": "ctrl+i"},
        {"op": "type_text", "target": "File name", "value": str(ws)},
        {"op": "send_hotkey", "target": "File name", "value": "enter"},
    ]
    if recipe.filmora_template:
        opensky_steps.append({"op": "click_target", "target": f"Template: {recipe.filmora_template}", "value": ""})

    return {
        "workspace_dir": str(ws),
        "manifest_path": str(manifest_path),
        "srt_path": str(srt_path) if srt_path else None,
        "wfp_copy": wfp_info,
        "opensky_request": {
            "app": "Wondershare Filmora",
            "dry_run": True,
            "step_delay_ms": 500,
            "steps": opensky_steps,
        },
    }


def request_openhiggsfield_broll(
    broll: BrollRequest,
    *,
    endpoint_url: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Prepare or send a B-roll generation request to a local/self-hosted OpenHiggsfield server."""
    payload = {
        "prompt": broll.prompt,
        "duration_s": broll.duration_s,
        "aspect_ratio": broll.aspect_ratio,
        "model": broll.model,
    }
    clean_url = str(endpoint_url or "").strip()
    if dry_run or not clean_url:
        return {
            "mode": "dry_run",
            "endpoint": clean_url or "(unconfigured - set endpoint_url for live OpenHiggsfield)",
            "payload": payload,
        }
    if not (clean_url.startswith("http://127.0.0.1") or clean_url.startswith("http://localhost") or clean_url.startswith("https://")):
        raise ValueError("OpenHiggsfield endpoint_url must use http://127.0.0.1, http://localhost, or https://")
    req = urllib.request.Request(
        clean_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read(65_536).decode("utf-8", errors="replace")
            return {"mode": "live", "status": resp.status, "response": body}
    except urllib.error.URLError as exc:
        raise ValueError(f"OpenHiggsfield request failed: {exc.reason}") from None


def submit_to_arbiter_queue(
    arbiter_data_dir: str | Path,
    *,
    action: str,
    summary: str,
    target: str = "Wondershare Filmora",
    risk: str = "low",
    steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write a pending approval item into Arbiter's shared queue for Jarvis HUD review."""
    data_dir = Path(arbiter_data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    if (data_dir / "KILL").exists():
        raise ValueError("Arbiter KILL switch is active; refusing to queue new automation requests")
    queue_path = data_dir / "pending_approvals.json"
    items: list[dict[str, Any]] = []
    if queue_path.exists():
        try:
            loaded = json.loads(queue_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                items = [x for x in loaded if isinstance(x, dict)]
        except (OSError, ValueError):
            items = []
    entry = {
        "id": uuid.uuid4().hex[:12],
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "arbiter-video-mcp",
        "action": str(action).strip()[:80],
        "target": str(target).strip()[:120],
        "risk": str(risk).strip().lower(),
        "summary": str(summary).strip()[:400],
        "steps": list(steps or [])[:25],
        "status": "pending",
        "decided_at": None,
        "decided_by": None,
    }
    items.append(entry)
    queue_path.write_text(json.dumps(items[-100:], indent=2, sort_keys=True), encoding="utf-8")
    return {"queued": True, "queue_path": str(queue_path), "entry": entry}
