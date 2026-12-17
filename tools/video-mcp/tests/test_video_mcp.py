"""Tests for arbiter-video-mcp (recipes, Filmora copy-only staging, OpenHiggsfield, stdio JSON-RPC)."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from arbiter_video_mcp.editors import export_for_editor
from arbiter_video_mcp.filmora import (
    copy_patch_wfp,
    inspect_wfp,
    request_openhiggsfield_broll,
    stage_filmora_project,
    submit_to_arbiter_queue,
)
from arbiter_video_mcp.recipe import BrollRequest, EditRecipe, build_ffmpeg_plan


def _sample_recipe(clip_path: str) -> dict:
    return {
        "title": "Cyber Team Demo",
        "aspect_ratio": "16:9",
        "fps": 30,
        "filmora_template": "Tech Lower Third",
        "clips": [
            {"path": clip_path, "start_s": 1.0, "end_s": 12.5, "volume": 1.2, "label": "intro"},
        ],
        "titles": [
            {"text": "Meet the Cyber Team", "start_s": 0.5, "duration_s": 4.0, "position": "bottom"},
        ],
        "broll": [
            {"prompt": "clean glowing network topology map", "duration_s": 5, "aspect_ratio": "16:9"},
        ],
    }


def test_recipe_validation_and_ffmpeg_plan(tmp_path: Path):
    clip = tmp_path / "intro.mp4"
    clip.write_bytes(b"fake-mp4")
    recipe = EditRecipe.from_dict(_sample_recipe(str(clip)))
    plan = build_ffmpeg_plan(recipe, str(tmp_path / "out.mp4"))
    assert plan["clip_count"] == 1
    assert plan["argv"][0] == "ffmpeg"
    assert str(clip) in plan["argv"]
    assert "concat=n=1:v=1:a=1[vout][aout]" in " ".join(plan["argv"])


def test_filmora_copy_only_wfp_and_staging(tmp_path: Path):
    orig_wfp = tmp_path / "template.wfp"
    with zipfile.ZipFile(orig_wfp, "w") as zf:
        zf.writestr("project.json", json.dumps({"title": "{{TITLE}}", "fps": 30}))

    info = inspect_wfp(orig_wfp)
    assert info["valid_zip"] is True
    assert info["entry_count"] == 1

    recipe = EditRecipe.from_dict(_sample_recipe(str(tmp_path / "clip1.mp4")))
    staged = stage_filmora_project(
        recipe,
        tmp_path / "staged",
        template_wfp=orig_wfp,
        title_replacements={"{{TITLE}}": "Cyber Team Demo"},
    )
    assert Path(staged["manifest_path"]).exists()
    assert Path(staged["srt_path"]).exists()
    assert "Meet the Cyber Team" in Path(staged["srt_path"]).read_text(encoding="utf-8")

    # Verify copy-only: patched copy has new title, original template untouched
    copied_wfp = Path(staged["wfp_copy"]["output_wfp"])
    assert copied_wfp != orig_wfp
    with zipfile.ZipFile(copied_wfp, "r") as zf:
        assert "Cyber Team Demo" in zf.read("project.json").decode("utf-8")
    with zipfile.ZipFile(orig_wfp, "r") as zf:
        assert "{{TITLE}}" in zf.read("project.json").decode("utf-8")

    with pytest.raises(ValueError, match="separate copy"):
        copy_patch_wfp(orig_wfp, orig_wfp)


def test_openhiggsfield_dry_run_and_arbiter_queue_respects_kill(tmp_path: Path):
    broll = BrollRequest.from_dict({"prompt": "server rack lights", "duration_s": 4})
    res = request_openhiggsfield_broll(broll, dry_run=True)
    assert res["mode"] == "dry_run"

    arbiter_dir = tmp_path / "arbiter_data"
    queued = submit_to_arbiter_queue(
        arbiter_dir,
        action="opensky_action",
        summary="Import staged Filmora workspace",
        steps=[{"op": "focus_window", "target": "Wondershare Filmora"}],
    )
    assert queued["queued"] is True
    assert Path(queued["queue_path"]).exists()

    # KILL switch blocks queueing
    (arbiter_dir / "KILL").write_text("frozen\n", encoding="utf-8")
    with pytest.raises(ValueError, match="KILL switch"):
        submit_to_arbiter_queue(arbiter_dir, action="opensky_action", summary="Should fail")


def test_stdio_mcp_roundtrip_compatible_with_jarvis(tmp_path: Path):
    server_py = Path(__file__).resolve().parents[1] / "src" / "arbiter_video_mcp" / "server.py"
    clip = tmp_path / "demo.mp4"
    clip.write_bytes(b"0123456789")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "video_probe_clip", "arguments": {"path": str(clip)}},
        },
    ]
    payload = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, str(server_py)],
        check=False,
        input=payload,
        text=True,
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[0]["result"]["serverInfo"]["name"] == "arbiter-video-mcp"
    tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
    assert "video_stage_filmora" in tool_names
    assert "video_submit_to_arbiter" in tool_names
    probe_out = json.loads(lines[2]["result"]["content"][0]["text"])
    assert probe_out["size_bytes"] == 10


def test_universal_export_for_adobe_openshot_and_resolve(tmp_path: Path):
    clip = tmp_path / "scene1.mp4"
    clip.write_bytes(b"mp4-bytes")
    recipe = EditRecipe.from_dict(_sample_recipe(str(clip)))

    adobe = export_for_editor(recipe, "adobe", tmp_path / "adobe_out")
    assert Path(adobe["xml_path"]).exists()
    assert Path(adobe["edl_path"]).exists()
    assert Path(adobe["srt_path"]).exists()
    assert "<xmeml" in Path(adobe["xml_path"]).read_text(encoding="utf-8")
    assert "TITLE: Cyber Team Demo" in Path(adobe["edl_path"]).read_text(encoding="utf-8")

    openshot = export_for_editor(recipe, "openshot", tmp_path / "openshot_out")
    osp = json.loads(Path(openshot["project_path"]).read_text(encoding="utf-8"))
    assert len(osp["clips"]) == 1
    assert osp["clips"][0]["title"] == "intro"

    resolve = export_for_editor(recipe, "resolve", tmp_path / "resolve_out")
    assert Path(resolve["edl_path"]).exists()
    assert resolve["opensky_request"]["app"] == "DaVinci Resolve"
