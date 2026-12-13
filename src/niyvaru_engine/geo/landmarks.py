"""Named landmarks near a route, from Overpass (OpenStreetMap)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from niyvaru_engine.errors import RemoteError
from niyvaru_engine.geo.geometry import distance_to_path_m
from niyvaru_engine.geo.http import GeoHttp
from niyvaru_engine.models import Coord, Landmark

ANY = "*"
# OSM tags worth naming in a walking video, most interesting first. ANY matches every value of the key.
KIND_TAGS: tuple[tuple[str, str], ...] = (
    ("historic", ANY),
    ("tourism", "attraction"),
    ("amenity", "place_of_worship"),
    ("entrance", "main"),
    ("tourism", "hotel"),
    ("leisure", "park"),
    ("shop", "mall"),
)
KIND_RANK = {f"{k}={v}": i for i, (k, v) in enumerate(KIND_TAGS)}


def landmarks_near(
    http: GeoHttp, overpass_url: str, coords: Sequence[Coord], radius_m: int = 120, limit: int = 12
) -> list[Landmark]:
    if not 10 <= radius_m <= 500:
        raise ValueError("radius_m must be within 10..500")
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    pad = radius_m / 111_000
    bbox = f"{min(lats) - pad},{min(lons) - pad},{max(lats) + pad},{max(lons) + pad}"
    selectors = "".join(
        f'nwr["{k}"]["name"]({bbox});' if v == ANY else f'nwr["{k}"="{v}"]["name"]({bbox});'
        for k, v in KIND_TAGS
    )
    query = f"[out:json][timeout:25];({selectors});out center 200;"
    data = http.post_form_json(overpass_url, {"data": query})
    return pick_landmarks(data, coords, radius_m, limit)


def pick_landmarks(data: Any, coords: Sequence[Coord], radius_m: float, limit: int) -> list[Landmark]:
    if not isinstance(data, dict) or not isinstance(data.get("elements"), list):
        raise RemoteError("Overpass returned an unexpected shape")
    scored: list[tuple[int, float, Landmark]] = []
    seen: set[str] = set()
    for el in data["elements"]:
        tags = el.get("tags") or {}
        name = (tags.get("name:en") or tags.get("name") or "").strip()
        lat = el.get("lat", (el.get("center") or {}).get("lat"))
        lon = el.get("lon", (el.get("center") or {}).get("lon"))
        if not name or lat is None or lon is None or name.lower() in seen:
            continue
        kind = next((f"{k}={v}" for k, v in KIND_TAGS if tags.get(k) and v in (ANY, tags[k])), None)
        if kind is None:
            continue
        dist = distance_to_path_m((float(lon), float(lat)), coords)
        if dist > radius_m:
            continue
        seen.add(name.lower())
        scored.append((KIND_RANK[kind], dist, Landmark(name=name, kind=kind, lon=float(lon), lat=float(lat))))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [lm for _, _, lm in scored[:limit]]
