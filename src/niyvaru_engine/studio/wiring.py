"""Builds the studio app from settings: local (this Mac renders) or hosted (each person's ZeroGPU quota)."""

from __future__ import annotations

import logging
import shutil

from fastapi import FastAPI

from niyvaru_engine.compose.ffmpeg import StillsMotion
from niyvaru_engine.config import Settings
from niyvaru_engine.director import Director
from niyvaru_engine.errors import ConfigError
from niyvaru_engine.render.base import ImageBackend, VideoBackend
from niyvaru_engine.render.hf_space import VIDEO_BACKENDS, HFSpaceZImage
from niyvaru_engine.render.mflux import MfluxZImage
from niyvaru_engine.store import ProjectStore
from niyvaru_engine.studio.jobs import Job, JobManager
from niyvaru_engine.studio.run import Backends, make_runner
from niyvaru_engine.studio.server import create_app

log = logging.getLogger(__name__)


def _host_token(settings: Settings) -> str:
    try:
        return settings.hf_token()
    except ConfigError:
        return ""


def build_backends(settings: Settings) -> Backends:
    def director() -> Director | None:
        if settings.director_url.lower() == "off":
            return None
        return Director(
            settings.director_url, settings.director_model, api_key=settings.director_api_key or None
        )

    def image(token: str) -> ImageBackend:
        if settings.hosted:
            return HFSpaceZImage(token)
        return MfluxZImage(settings.mflux_bin, hf_token=token or _host_token(settings) or None)

    def video(model: str, token: str) -> VideoBackend:
        if model == "stills":
            return StillsMotion(settings.ffmpeg_bin)
        return VIDEO_BACKENDS[model](token or settings.hf_token())

    return Backends(
        director=director, image=image, video=video, stills=lambda: StillsMotion(settings.ffmpeg_bin)
    )


def build_app(settings: Settings) -> FastAPI:
    def evict(job: Job) -> None:
        if settings.hosted and job.slug:  # a shared host keeps disk bounded; a local studio keeps everything
            shutil.rmtree(ProjectStore(settings.projects_dir, job.slug).dir, ignore_errors=True)

    manager = JobManager(
        make_runner(settings, build_backends(settings)), settings.projects_dir / "_studio", on_evict=evict
    )
    return create_app(
        manager, settings.projects_dir, hosted=settings.hosted, host_token=lambda: _host_token(settings)
    )
