"""Plain geometry on (lon, lat) coordinates. Distances in metres."""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence

from niyvaru_engine.models import Coord

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(a: Coord, b: Coord) -> float:
    lon1, lat1 = map(math.radians, a)
    lon2, lat2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, h)))


def path_length_m(coords: Sequence[Coord]) -> float:
    return sum(haversine_m(a, b) for a, b in itertools.pairwise(coords))


def point_at_fraction(coords: Sequence[Coord], fraction: float) -> Coord:
    """Point at `fraction` (0..1) of the path length, interpolated linearly within a segment."""
    if not coords:
        raise ValueError("empty path")
    if len(coords) == 1:
        return coords[0]
    fraction = min(1.0, max(0.0, fraction))
    target = path_length_m(coords) * fraction
    walked = 0.0
    for a, b in itertools.pairwise(coords):
        seg = haversine_m(a, b)
        if seg > 0 and walked + seg >= target:
            t = (target - walked) / seg
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        walked += seg
    return coords[-1]


def distance_to_path_m(point: Coord, coords: Sequence[Coord]) -> float:
    """Approximate shortest distance from a point to the path (equirectangular, fine at street scale)."""
    if not coords:
        raise ValueError("empty path")
    if len(coords) == 1:
        return haversine_m(point, coords[0])
    lat0 = math.radians(point[1])

    def xy(c: Coord) -> tuple[float, float]:
        return (math.radians(c[0]) * math.cos(lat0) * EARTH_RADIUS_M, math.radians(c[1]) * EARTH_RADIUS_M)

    px, py = xy(point)
    best = math.inf
    for a, b in itertools.pairwise(coords):
        ax, ay = xy(a)
        bx, by = xy(b)
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def progress_along_path(point: Coord, coords: Sequence[Coord]) -> float:
    """Fraction (0..1) of the path at the vertex nearest to `point`."""
    total = path_length_m(coords)
    if total == 0:
        return 0.0
    walked, best_d, best_walked = 0.0, math.inf, 0.0
    for i, c in enumerate(coords):
        if i:
            walked += haversine_m(coords[i - 1], c)
        d = haversine_m(point, c)
        if d < best_d:
            best_d, best_walked = d, walked
    return best_walked / total
