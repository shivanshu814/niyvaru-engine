"""Geocoding with Nominatim (OpenStreetMap). Usage policy: 1 request/s, real User-Agent.

A query is either free text ("Address Jabal Omar Makkah") or a pinned point
("King Fahd Gate @ 21.4212,39.8240"). A pinned point skips the search, for places Nominatim cannot find by
name; its city comes from a reverse lookup.
"""

from __future__ import annotations

import re
from typing import Any

from niyvaru_engine.errors import NotFoundError, RemoteError
from niyvaru_engine.geo.http import GeoHttp
from niyvaru_engine.models import Place

PINNED = re.compile(r"^(?P<name>.+?)\s*@\s*(?P<lat>-?\d+(?:\.\d+)?)\s*,\s*(?P<lon>-?\d+(?:\.\d+)?)$")
AREA_KEYS = ("city", "town", "village", "county", "state")


def parse_pinned(query: str) -> tuple[str, float, float] | None:
    """Return (name, lat, lon) for "Name @ lat,lon", None for free text. Raises on out-of-range numbers."""
    match = PINNED.match(query.strip())
    if match is None:
        return None
    lat, lon = float(match["lat"]), float(match["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"coordinates out of range in {query!r}")
    return match["name"].strip(), lat, lon


def geocode(http: GeoHttp, base_url: str, query: str) -> Place:
    query = query.strip()
    if not query or len(query) > 300:
        raise ValueError("place query must be 1 to 300 characters")
    pinned = parse_pinned(query)
    if pinned is not None:
        name, lat, lon = pinned
        reverse = http.get_json(
            f"{base_url.rstrip('/')}/reverse",
            params={"lat": lat, "lon": lon, "format": "jsonv2", "accept-language": "en", "zoom": 14},
        )
        address = reverse.get("address") if isinstance(reverse, dict) else None
        return Place(query=query, name=name, lon=lon, lat=lat, area=_area(address or {}))
    results = http.get_json(
        f"{base_url.rstrip('/')}/search",
        params={
            "q": query,
            "format": "jsonv2",
            "limit": 1,
            "accept-language": "en",
            "namedetails": 1,
            "addressdetails": 1,
        },
    )
    return parse_nominatim(query, results)


def parse_nominatim(query: str, results: Any) -> Place:
    if not isinstance(results, list):
        raise RemoteError("Nominatim returned an unexpected shape")
    if not results:
        raise NotFoundError(f"no place found for {query!r}; pin it as 'Name @ lat,lon'")
    top = results[0]
    names = top.get("namedetails") or {}
    name = names.get("name:en") or top.get("name") or top.get("display_name", query).split(",")[0]
    return Place(
        query=query,
        name=name.strip(),
        lon=float(top["lon"]),
        lat=float(top["lat"]),
        area=_area(top.get("address") or {}),
    )


def _area(address: dict[str, Any]) -> str:
    return str(next((address[k] for k in AREA_KEYS if address.get(k)), "")).strip()
