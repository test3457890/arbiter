"""Stdio JSON-RPC 2.0 MCP server for low-token video editing with Filmora, OpenHiggsfield, Opensky, and Arbiter.

Compatible with Jarvis (`jarvis/mcp_client.py`), Antigravity, Claude Code, and ChatGPT.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Support direct script invocation (`python path/to/server.py`) as well as `python -m`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arbiter_video_mcp.editors import export_for_editor
from arbiter_video_mcp.filmora import (
    inspect_wfp,
    request_openhiggsfield_broll,
    stage_filmora_project,
    submit_to_arbiter_queue,
)
from arbiter_video_mcp.recipe import BrollRequest, EditRecipe, build_ffmpeg_plan, probe_clip

TOOLS: list[dict[str, Any]] = [
    {
        "name": "video_probe_clip",
        "description": "Probe a local media clip (duration, size, codecs via ffprobe if available).",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "video_plan_rough_cut",
        "description": "Validate a compact JSON EditRecipe and compile a deterministic FFmpeg rough-cut command list without generating code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe": {"type": "object"},
                "output_path": {"type": "string"},
            },
            "required": ["recipe", "output_path"],
        },
    },
    {
        "name": "video_inspect_wfp",
        "description": "Inspect a Wondershare Filmora .wfp archive read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {"wfp_path": {"type": "string"}},
            "required": ["wfp_path"],
        },
    },
    {
        "name": "video_stage_filmora",
        "description": "Stage a Filmora workspace (manifest, SRT captions, copy-only .wfp duplicate, and bounded Opensky UI step plan).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe": {"type": "object"},
                "workspace_dir": {"type": "string"},
                "template_wfp": {"type": "string"},
                "title_replacements": {"type": "object"},
            },
            "required": ["recipe", "workspace_dir"],
        },
    },
    {
        "name": "video_generate_broll",
        "description": "Prepare or send a B-roll generation request to a local/self-hosted OpenHiggsfield studio (dry_run by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "duration_s": {"type": "integer"},
                "aspect_ratio": {"type": "string"},
                "model": {"type": "string"},
                "endpoint_url": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "video_export_editor_project",
        "description": "Export a compact EditRecipe to Adobe Premiere Pro (.xml/.edl), DaVinci Resolve (.xml/.edl), OpenShot (.osp), or Wondershare Filmora (.wfp staging + Opensky steps).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipe": {"type": "object"},
                "editor": {"type": "string", "enum": ["premiere", "adobe", "resolve", "openshot", "filmora"]},
                "workspace_dir": {"type": "string"},
                "template_wfp": {"type": "string"},
                "title_replacements": {"type": "object"},
            },
            "required": ["recipe", "editor", "workspace_dir"],
        },
    },
    {
        "name": "video_submit_to_arbiter",
        "description": "Queue a Filmora/Opensky step plan into Arbiter's pending approval queue for visual review in Jarvis HUD.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "arbiter_data_dir": {"type": "string"},
                "action": {"type": "string"},
                "summary": {"type": "string"},
                "target": {"type": "string"},
                "risk": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["arbiter_data_dir", "action", "summary"],
        },
    },
]


def _dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "video_probe_clip":
        return probe_clip(str(args.get("path") or ""))
    if name == "video_plan_rough_cut":
        recipe = EditRecipe.from_dict(args.get("recipe") or {})
        return build_ffmpeg_plan(recipe, str(args.get("output_path") or ""))
    if name == "video_inspect_wfp":
        return inspect_wfp(str(args.get("wfp_path") or ""))
    if name == "video_stage_filmora":
        recipe = EditRecipe.from_dict(args.get("recipe") or {})
        return stage_filmora_project(
            recipe,
            str(args.get("workspace_dir") or ""),
            template_wfp=args.get("template_wfp") or None,
            title_replacements=args.get("title_replacements") if isinstance(args.get("title_replacements"), dict) else None,
        )
    if name == "video_generate_broll":
        broll = BrollRequest.from_dict(args)
        return request_openhiggsfield_broll(
            broll,
            endpoint_url=str(args.get("endpoint_url") or ""),
            dry_run=bool(args.get("dry_run", True)),
        )
    if name == "video_export_editor_project":
        recipe = EditRecipe.from_dict(args.get("recipe") or {})
        return export_for_editor(
            recipe,
            str(args.get("editor") or ""),
            str(args.get("workspace_dir") or ""),
            template_wfp=args.get("template_wfp") or None,
            title_replacements=args.get("title_replacements") if isinstance(args.get("title_replacements"), dict) else None,
        )
    if name == "video_submit_to_arbiter":
        return submit_to_arbiter_queue(
            str(args.get("arbiter_data_dir") or ""),
            action=str(args.get("action") or "opensky_action"),
            summary=str(args.get("summary") or ""),
            target=str(args.get("target") or "Wondershare Filmora"),
            risk=str(args.get("risk") or "low"),
            steps=args.get("steps") if isinstance(args.get("steps"), list) else [],
        )
    raise ValueError(f"unknown tool '{name}'")


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "arbiter-video-mcp", "version": "0.1.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS},
        }
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "tool arguments must be a JSON object"},
            }
        try:
            payload = _dispatch_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, sort_keys=True)}],
                    "isError": False,
                },
            }
        except (ValueError, OSError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"error: {exc}"}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if not isinstance(req, dict):
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
            else:
                resp = handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
