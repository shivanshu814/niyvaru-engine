"""Small builders for test data, so each test states only what it cares about."""

from __future__ import annotations

from niyvaru_engine.models import Coord, Landmark, Place, Project, Route, Shot

# A straight ~1 km path going east at the equator: 0.001 deg lon is ~111 m.
STRAIGHT: list[Coord] = [(0.000 + i * 0.001, 0.0) for i in range(10)]


def place(name: str = "Hotel A", lon: float = 0.0, lat: float = 0.0, area: str = "Testville") -> Place:
    return Place(query=name, name=name, lon=lon, lat=lat, area=area)


def route(coords: list[Coord] | None = None, distance_m: float = 1000.0, duration_s: float = 720.0) -> Route:
    return Route(distance_m=distance_m, duration_s=duration_s, coords=coords or STRAIGHT, source="test")


def landmark(name: str, lon: float, lat: float = 0.0, kind: str = "historic=*") -> Landmark:
    return Landmark(name=name, kind=kind, lon=lon, lat=lat)


def shot(shot_id: str = "01", progress: float = 0.0, label: str = "Start") -> Shot:
    return Shot(id=shot_id, label=label, progress=progress, image_prompt="a street", motion_prompt="walk")


def project(shots: list[Shot] | None = None, slug: str = "test-route") -> Project:
    return Project(
        slug=slug,
        origin=place("Hotel A", lon=STRAIGHT[0][0]),
        destination=place("Gate B", lon=STRAIGHT[-1][0]),
        route=route(),
        shots=shots
        if shots is not None
        else [shot("01", 0.0), shot("02", 0.5, "Middle"), shot("03", 1.0, "End")],
        style="photorealistic",
    )
