"""Compact JSON Edit Recipe schema and FFmpeg rough-cut planner.

Keeps AI token usage tiny: instead of generating hundreds of lines of Python or
FFmpeg code, Antigravity, Claude Code, ChatGPT, or Jarvis send a small structured
recipe JSON. Deterministic local Python validates it and compiles the FFmpeg plan
or Filmora staging bundle.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ClipSpec:
    path: str
    start_s: float = 0.0
    end_s: float | None = None
    volume: float = 1.0
    label: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ClipSpec:
        if not isinstance(raw, dict):
            raise TypeError("each clip must be a JSON object")
        path = str(raw.get("path") or "").strip()
        if not path:
            raise ValueError("clip requires a non-empty 'path'")
        start_s = float(raw.get("start_s", 0.0))
        end_raw = raw.get("end_s")
        end_s = None if end_raw is None else float(end_raw)
        if start_s < 0:
            raise ValueError("clip start_s must be >= 0")
        if end_s is not None and end_s <= start_s:
            raise ValueError("clip end_s must be greater than start_s")
        volume = float(raw.get("volume", 1.0))
        if not (0.0 <= volume <= 4.0):
            raise ValueError("clip volume must be between 0.0 and 4.0")
        return cls(
            path=path,
            start_s=start_s,
            end_s=end_s,
            volume=volume,
            label=str(raw.get("label") or "").strip()[:80],
        )


@dataclass
class TitleSpec:
    text: str
    start_s: float = 0.0
    duration_s: float = 4.0
    position: str = "bottom"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> TitleSpec:
        if not isinstance(raw, dict):
            raise TypeError("each title must be a JSON object")
        text = str(raw.get("text") or "").strip()[:160]
        if not text:
            raise ValueError("title requires non-empty 'text'")
        start_s = float(raw.get("start_s", 0.0))
        duration_s = float(raw.get("duration_s", 4.0))
        if start_s < 0 or duration_s <= 0:
            raise ValueError("title timing must be non-negative with duration_s > 0")
        pos = str(raw.get("position") or "bottom").strip().lower()
        if pos not in ("top", "center", "bottom"):
            raise ValueError("title position must be top, center, or bottom")
        return cls(text=text, start_s=start_s, duration_s=duration_s, position=pos)


@dataclass
class BrollRequest:
    prompt: str
    duration_s: int = 5
    aspect_ratio: str = "16:9"
    model: str = "default"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BrollRequest:
        if not isinstance(raw, dict):
            raise TypeError("each broll item must be a JSON object")
        prompt = str(raw.get("prompt") or "").strip()[:300]
        if not prompt:
            raise ValueError("broll request requires non-empty 'prompt'")
        dur = int(raw.get("duration_s", 5))
        if not (1 <= dur <= 30):
            raise ValueError("broll duration_s must be between 1 and 30")
        aspect = str(raw.get("aspect_ratio") or "16:9").strip()
        if aspect not in ("16:9", "9:16", "1:1", "4:3"):
            raise ValueError("broll aspect_ratio must be 16:9, 9:16, 1:1, or 4:3")
        return cls(
            prompt=prompt,
            duration_s=dur,
            aspect_ratio=aspect,
            model=str(raw.get("model") or "default").strip()[:60],
        )


@dataclass
class EditRecipe:
    title: str
    clips: list[ClipSpec]
    titles: list[TitleSpec] = field(default_factory=list)
    broll: list[BrollRequest] = field(default_factory=list)
    aspect_ratio: str = "16:9"
    fps: int = 30
    filmora_template: str = ""
    export_preset: str = "youtube_1080p"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EditRecipe:
        if not isinstance(raw, dict):
            raise TypeError("recipe must be a JSON object")
        title = str(raw.get("title") or "").strip()[:120]
        if not title:
            raise ValueError("recipe requires a non-empty 'title'")
        raw_clips = raw.get("clips")
        if not isinstance(raw_clips, list) or not raw_clips:
            raise ValueError("recipe requires at least one clip in 'clips'")
        if len(raw_clips) > 50:
            raise ValueError("recipe supports at most 50 clips")
        clips = [ClipSpec.from_dict(c) for c in raw_clips]
        titles = [TitleSpec.from_dict(t) for t in (raw.get("titles") or [])[:30]]
        broll = [BrollRequest.from_dict(b) for b in (raw.get("broll") or [])[:10]]
        fps = int(raw.get("fps", 30))
        if fps not in (24, 25, 30, 60):
            raise ValueError("fps must be one of 24, 25, 30, 60")
        aspect = str(raw.get("aspect_ratio") or "16:9").strip()
        if aspect not in ("16:9", "9:16", "1:1"):
            raise ValueError("aspect_ratio must be 16:9, 9:16, or 1:1")
        return cls(
            title=title,
            clips=clips,
            titles=titles,
            broll=broll,
            aspect_ratio=aspect,
            fps=fps,
            filmora_template=str(raw.get("filmora_template") or "").strip()[:120],
            export_preset=str(raw.get("export_preset") or "youtube_1080p").strip()[:60],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "aspect_ratio": self.aspect_ratio,
            "fps": self.fps,
            "filmora_template": self.filmora_template,
            "export_preset": self.export_preset,
            "clips": [c.__dict__ for c in self.clips],
            "titles": [t.__dict__ for t in self.titles],
            "broll": [b.__dict__ for b in self.broll],
        }


def probe_clip(path_str: str) -> dict[str, Any]:
    """Probe a local video/audio file using ffprobe if installed, otherwise basic file stats."""
    p = Path(path_str).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise ValueError(f"clip file not found: {p}")
    info: dict[str, Any] = {
        "path": str(p),
        "name": p.name,
        "size_bytes": p.stat().st_size,
        "ffprobe_available": False,
    }
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return info
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        parsed = json.loads(proc.stdout)
        fmt = parsed.get("format") or {}
        info["ffprobe_available"] = True
        info["duration_s"] = float(fmt.get("duration") or 0.0)
        info["format_name"] = fmt.get("format_name", "")
        info["streams"] = [
            {
                "codec_type": s.get("codec_type"),
                "codec_name": s.get("codec_name"),
                "width": s.get("width"),
                "height": s.get("height"),
            }
            for s in (parsed.get("streams") or [])
        ]
    return info


def build_ffmpeg_plan(recipe: EditRecipe, output_path: str) -> dict[str, Any]:
    """Compile an EditRecipe into a deterministic FFmpeg rough-cut command list (no shell)."""
    out = Path(output_path).expanduser().resolve()
    argv: list[str] = ["ffmpeg", "-y"]
    filter_parts: list[str] = []
    concat_inputs: list[str] = []

    for idx, clip in enumerate(recipe.clips):
        if clip.start_s > 0:
            argv.extend(["-ss", f"{clip.start_s:.3f}"])
        if clip.end_s is not None:
            argv.extend(["-to", f"{clip.end_s:.3f}"])
        argv.extend(["-i", clip.path])
        filter_parts.append(f"[{idx}:v]fps={recipe.fps},setpts=PTS-STARTPTS[v{idx}]")
        filter_parts.append(f"[{idx}:a]volume={clip.volume:.2f},asetpts=PTS-STARTPTS[a{idx}]")
        concat_inputs.append(f"[v{idx}][a{idx}]")

    n = len(recipe.clips)
    filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][aout]")
    argv.extend([
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        str(out),
    ])

    return {
        "output_path": str(out),
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "argv": argv,
        "clip_count": n,
        "title_count": len(recipe.titles),
        "broll_count": len(recipe.broll),
    }
