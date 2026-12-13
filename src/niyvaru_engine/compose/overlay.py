"""Transparent overlay per shot, drawn from route data: title, shot label, distance, mini route map.

Text is rendered here, never by the image model, so names and numbers are always spelled right.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from niyvaru_engine.geo.geometry import haversine_m, path_length_m
from niyvaru_engine.models import Coord, Project, Shot

WIDTH, HEIGHT = 1280, 720
GOLD = (245, 196, 81, 255)
WHITE = (255, 255, 255, 255)
DIM = (255, 255, 255, 110)
PANEL = (12, 14, 20, 165)
MAP_SIZE = 250
MARGIN = 28

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _font(font_path: Path | None, size: int) -> Font:
    if font_path is not None and font_path.is_file():
        return ImageFont.truetype(str(font_path), size)
    return ImageFont.load_default(size)


def _fit(draw: ImageDraw.ImageDraw, text: str, font: Font, max_width: int) -> str:
    """Shorten text with an ellipsis until it fits."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


def distance_caption(project: Project, shot: Shot) -> str:
    total = round(project.route.distance_m)
    minutes = max(1, round(project.route.duration_s / 60))
    if shot.progress <= 0.0:
        return f"{total:,} m walk  |  about {minutes} min"
    if shot.progress >= 1.0:
        return f"Arrived  |  {total:,} m  |  about {minutes} min"
    walked = round(total * shot.progress)
    left = max(1, round(minutes * (1 - shot.progress)))
    return f"{walked:,} m of {total:,} m  |  about {left} min to go"


def render_overlay(project: Project, shot: Shot, out: Path, font_path: Path | None) -> None:
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    title_font = _font(font_path, 22)
    label_font = _font(font_path, 40)
    caption_font = _font(font_path, 22)
    credit_font = _font(font_path, 15)

    # Title, top left.
    title = _fit(draw, f"{project.origin.name}  to  {project.destination.name}", title_font, 760)
    tw = int(draw.textlength(title, font=title_font))
    draw.rounded_rectangle((MARGIN, MARGIN, MARGIN + tw + 32, MARGIN + 44), radius=22, fill=PANEL)
    draw.text((MARGIN + 16, MARGIN + 10), title, font=title_font, fill=WHITE)

    # Shot label and distance, bottom left.
    label = _fit(draw, shot.label, label_font, 780)
    caption = distance_caption(project, shot)
    box_w = (
        int(max(draw.textlength(label, font=label_font), draw.textlength(caption, font=caption_font))) + 48
    )
    top = HEIGHT - MARGIN - 112
    draw.rounded_rectangle((MARGIN, top, MARGIN + box_w, HEIGHT - MARGIN - 22), radius=18, fill=PANEL)
    draw.rectangle((MARGIN, top + 18, MARGIN + 5, HEIGHT - MARGIN - 40), fill=GOLD)
    draw.text((MARGIN + 24, top + 12), label, font=label_font, fill=WHITE)
    draw.text((MARGIN + 24, top + 60), caption, font=caption_font, fill=GOLD)

    # Honest credit line, bottom right.
    credit = "Route and names: OpenStreetMap  |  Scenery: AI-generated"
    cw = draw.textlength(credit, font=credit_font)
    draw.text((WIDTH - MARGIN - cw, HEIGHT - MARGIN - 16), credit, font=credit_font, fill=DIM)

    _draw_minimap(img, project.route.coords, shot.progress)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def _draw_minimap(img: Image.Image, coords: Sequence[Coord], progress: float) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    x0, y0 = WIDTH - MARGIN - MAP_SIZE, MARGIN
    draw.rounded_rectangle((x0, y0, x0 + MAP_SIZE, y0 + MAP_SIZE), radius=20, fill=PANEL)
    pts = project_to_box(coords, x0 + 28, y0 + 28, MAP_SIZE - 56)
    if len(pts) >= 2:
        draw.line(pts, fill=DIM, width=5, joint="curve")
        walked = _walked_prefix(coords, pts, progress)
        if len(walked) >= 2:
            draw.line(walked, fill=GOLD, width=6, joint="curve")
        sx, sy = pts[0]
        draw.ellipse((sx - 6, sy - 6, sx + 6, sy + 6), fill=WHITE)
        ex, ey = pts[-1]
        draw.ellipse((ex - 8, ey - 8, ex + 8, ey + 8), outline=GOLD, width=3)
        cx, cy = walked[-1] if walked else pts[0]
        draw.ellipse((cx - 11, cy - 11, cx + 11, cy + 11), fill=(245, 196, 81, 90))
        draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=GOLD)
    img.alpha_composite(layer)


def project_to_box(
    coords: Sequence[Coord], left: float, top: float, size: float
) -> list[tuple[float, float]]:
    """Equirectangular projection of a path into a square box, aspect kept, north up."""
    if not coords:
        return []
    lat0 = math.radians(sum(c[1] for c in coords) / len(coords))
    xs = [c[0] * math.cos(lat0) for c in coords]
    ys = [c[1] for c in coords]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1e-9
    scale = size / span
    off_x = left + (size - (max(xs) - min(xs)) * scale) / 2
    off_y = top + (size - (max(ys) - min(ys)) * scale) / 2
    return [
        (off_x + (x - min(xs)) * scale, off_y + (max(ys) - y) * scale) for x, y in zip(xs, ys, strict=True)
    ]


def _walked_prefix(
    coords: Sequence[Coord], pts: Sequence[tuple[float, float]], progress: float
) -> list[tuple[float, float]]:
    """Screen points of the route up to `progress`, ending exactly at the interpolated position."""
    if progress <= 0:
        return [pts[0]]
    total = path_length_m(coords)
    target = total * min(progress, 1.0)
    out = [pts[0]]
    walked = 0.0
    for i in range(1, len(coords)):
        seg = haversine_m(coords[i - 1], coords[i])
        if walked + seg >= target:
            t = 0.0 if seg == 0 else (target - walked) / seg
            (ax, ay), (bx, by) = pts[i - 1], pts[i]
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
            return out
        walked += seg
        out.append(pts[i])
    return out
