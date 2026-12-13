"""`niyvaru` command line.

niyvaru plan --from "Address Jabal Omar Makkah" --to "King Fahd Gate Masjid al-Haram"
niyvaru keyframes <slug>
niyvaru clips <slug> -m wan          # or ltx, or stills (free, local)
niyvaru compose <slug> -m wan
niyvaru run --from ... --to ... -m wan
niyvaru show <slug>
niyvaru studio                       # web app: prompt in, live progress, video out
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from niyvaru_engine import pipeline
from niyvaru_engine.compose.ffmpeg import StillsMotion
from niyvaru_engine.config import Settings
from niyvaru_engine.errors import ConfigError, EngineError, QuotaError
from niyvaru_engine.render.base import VideoBackend
from niyvaru_engine.render.hf_space import VIDEO_BACKENDS
from niyvaru_engine.render.mflux import MfluxZImage
from niyvaru_engine.store import ProjectStore, slugify

MODELS = (*VIDEO_BACKENDS, "stills")
log = logging.getLogger("niyvaru")


def _video_backend(settings: Settings, model: str) -> VideoBackend:
    if model == "stills":
        return StillsMotion(settings.ffmpeg_bin)
    return VIDEO_BACKENDS[model](settings.hf_token())


def _image_backend(settings: Settings) -> MfluxZImage:
    try:
        token: str | None = settings.hf_token()
    except ConfigError:
        token = None  # optional for keyframes: only speeds up the first model download
    return MfluxZImage(settings.mflux_bin, hf_token=token)


def _store(settings: Settings, slug: str) -> ProjectStore:
    return ProjectStore(settings.projects_dir, slugify(slug))


def _only(values: Sequence[str] | None) -> list[str]:
    return [v.zfill(2) for v in values or []]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="niyvaru", description="Real route in, cinematic walking video out."
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_route_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--from", dest="origin", required=True, help="start place, e.g. a hotel")
        p.add_argument("--to", dest="destination", required=True, help="destination place")
        p.add_argument("--slug", help="project folder name (default: from the place names)")
        p.add_argument("--walk-shots", type=int, default=3, help="shots between start and arrival (1-6)")
        p.add_argument(
            "--context", default="", help='scene hint for every image, e.g. "pilgrims in white ihram"'
        )
        p.add_argument("--replan", action="store_true", help="overwrite an existing plan")

    p = sub.add_parser("plan", help="geocode, route, landmarks, shot list")
    add_route_args(p)

    for name, help_text in (("keyframes", "render keyframes on this Mac"), ("show", "print the plan")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("slug")
        if name == "keyframes":
            p.add_argument("--shot", action="append", help="only this shot id (repeatable)")
            p.add_argument("--force", action="store_true", help="re-render existing keyframes")

    p = sub.add_parser("clips", help="animate keyframes into clips")
    p.add_argument("slug")
    p.add_argument("-m", "--model", choices=MODELS, default="wan")
    p.add_argument("--seconds", type=float, default=5.0)
    p.add_argument("--shot", action="append")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("compose", help="overlays + crossfades into the final MP4")
    p.add_argument("slug")
    p.add_argument("-m", "--model", choices=MODELS, default="wan")

    p = sub.add_parser("studio", help="web app: type a prompt, watch the video being made")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default: this machine only)")
    p.add_argument("--port", type=int, default=8000)

    p = sub.add_parser("run", help="every stage, resuming where it stopped")
    add_route_args(p)
    p.add_argument("-m", "--model", choices=MODELS, default="wan")
    p.add_argument("--seconds", type=float, default=5.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Keep third-party request logs quiet; they add noise and echo full URLs.
    for noisy in ("httpx", "httpx2", "httpcore", "gradio_client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = Settings.from_env()
    try:
        return _dispatch(args, settings)
    except QuotaError as err:
        log.error("%s. Finished work is saved; run the same command again later to resume.", err)
        return 3
    except EngineError as err:
        log.error("%s", err)
        return 2
    except ValueError as err:
        log.error("invalid input: %s", err)
        return 2


def _studio(settings: Settings, host: str, port: int) -> int:
    import uvicorn  # imported here so the plain CLI does not pay for the web stack

    from niyvaru_engine.director import Director
    from niyvaru_engine.studio.jobs import JobManager
    from niyvaru_engine.studio.run import Backends, make_runner
    from niyvaru_engine.studio.server import create_app

    def director() -> Director | None:
        if settings.director_url.lower() == "off":
            return None
        return Director(settings.director_url, settings.director_model)

    backends = Backends(
        director=director,
        image=lambda: _image_backend(settings),
        video=lambda model: _video_backend(settings, model),
        stills=lambda: StillsMotion(settings.ffmpeg_bin),
    )
    manager = JobManager(make_runner(settings, backends), settings.projects_dir / "_studio")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        log.warning("studio has no login; binding to %s exposes it to the network", host)
    log.info("studio: http://%s:%d  (director: %s)", host, port, settings.director_url)
    uvicorn.run(create_app(manager, settings.projects_dir), host=host, port=port, log_level="warning")
    return 0


def _dispatch(args: argparse.Namespace, settings: Settings) -> int:
    if args.command == "studio":
        return _studio(settings, args.host, args.port)
    if args.command in {"plan", "run"}:
        store, project = pipeline.plan(
            settings,
            args.origin,
            args.destination,
            slug=args.slug,
            walk_shots=args.walk_shots,
            context=args.context,
            force=args.replan,
        )
        log.info(
            "plan %s: %d m, %d shots -> %s",
            project.slug, round(project.route.distance_m), len(project.shots), store.project_file,
        )  # fmt: skip
        if args.command == "plan":
            return 0
        log.info(pipeline.keyframes(store, _image_backend(settings)).summary())
        log.info(pipeline.clips(store, _video_backend(settings, args.model), seconds=args.seconds).summary())
        log.info("video: %s", pipeline.compose(store, settings, args.model))
        return 0

    store = _store(settings, args.slug)
    if args.command == "show":
        project = store.load()
        print(f"{project.origin.name} -> {project.destination.name}: {round(project.route.distance_m)} m")
        for shot in project.shots:
            print(f"  {shot.id}  {shot.progress:>5.2f}  {shot.label}")
        return 0
    if args.command == "keyframes":
        report = pipeline.keyframes(store, _image_backend(settings), only=_only(args.shot), force=args.force)
        log.info(report.summary())
        return 0
    if args.command == "clips":
        backend = _video_backend(settings, args.model)
        report = pipeline.clips(store, backend, seconds=args.seconds, only=_only(args.shot), force=args.force)
        log.info(report.summary())
        return 0
    if args.command == "compose":
        log.info("video: %s", pipeline.compose(store, settings, args.model))
        return 0
    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
