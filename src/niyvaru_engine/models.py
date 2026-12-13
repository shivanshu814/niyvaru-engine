"""Domain types and their JSON round trip. Coordinates are (lon, lat), like GeoJSON."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

Coord = tuple[float, float]  # (lon, lat)


@dataclass(frozen=True)
class Place:
    query: str
    name: str
    lon: float
    lat: float
    area: str = ""  # city or town, for prompts

    @property
    def coord(self) -> Coord:
        return (self.lon, self.lat)


@dataclass(frozen=True)
class Route:
    distance_m: float
    duration_s: float
    coords: list[Coord]
    source: str


@dataclass(frozen=True)
class Landmark:
    name: str
    kind: str
    lon: float
    lat: float

    @property
    def coord(self) -> Coord:
        return (self.lon, self.lat)


@dataclass
class Shot:
    id: str
    label: str
    progress: float  # 0.0 at the start of the route, 1.0 at the end
    image_prompt: str
    motion_prompt: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.progress <= 1.0:
            raise ValueError(f"shot {self.id}: progress must be within [0, 1], got {self.progress}")
        if not self.id or not self.id.isalnum():
            raise ValueError(f"shot id must be non-empty and alphanumeric, got {self.id!r}")


@dataclass
class Project:
    slug: str
    origin: Place
    destination: Place
    route: Route
    landmarks: list[Landmark] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)
    style: str = ""
    context: str = ""  # free-text scene hint added to every image prompt, e.g. "pilgrims in white ihram"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Project:
        route = data["route"]
        return cls(
            slug=data["slug"],
            origin=Place(**data["origin"]),
            destination=Place(**data["destination"]),
            route=Route(
                distance_m=float(route["distance_m"]),
                duration_s=float(route["duration_s"]),
                coords=[(float(lon), float(lat)) for lon, lat in route["coords"]],
                source=route["source"],
            ),
            landmarks=[Landmark(**lm) for lm in data.get("landmarks", [])],
            shots=[Shot(**s) for s in data.get("shots", [])],
            style=data.get("style", ""),
            context=data.get("context", ""),
        )
