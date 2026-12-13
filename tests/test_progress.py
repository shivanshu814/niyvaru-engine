from pathlib import Path

import pytest
from test_pipeline import FakeImages, FakeVideo, geo_transport

from niyvaru_engine import pipeline
from niyvaru_engine.errors import EngineError, QuotaError, RenderError
from niyvaru_engine.geo.http import GeoHttp, RateLimiter
from niyvaru_engine.models import Shot
from niyvaru_engine.progress import ProgressEvent


class Recorder:
    def __init__(self) -> None:
        self.events: list[ProgressEvent] = []

    def emit(self, event: ProgressEvent) -> None:
        self.events.append(event)

    def pairs(self) -> list[tuple[str, str, str | None]]:
        return [(e.stage, e.status, e.shot) for e in self.events]


class QuotaVideo(FakeVideo):
    name = "wan"

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None:
        raise QuotaError("quota used up")


class StillsVideo(FakeVideo):
    name = "stills"


def test_keyframes_emit_started_done_and_skipped(store):
    store.keyframe("02").parent.mkdir(parents=True)
    store.keyframe("02").write_bytes(b"old")
    rec = Recorder()
    pipeline.keyframes(store, FakeImages(), progress=rec)
    assert rec.pairs() == [
        ("keyframes", "started", "01"),
        ("keyframes", "done", "01"),
        ("keyframes", "skipped", "02"),
        ("keyframes", "started", "03"),
        ("keyframes", "done", "03"),
    ]
    done = rec.events[1]
    assert done.artifact == "keyframes/01.png"
    assert done.elapsed_s is not None and done.elapsed_s >= 0


def test_keyframe_failure_is_reported_then_raised(store):
    class Broken(FakeImages):
        def render(self, *args, **kwargs):
            raise RenderError("out of memory")

    rec = Recorder()
    with pytest.raises(RenderError):
        pipeline.keyframes(store, Broken(), progress=rec)
    assert rec.events[-1].status == "failed"
    assert "out of memory" in rec.events[-1].message


def test_clips_switch_to_fallback_on_quota_and_say_so(store):
    pipeline.keyframes(store, FakeImages())
    rec = Recorder()
    stills = StillsVideo()
    report = pipeline.clips(store, QuotaVideo(), fallback=stills, progress=rec)
    assert report.done == ["01", "02", "03"]
    assert [c[0] for c in stills.calls] == ["01", "02", "03"]
    statuses = [e.status for e in rec.events if e.status != "started"]
    assert statuses == ["fallback", "fallback", "fallback"]
    assert store.clip("wan", "03").is_file()  # compose finds every clip under the requested model
    assert "quota" in rec.events[1].message


def test_clips_without_fallback_report_failure(store):
    pipeline.keyframes(store, FakeImages())
    rec = Recorder()
    with pytest.raises(QuotaError):
        pipeline.clips(store, QuotaVideo(), progress=rec)
    assert rec.pairs()[-1] == ("clips", "failed", "01")


def test_compose_reports_failure(store, settings):
    rec = Recorder()
    with pytest.raises(Exception, match="clips missing"):
        pipeline.compose(store, settings, "wan", progress=rec)
    assert rec.pairs() == [("compose", "started", None), ("compose", "failed", None)]


def _http() -> GeoHttp:
    return GeoHttp("ua", max_attempts=1, limiter=RateLimiter({}), transport=geo_transport())


def test_plan_emits_route_and_plan_and_applies_rewrite(settings):
    rec = Recorder()

    def rewrite(project):
        return [
            Shot(s.id, s.label, s.progress, "director: " + s.image_prompt, s.motion_prompt)
            for s in project.shots
        ]

    _, project = pipeline.plan(settings, "Hotel", "Gate", http_factory=_http, rewrite=rewrite, progress=rec)
    assert all(s.image_prompt.startswith("director: ") for s in project.shots)
    assert rec.pairs() == [("route", "started", None), ("route", "done", None), ("plan", "started", None),
                           ("plan", "done", None)]  # fmt: skip
    assert "1000 m" in rec.events[1].message


def test_plan_keeps_template_shots_when_rewrite_fails(settings):
    rec = Recorder()

    def rewrite(project):
        raise ValueError("model returned nonsense")

    _, project = pipeline.plan(settings, "Hotel", "Gate", http_factory=_http, rewrite=rewrite, progress=rec)
    assert not project.shots[0].image_prompt.startswith("director")
    assert ("plan", "fallback", None) in rec.pairs()


def test_existing_plan_reports_skipped(settings):
    pipeline.plan(settings, "Hotel", "Gate", http_factory=_http)
    rec = Recorder()
    pipeline.plan(settings, "Hotel", "Gate", http_factory=_http, progress=rec)
    assert rec.pairs() == [("route", "skipped", None), ("plan", "skipped", None)]


def test_route_failure_is_reported(settings):
    import httpx

    def handler(request):
        return httpx.Response(200, json=[])

    def http():
        return GeoHttp("ua", max_attempts=1, limiter=RateLimiter({}), transport=httpx.MockTransport(handler))

    rec = Recorder()
    with pytest.raises(EngineError):
        pipeline.plan(settings, "Nowhere", "Gate", http_factory=http, progress=rec)
    assert rec.pairs() == [("route", "started", None), ("route", "failed", None)]
    assert rec.events[-1].message


def test_failing_fallback_is_reported(store):
    class BrokenStills(FakeVideo):
        name = "stills"

        def animate(self, *args, **kwargs):
            raise RenderError("ffmpeg crashed")

    pipeline.keyframes(store, FakeImages())
    rec = Recorder()
    with pytest.raises(RenderError):
        pipeline.clips(store, QuotaVideo(), fallback=BrokenStills(), progress=rec)
    assert rec.pairs()[-1] == ("clips", "failed", "01")
    assert "stills fallback failed" in rec.events[-1].message
