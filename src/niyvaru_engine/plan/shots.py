"""Deterministic shot planner.

The plan follows the arc of a travel reel: establish the place from above, leave the origin, walk past the
landmarks that are really on the route, arrive. Every name in a prompt or label comes from OSM data.
Image prompts never ask for text, because generated lettering comes out misspelled; labels are drawn later.
"""

from __future__ import annotations

from collections.abc import Sequence

from niyvaru_engine.geo.geometry import progress_along_path
from niyvaru_engine.models import Landmark, Place, Route, Shot

DEFAULT_STYLE = (
    "photorealistic, cinematic, golden hour, soft warm light, sharp detail, 35mm film look, natural colors, "
    "no text, no captions, no logos, no watermark"
)
MIN_WALK_SHOTS = 1
MAX_WALK_SHOTS = 6
LANDMARK_WINDOW = 0.2  # a landmark may anchor a walk shot if it is within this fraction of the route


def plan_shots(
    origin: Place,
    destination: Place,
    route: Route,
    landmarks: Sequence[Landmark],
    walk_shots: int = 3,
    context: str = "",
) -> list[Shot]:
    if not MIN_WALK_SHOTS <= walk_shots <= MAX_WALK_SHOTS:
        raise ValueError(f"walk_shots must be within {MIN_WALK_SHOTS}..{MAX_WALK_SHOTS}")
    area = destination.area or origin.area
    where = f" in {area}" if area else ""
    people = context or "people walking naturally"

    shots = [
        Shot(
            id="01",
            label=f"{area} from above" if area else "From above",
            progress=0.0,
            image_prompt=(
                f"Cinematic aerial drone photograph above {area or 'the city'}, "
                f"{destination.name} clearly in view, {origin.name} nearby, surrounding streets and skyline"
            ),
            motion_prompt=(
                "Slow aerial drone push forward and gentle descent, smooth and steady, buildings stay rigid"
            ),
        ),
        Shot(
            id="02",
            label=origin.name,
            progress=0.0,
            image_prompt=(
                f"Eye-level street photograph of the entrance of {origin.name}{where}, "
                f"wide pedestrian forecourt, {people}"
            ),
            motion_prompt="Camera at eye level walks slowly forward out of the entrance, steady gimbal shot",
        ),
    ]

    used: set[str] = {origin.name, destination.name}
    anchored = [(progress_along_path(lm.coord, route.coords), lm) for lm in landmarks]
    for i in range(walk_shots):
        fraction = round((i + 1) / (walk_shots + 1), 3)
        landmark = _landmark_near(anchored, fraction, used)
        if landmark is not None:
            used.add(landmark.name)
            label = landmark.name
            scene = f"walking past {landmark.name}{where}"
        else:
            label = f"{round(route.distance_m * fraction):,} m"
            scene = _walk_scene(fraction, where, destination.name)
        shots.append(
            Shot(
                id=f"{i + 3:02d}",
                label=label,
                progress=fraction,
                image_prompt=f"Eye-level first-person street photograph {scene}, {people}",
                motion_prompt=(
                    "First-person forward walk at a calm pace, steady gimbal, "
                    "people walking ahead of the camera, buildings stay rigid"
                ),
            )
        )

    shots.append(
        Shot(
            id=f"{walk_shots + 3:02d}",
            label=destination.name,
            progress=1.0,
            image_prompt=(
                f"Eye-level photograph arriving at {destination.name}{where}, grand entrance ahead, {people}"
            ),
            motion_prompt=(
                "Camera walks slowly forward towards the entrance, gentle tilt up, reverent and calm"
            ),
        )
    )
    return shots


def _walk_scene(fraction: float, where: str, destination: str) -> str:
    """Vary the street by position, so walk shots without a landmark do not all look the same."""
    if fraction < 0.4:
        return (
            f"leaving the hotel district along a wide pedestrian walkway{where}, tall buildings on both sides"
        )
    if fraction < 0.7:
        return f"along a busy pedestrian street{where}, shops at ground level, the way ahead opening up"
    return (
        f"along the last stretch of street{where}, {destination} and its surroundings coming into view ahead"
    )


def _landmark_near(
    anchored: Sequence[tuple[float, Landmark]], fraction: float, used: set[str]
) -> Landmark | None:
    candidates = [
        (abs(progress - fraction), lm)
        for progress, lm in anchored
        if lm.name not in used and abs(progress - fraction) <= LANDMARK_WINDOW
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda c: c[0])[1]
