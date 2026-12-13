"""ffmpeg: still-image motion clips (free fallback) and the final edit with overlays and crossfades.

Command building is kept in pure functions so it can be unit tested without running ffmpeg.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from niyvaru_engine.errors import RenderError

OUT_W, OUT_H, OUT_FPS = 1280, 720, 24
CROSSFADE_S = 0.6
FADE_S = 0.5


@dataclass(frozen=True)
class Segment:
    clip: Path
    overlay: Path
    duration_s: float


def _run(cmd: Sequence[str], timeout_s: float = 900.0) -> str:
    try:
        result = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout_s, check=False)
    except FileNotFoundError as err:
        raise RenderError(f"{cmd[0]} is not installed") from err
    except subprocess.TimeoutExpired as err:
        raise RenderError(f"{Path(cmd[0]).name} timed out after {timeout_s:.0f}s") from err
    if result.returncode != 0:
        raise RenderError(f"{Path(cmd[0]).name} failed (exit {result.returncode}): {result.stderr[-1500:]}")
    return result.stdout


def probe_duration(ffprobe: str, path: Path) -> float:
    out = _run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)], 60)
    try:
        duration = float(json.loads(out)["format"]["duration"])
    except (KeyError, ValueError, TypeError) as err:
        raise RenderError(f"cannot read duration of {path.name}") from err
    if duration <= 0:
        raise RenderError(f"{path.name} has no duration")
    return duration


class StillsMotion:
    """Free local fallback: a slow push-in on the keyframe (Ken Burns). No GPU, no quota."""

    name = "stills"

    def __init__(self, ffmpeg: str) -> None:
        self._ffmpeg = ffmpeg

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None:
        del prompt  # a still push-in has no prompt
        if not image.is_file():
            raise FileNotFoundError(image)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
        try:
            _run(stills_command(self._ffmpeg, image, tmp, seconds, zoom_in=seed % 2 == 0))
        except RenderError:
            tmp.unlink(missing_ok=True)
            raise
        tmp.replace(out)


def stills_command(ffmpeg: str, image: Path, out: Path, seconds: float, zoom_in: bool) -> list[str]:
    frames = max(1, round(seconds * OUT_FPS))
    # Render at 2x and scale down: zoompan on a large canvas avoids the jitter it has at output size.
    zoom = f"min(1+0.10*on/{frames},1.10)" if zoom_in else f"max(1.10-0.10*on/{frames},1.0)"
    vf = (
        f"scale={OUT_W * 2}:{OUT_H * 2}:force_original_aspect_ratio=increase,crop={OUT_W * 2}:{OUT_H * 2},"
        f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={OUT_W}x{OUT_H}:fps={OUT_FPS},"
        "format=yuv420p"
    )
    return [
        ffmpeg, "-v", "error", "-y", "-loop", "1", "-i", str(image), "-vf", vf,
        "-frames:v", str(frames), "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(out),
    ]  # fmt: skip


def compose_command(ffmpeg: str, segments: Sequence[Segment], out: Path) -> list[str]:
    """One ffmpeg call: normalize every clip, put its overlay on top, crossfade them, fade in and out."""
    if not segments:
        raise ValueError("nothing to compose")
    if any(s.duration_s <= CROSSFADE_S for s in segments):
        raise ValueError(f"every clip must be longer than the {CROSSFADE_S}s crossfade")
    n = len(segments)
    args: list[str] = [ffmpeg, "-v", "error", "-y"]
    for s in segments:
        args += ["-i", str(s.clip)]
    for s in segments:
        args += ["-loop", "1", "-t", f"{s.duration_s:.3f}", "-i", str(s.overlay)]

    parts: list[str] = []
    for i, s in enumerate(segments):
        parts.append(
            f"[{i}:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
            f"fps={OUT_FPS},setsar=1,trim=duration={s.duration_s:.3f},setpts=PTS-STARTPTS[c{i}]"
        )
        parts.append(f"[{n + i}:v]fps={OUT_FPS},format=rgba,setpts=PTS-STARTPTS[o{i}]")
        parts.append(f"[c{i}][o{i}]overlay=0:0:shortest=1,format=yuv420p[s{i}]")

    current, offset = "s0", segments[0].duration_s
    for i in range(1, n):
        offset -= CROSSFADE_S
        parts.append(
            f"[{current}][s{i}]xfade=transition=fade:duration={CROSSFADE_S}:offset={offset:.3f}[x{i}]"
        )
        current = f"x{i}"
        offset += segments[i].duration_s
    total = offset
    parts.append(
        f"[{current}]fade=t=in:d={FADE_S},fade=t=out:st={max(0.0, total - FADE_S):.3f}:d={FADE_S}[v]"
    )

    args += [
        "-filter_complex", ";".join(parts), "-map", "[v]", "-an",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(out),
    ]  # fmt: skip
    return args


def compose(ffmpeg: str, segments: Sequence[Segment], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
    try:
        _run(compose_command(ffmpeg, segments, tmp))
    except RenderError:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
