"""Multi-editor timeline exporters from one compact EditRecipe.

Supports:
- Adobe Premiere Pro & DaVinci Resolve: standard CMX 3600 `.edl` + FCP7/Premiere XML + `.srt` captions.
- OpenShot: native `.osp` JSON project file + `.srt` captions.
- Wondershare Filmora: copy-only `.wfp` staging + `.srt` captions + bounded Opensky steps.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .filmora import build_srt, stage_filmora_project
from .recipe import EditRecipe

SUPPORTED_EDITORS: frozenset[str] = frozenset({
    "premiere",
    "adobe",
    "resolve",
    "openshot",
    "filmora",
})


def _frames_tc(seconds: float, fps: int) -> str:
    total_frames = max(0, int(round(seconds * fps)))
    ff = total_frames % fps
    total_s = total_frames // fps
    ss = total_s % 60
    total_m = total_s // 60
    mm = total_m % 60
    hh = total_m // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def build_cmx3600_edl(recipe: EditRecipe) -> str:
    """Build a standard CMX 3600 EDL readable by Adobe Premiere Pro and DaVinci Resolve."""
    lines = [f"TITLE: {recipe.title}", "FCM: NON-DROP FRAME", ""]
    rec_cursor = 0.0
    for idx, clip in enumerate(recipe.clips, start=1):
        src_in = clip.start_s
        src_out = clip.end_s if clip.end_s is not None else (clip.start_s + 10.0)
        dur = max(0.1, src_out - src_in)
        rec_in = rec_cursor
        rec_out = rec_cursor + dur
        rec_cursor = rec_out
        reel = f"AX{idx:03d}"
        lines.append(
            f"{idx:03d}  {reel:<8} V     C        "
            f"{_frames_tc(src_in, recipe.fps)} {_frames_tc(src_out, recipe.fps)} "
            f"{_frames_tc(rec_in, recipe.fps)} {_frames_tc(rec_out, recipe.fps)}"
        )
        lines.append(f"* FROM CLIP NAME: {Path(clip.path).name}")
        lines.append(f"* SOURCE FILE: {clip.path}")
        lines.append("")
    return "\n".join(lines)


def build_premiere_xml(recipe: EditRecipe) -> str:
    """Build a minimal FCP7/Adobe Premiere Pro compatible XML sequence."""
    fps = recipe.fps
    cursor_frames = 0
    clip_xml: list[str] = []
    for idx, clip in enumerate(recipe.clips, start=1):
        in_f = int(round(clip.start_s * fps))
        out_f = int(round((clip.end_s if clip.end_s is not None else clip.start_s + 10.0) * fps))
        dur_f = max(1, out_f - in_f)
        start_f = cursor_frames
        end_f = cursor_frames + dur_f
        cursor_frames = end_f
        p = Path(clip.path)
        clip_xml.append(
            f"        <clipitem id=\"clipitem-{idx}\">\n"
            f"          <name>{escape(clip.label or p.name)}</name>\n"
            f"          <duration>{dur_f}</duration>\n"
            f"          <start>{start_f}</start>\n"
            f"          <end>{end_f}</end>\n"
            f"          <in>{in_f}</in>\n"
            f"          <out>{out_f}</out>\n"
            f"          <file id=\"file-{idx}\"><name>{escape(p.name)}</name>"
            f"<pathurl>{escape(p.as_uri() if p.is_absolute() else str(p))}</pathurl></file>\n"
            f"        </clipitem>"
        )
    items = "\n".join(clip_xml)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xmeml version="4">\n'
        "  <sequence>\n"
        f"    <name>{escape(recipe.title)}</name>\n"
        f"    <rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate>\n"
        "    <media><video><track>\n"
        f"{items}\n"
        "    </track></video></media>\n"
        "  </sequence>\n"
        "</xmeml>\n"
    )


def build_openshot_project(recipe: EditRecipe) -> dict[str, Any]:
    """Build a native OpenShot `.osp` JSON project structure."""
    files_list: list[dict[str, Any]] = []
    clips_list: list[dict[str, Any]] = []
    position = 0.0
    for idx, clip in enumerate(recipe.clips, start=1):
        fid = f"F{idx:03d}_{uuid.uuid4().hex[:6]}"
        dur = (clip.end_s - clip.start_s) if clip.end_s is not None else 10.0
        files_list.append({
            "id": fid,
            "path": clip.path,
            "media_type": "video",
            "fps": {"num": recipe.fps, "den": 1},
        })
        clips_list.append({
            "id": f"C{idx:03d}",
            "file_id": fid,
            "layer": 1000000,
            "position": round(position, 3),
            "start": round(clip.start_s, 3),
            "end": round(clip.start_s + max(0.1, dur), 3),
            "title": clip.label or Path(clip.path).name,
            "volume": {"Points": [{"co": {"X": 1, "Y": clip.volume}}]},
        })
        position += max(0.1, dur)

    return {
        "id": uuid.uuid4().hex[:10],
        "version": {"openshot-qt": "3.2.0"},
        "fps": {"num": recipe.fps, "den": 1},
        "width": 1920 if recipe.aspect_ratio == "16:9" else 1080,
        "height": 1080 if recipe.aspect_ratio == "16:9" else 1920,
        "files": files_list,
        "clips": clips_list,
        "effects": [],
        "layers": [{"id": "L1", "label": "Track 1", "number": 1000000, "lock": False}],
        "markers": [],
    }


def export_for_editor(
    recipe: EditRecipe,
    editor: str,
    workspace_dir: str | Path,
    *,
    template_wfp: str | Path | None = None,
    title_replacements: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Export one universal EditRecipe to Filmora, Adobe Premiere, DaVinci Resolve, or OpenShot."""
    ed = str(editor or "").strip().lower()
    if ed not in SUPPORTED_EDITORS:
        raise ValueError(f"unsupported editor '{editor}'; choose one of: {', '.join(sorted(SUPPORTED_EDITORS))}")

    if ed == "filmora":
        return {
            "editor": "filmora",
            **stage_filmora_project(
                recipe,
                workspace_dir,
                template_wfp=template_wfp,
                title_replacements=title_replacements,
            ),
        }

    ws = Path(workspace_dir).expanduser().resolve()
    ws.mkdir(parents=True, exist_ok=True)
    slug = recipe.title.replace(" ", "_")[:40] or "project"
    srt_path = None
    if recipe.titles:
        srt_path = ws / f"{slug}.srt"
        srt_path.write_text(build_srt(recipe), encoding="utf-8")

    if ed == "openshot":
        osp_path = ws / f"{slug}.osp"
        osp_path.write_text(json.dumps(build_openshot_project(recipe), indent=2), encoding="utf-8")
        return {
            "editor": "openshot",
            "workspace_dir": str(ws),
            "project_path": str(osp_path),
            "srt_path": str(srt_path) if srt_path else None,
            "opensky_request": {
                "app": "OpenShot",
                "dry_run": True,
                "step_delay_ms": 500,
                "steps": [{"op": "focus_window", "target": "OpenShot", "value": ""}],
            },
        }

    # Adobe Premiere Pro / DaVinci Resolve -> native XML + CMX 3600 EDL
    edl_path = ws / f"{slug}.edl"
    xml_path = ws / f"{slug}.xml"
    edl_path.write_text(build_cmx3600_edl(recipe), encoding="utf-8")
    xml_path.write_text(build_premiere_xml(recipe), encoding="utf-8")
    app_name = "Adobe Premiere Pro" if ed in ("adobe", "premiere") else "DaVinci Resolve"
    return {
        "editor": ed,
        "workspace_dir": str(ws),
        "xml_path": str(xml_path),
        "edl_path": str(edl_path),
        "srt_path": str(srt_path) if srt_path else None,
        "opensky_request": {
            "app": app_name,
            "dry_run": True,
            "step_delay_ms": 500,
            "steps": [
                {"op": "focus_window", "target": app_name, "value": ""},
                {"op": "send_hotkey", "target": app_name, "value": "ctrl+i"},
            ],
        },
    }
