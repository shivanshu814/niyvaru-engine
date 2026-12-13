"""Stage orchestration. Each stage reads the project, writes files, and skips work already on disk."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field

from niyvaru_engine.compose import ffmpeg as ff
from niyvaru_engine.compose.overlay import render_overlay
from niyvaru_engine.config import Settings
from niyvaru_engine.errors import NotFoundError, RemoteError
from niyvaru_engine.geo.geocode import geocode
from niyvaru_engine.geo.http import GeoHttp
from niyvaru_engine.geo.landmarks import landmarks_near
from niyvaru_engine.geo.routing import walking_route
from niyvaru_engine.models import Coord, Landmark, Project, Shot
from niyvaru_engine.plan.shots import DEFAULT_STYLE, plan_shots
from niyvaru_engine.render.base import ImageBackend, VideoBackend
from niyvaru_engine.store import ProjectStore, slugify

log = logging.getLogger(__name__)

KEYFRAME_W, KEYFRAME_H = 1280, 720
BASE_SEED = 7


@dataclass
class StageReport:
    stage: str
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return f"{self.stage}: {len(self.done)} done, {len(self.skipped)} already there"


def shot_seed(shot: Shot) -> int:
    return BASE_SEED + int(shot.id)


def _selected(project: Project, only: Collection[str]) -> list[Shot]:
    unknown = set(only) - {s.id for s in project.shots}
    if unknown:
        raise NotFoundError(f"unknown shot ids: {', '.join(sorted(unknown))}")
    return [s for s in project.shots if not only or s.id in only]


def plan(
    settings: Settings,
    origin_query: str,
    destination_query: str,
    *,
    slug: str | None = None,
    walk_shots: int = 3,
    context: str = "",
    force: bool = False,
    http_factory: Callable[[], GeoHttp] | None = None,
) -> tuple[ProjectStore, Project]:
    """Geocode, route, find landmarks and write the shot list. An existing plan is kept unless `force`."""
    slug = slugify(slug or f"{origin_query} to {destination_query}")
    store = ProjectStore(settings.projects_dir, slug)
    if store.exists() and not force:
        log.info("plan exists at %s; keeping it (use --force to replan)", store.project_file)
        return store, store.load()

    make_http = http_factory or (lambda: GeoHttp(settings.user_agent, timeout_s=settings.http_timeout_s))
    with make_http() as http:
        origin = geocode(http, settings.nominatim_url, origin_query)
        destination = geocode(http, settings.nominatim_url, destination_query)
        route = walking_route(http, settings.osrm_foot_url, origin, destination)
        landmarks = _landmarks_any_mirror(http, settings.overpass_urls, route.coords)

    project = Project(
        slug=slug,
        origin=origin,
        destination=destination,
        route=route,
        landmarks=landmarks,
        shots=plan_shots(origin, destination, route, landmarks, walk_shots=walk_shots, context=context),
        style=DEFAULT_STYLE,
        context=context,
    )
    store.save(project)
    return store, project


def _landmarks_any_mirror(http: GeoHttp, urls: Sequence[str], coords: Sequence[Coord]) -> list[Landmark]:
    """Landmarks enrich the plan but are optional: try each Overpass mirror, then plan without them."""
    for url in urls:
        try:
            return landmarks_near(http, url, coords)
        except RemoteError as err:
            log.warning("landmarks from %s unavailable: %s", url, err)
    log.warning("planning without landmarks")
    return []


def keyframes(
    store: ProjectStore, backend: ImageBackend, *, only: Collection[str] = (), force: bool = False
) -> StageReport:
    project = store.load()
    report = StageReport("keyframes")
    for shot in _selected(project, only):
        out = store.keyframe(shot.id)
        if out.is_file() and not force:
            report.skipped.append(shot.id)
            continue
        prompt = f"{shot.image_prompt}. {project.style}." if project.style else shot.image_prompt
        log.info("keyframe %s: rendering with %s (%s)", shot.id, backend.name, shot.label)
        started = time.monotonic()
        backend.render(prompt, out, KEYFRAME_W, KEYFRAME_H, shot_seed(shot))
        log.info("keyframe %s in %.0fs", shot.id, time.monotonic() - started)
        report.done.append(shot.id)
    return report


def clips(
    store: ProjectStore,
    backend: VideoBackend,
    *,
    seconds: float = 5.0,
    only: Collection[str] = (),
    force: bool = False,
) -> StageReport:
    """Animate keyframes. On QuotaError the clips finished so far stay on disk; rerun to resume."""
    project = store.load()
    report = StageReport(f"clips:{backend.name}")
    for shot in _selected(project, only):
        out = store.clip(backend.name, shot.id)
        if out.is_file() and not force:
            report.skipped.append(shot.id)
            continue
        frame = store.keyframe(shot.id)
        if not frame.is_file():
            raise NotFoundError(f"keyframe {shot.id} missing; run `niyvaru keyframes` first")
        prompt = f"{shot.motion_prompt}. Photorealistic, cinematic, natural motion, stable architecture."
        log.info("clip %s: animating with %s (%s)", shot.id, backend.name, shot.label)
        started = time.monotonic()
        backend.animate(frame, prompt, out, seconds, shot_seed(shot))
        log.info("clip %s/%s in %.0fs", backend.name, shot.id, time.monotonic() - started)
        report.done.append(shot.id)
    return report


def overlays(store: ProjectStore, settings: Settings) -> StageReport:
    """Always redrawn: they are cheap and must follow any edit to the plan."""
    project = store.load()
    report = StageReport("overlays")
    for shot in project.shots:
        render_overlay(project, shot, store.overlay(shot.id), settings.font_path)
        report.done.append(shot.id)
    return report


def compose(store: ProjectStore, settings: Settings, model: str) -> str:
    project = store.load()
    missing = [s.id for s in project.shots if not store.clip(model, s.id).is_file()]
    if missing:
        raise NotFoundError(
            f"clips missing for {model}: {', '.join(missing)}; run `niyvaru clips -m {model}`"
        )
    overlays(store, settings)
    segments = [
        ff.Segment(
            clip=store.clip(model, s.id),
            overlay=store.overlay(s.id),
            duration_s=ff.probe_duration(settings.ffprobe_bin, store.clip(model, s.id)),
        )
        for s in project.shots
    ]
    out = store.output(model)
    ff.compose(settings.ffmpeg_bin, segments, out)
    return str(out)
