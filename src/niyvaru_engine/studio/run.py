"""The studio's job: prompt to brief, plan with director prompts, keyframes, clips, compose."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from niyvaru_engine import pipeline
from niyvaru_engine.config import Settings
from niyvaru_engine.director import Brief, Director, brief_from_text
from niyvaru_engine.errors import RemoteError
from niyvaru_engine.models import Project, Shot
from niyvaru_engine.plan.shots import DEFAULT_STYLE
from niyvaru_engine.progress import ProgressEvent
from niyvaru_engine.render.base import ImageBackend, VideoBackend
from niyvaru_engine.store import slugify
from niyvaru_engine.studio.jobs import JobContext

log = logging.getLogger(__name__)
DEFAULT_LIGHT = "golden hour, soft warm light"
MAX_SLUG_BASE = 48


@dataclass(frozen=True)
class Backends:
    """Factories for one job. `token` is the person's Hugging Face token ("" when the host's own is used)."""

    director: Callable[[], Director | None]
    image: Callable[[str], ImageBackend]
    video: Callable[[str, str], VideoBackend]  # (model, token)
    stills: Callable[[], VideoBackend]


def style_for(mood: str) -> str:
    return DEFAULT_STYLE.replace(DEFAULT_LIGHT, mood) if mood else DEFAULT_STYLE


def _brief(ctx: JobContext, director: Director | None) -> Brief:
    ctx.emit(ProgressEvent("director", "started", message="reading the prompt"))
    started = time.monotonic()
    if director is not None:
        try:
            brief = director.brief(ctx.job.prompt)
        except RemoteError as err:
            log.warning("director brief failed, trying the plain from-to form: %s", err)
            ctx.emit(ProgressEvent("director", "fallback", message=f"{err}; reading it as 'from A to B'"))
            brief = brief_from_text(ctx.job.prompt)
    else:
        brief = brief_from_text(ctx.job.prompt)
    ctx.emit(
        ProgressEvent(
            "director",
            "done",
            elapsed_s=time.monotonic() - started,
            message=f"{brief.origin} to {brief.destination}"
            + (f" | {brief.scene}" if brief.scene else "")
            + (f" | {brief.mood}" if brief.mood else ""),
        )
    )
    return brief


def make_runner(settings: Settings, backends: Backends) -> Callable[[JobContext], str]:
    def run(ctx: JobContext) -> str:
        director = backends.director()
        try:
            brief = _brief(ctx, director)
            title = brief.title or f"{brief.origin} to {brief.destination}"
            slug = f"{slugify(title)[:MAX_SLUG_BASE].strip('-')}-{ctx.job.id[:6]}"
            ctx.update(title=title, slug=slug)

            def rewrite(project: Project) -> list[Shot]:
                if director is None:
                    return project.shots
                ctx.emit(ProgressEvent("director", "started", message="writing shot prompts from the route"))
                started = time.monotonic()
                shots, kept = director.write_shots(project)
                note = f"kept template prompts for shots {', '.join(kept)}" if kept else "all shots rewritten"
                ctx.emit(
                    ProgressEvent("director", "done", elapsed_s=time.monotonic() - started, message=note)
                )
                return shots

            store, project = pipeline.plan(
                settings,
                brief.origin,
                brief.destination,
                slug=slug,
                walk_shots=brief.walk_shots,
                context=brief.scene,
                force=True,
                rewrite=rewrite,
                progress=ctx,
            )
            if project.style != style_for(brief.mood):
                project.style = style_for(brief.mood)
                store.save(project)
        finally:
            if director is not None:
                director.close()

        token = ctx.job.token
        pipeline.keyframes(store, backends.image(token), progress=ctx)
        video = backends.video(ctx.job.video_model, token)
        fallback = None if ctx.job.video_model == "stills" else backends.stills()
        pipeline.clips(store, video, fallback=fallback, progress=ctx)
        pipeline.compose(store, settings, video.name, progress=ctx)
        return str(store.output(video.name).relative_to(store.dir))

    return run
