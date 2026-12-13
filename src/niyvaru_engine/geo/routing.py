"""Walking routes from an OSRM server with the foot profile."""

from __future__ import annotations

from typing import Any

from niyvaru_engine.errors import NotFoundError, RemoteError
from niyvaru_engine.geo.http import GeoHttp
from niyvaru_engine.models import Place, Route

MAX_WALK_M = 15_000  # a walking video beyond this is not a walk


def walking_route(http: GeoHttp, base_url: str, origin: Place, destination: Place) -> Route:
    coords = f"{origin.lon},{origin.lat};{destination.lon},{destination.lat}"
    data = http.get_json(
        f"{base_url.rstrip('/')}/route/v1/foot/{coords}",
        params={"overview": "full", "geometries": "geojson", "steps": "false"},
    )
    return parse_osrm(data, source=base_url)


def parse_osrm(data: Any, source: str) -> Route:
    if not isinstance(data, dict):
        raise RemoteError("OSRM returned an unexpected shape")
    if data.get("code") != "Ok" or not data.get("routes"):
        raise NotFoundError(f"no walking route found ({data.get('code', 'unknown')})")
    best = data["routes"][0]
    coords = [(float(lon), float(lat)) for lon, lat in best["geometry"]["coordinates"]]
    if len(coords) < 2:
        raise NotFoundError("walking route has fewer than two points")
    distance = float(best["distance"])
    if distance > MAX_WALK_M:
        raise ValueError(f"route is {distance / 1000:.1f} km; walking videos are limited to {MAX_WALK_M} m")
    return Route(distance_m=distance, duration_s=float(best["duration"]), coords=coords, source=source)
