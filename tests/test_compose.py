import shutil
import subprocess
from pathlib import Path

import pytest
from factories import project, shot
from PIL import Image

from niyvaru_engine import pipeline
from niyvaru_engine.compose import ffmpeg as ff
from niyvaru_engine.compose.overlay import HEIGHT, WIDTH, distance_caption, project_to_box, render_overlay
from niyvaru_engine.errors import RenderError

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.mark.parametrize(
    ("progress", "expected"),
    [(0.0, "1,000 m walk  |  about 12 min"), (0.5, "500 m of 1,000 m  |  about 6 min to go"),
     (1.0, "Arrived  |  1,000 m  |  about 12 min")],
)  # fmt: skip
def test_distance_caption(progress, expected):
    assert distance_caption(project(), shot("02", progress)) == expected


def test_project_to_box_keeps_points_inside_and_north_up():
    pts = project_to_box([(0, 0), (0.01, 0.0), (0.01, 0.01)], 10, 20, 100)
    assert all(10 <= x <= 110 and 20 <= y <= 120 for x, y in pts)
    assert pts[2][1] < pts[1][1]  # further north is higher on screen
    assert project_to_box([], 0, 0, 10) == []


def test_render_overlay_is_transparent_full_frame_with_long_labels(tmp_path):
    p = project(shots=[shot("01", 0.5, "A very long landmark name " * 6)])
    out = tmp_path / "o.png"
    render_overlay(p, p.shots[0], out, font_path=None)
    img = Image.open(out)
    assert img.size == (WIDTH, HEIGHT)
    assert img.mode == "RGBA"
    assert img.getpixel((WIDTH // 2, HEIGHT // 2))[3] == 0  # centre stays clear for the scene


def test_compose_command_chains_crossfades_at_the_right_offsets(tmp_path):
    segs = [ff.Segment(tmp_path / f"{i}.mp4", tmp_path / f"{i}.png", 5.0) for i in range(3)]
    cmd = ff.compose_command("ffmpeg", segs, tmp_path / "out.mp4")
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "offset=4.400" in graph
    assert "offset=8.800" in graph
    assert "fade=t=out:st=13.300" in graph
    assert cmd[-1].endswith("out.mp4")


def test_compose_command_validates_input(tmp_path):
    with pytest.raises(ValueError):
        ff.compose_command("ffmpeg", [], tmp_path / "o.mp4")
    with pytest.raises(ValueError):
        ff.compose_command("ffmpeg", [ff.Segment(tmp_path / "a", tmp_path / "b", 0.5)], tmp_path / "o.mp4")


def test_missing_ffmpeg_is_a_render_error(tmp_path):
    with pytest.raises(RenderError, match="not installed"):
        ff.probe_duration(str(tmp_path / "no-ffprobe"), tmp_path / "x.mp4")


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_stills_then_compose_produces_a_video_of_the_expected_length(store, settings):
    for s in store.load().shots:
        frame = store.keyframe(s.id)
        frame.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (640, 360), (40 * int(s.id), 90, 140)).save(frame, format="PNG")
        ff.StillsMotion("ffmpeg").animate(frame, "", store.clip("stills", s.id), 2.0, int(s.id))

    out = Path(pipeline.compose(store, settings, "stills"))
    assert out.is_file()
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert probe.stdout.strip() == "1280,720"
    # 3 clips x 2 s minus 2 crossfades of 0.6 s.
    assert ff.probe_duration("ffprobe", out) == pytest.approx(4.8, abs=0.15)
    assert not list(out.parent.glob(".*partial*"))
