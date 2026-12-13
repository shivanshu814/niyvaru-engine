"""Pinned places that Nominatim cannot find by name (for example the gates of Masjid al-Haram).

Matching is exact on purpose: a query matches when, after dropping trailing location words such as
"Makkah" or "Masjid al-Haram", it equals a name or alias. "King Fahd Gate Masjid al-Haram Makkah" matches,
while a hotel such as "Swissotel Al Haram" does not turn into the mosque.
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources

from niyvaru_engine.models import Place

TRAILING_LOCATIONS = (
    "makkah al mukarramah",
    "masjid al haram",
    "saudi arabia",
    "makkah",
    "mecca",
    "makka",
    "ksa",
)


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _strip_locations(q: str) -> str:
    changed = True
    while changed:
        changed = False
        for suffix in TRAILING_LOCATIONS:
            if q != suffix and q.endswith(" " + suffix):
                q = q[: -len(suffix) - 1].strip()
                changed = True
    return q


@cache
def _index() -> dict[str, Place]:
    raw = json.loads(resources.files("niyvaru_engine.data").joinpath("places.json").read_text("utf-8"))
    index: dict[str, Place] = {}
    for p in raw["places"]:
        place = Place(
            query=p["name"], name=p["name"], lon=float(p["lon"]), lat=float(p["lat"]), area=p["area"]
        )
        for key in (p["name"], *p.get("aliases", [])):
            index[_norm(key)] = place
    return index


def lookup(query: str) -> Place | None:
    """Return the pinned place for this query, or None to fall back to Nominatim."""
    q = _norm(query)
    hit = _index().get(q) or _index().get(_strip_locations(q))
    if hit is None:
        return None
    return Place(query=query, name=hit.name, lon=hit.lon, lat=hit.lat, area=hit.area)
