from pathlib import Path

import httpx
import pytest

from niyvaru_engine import pipeline
from niyvaru_engine.errors import NotFoundError, QuotaError
from niyvaru_engine.geo.http import GeoHttp, RateLimiter


class FakeImages:
    name = "fake-image"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def render(self, prompt: str, out: Path, width: int, height: int, seed: int) -> None:
        self.prompts.append(prompt)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"png")


class FakeVideo:
    name = "fake"

    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail_on = fail_on

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None:
        if image.stem == self.fail_on:
            raise QuotaError("quota used up")
        self.calls.append((image.stem, seed))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")


def test_keyframes_adds_style_and_skips_existing(store):
    store.keyframe("02").parent.mkdir(parents=True)
    store.keyframe("02").write_bytes(b"old")
    images = FakeImages()
    report = pipeline.keyframes(store, images)
    assert report.done == ["01", "03"]
    assert report.skipped == ["02"]
    assert images.prompts[0] == "a street. photorealistic."
    assert store.keyframe("02").read_bytes() == b"old"


def test_keyframes_force_and_only(store):
    pipeline.keyframes(store, FakeImages())
    report = pipeline.keyframes(store, FakeImages(), only=["03"], force=True)
    assert report.done == ["03"]


def test_unknown_shot_id_is_rejected(store):
    with pytest.raises(NotFoundError, match="99"):
        pipeline.keyframes(store, FakeImages(), only=["99"])


def test_clips_need_keyframes(store):
    with pytest.raises(NotFoundError, match="keyframe 01"):
        pipeline.clips(store, FakeVideo())


def test_clips_use_stable_seeds_and_keep_finished_work_on_quota_stop(store):
    pipeline.keyframes(store, FakeImages())
    video = FakeVideo(fail_on="03")
    with pytest.raises(QuotaError):
        pipeline.clips(store, video)
    assert video.calls == [("01", 8), ("02", 9)]
    assert store.clip("fake", "01").is_file()
    assert not store.clip("fake", "03").exists()

    resumed = pipeline.clips(store, FakeVideo())
    assert resumed.skipped == ["01", "02"]
    assert resumed.done == ["03"]


def test_compose_lists_missing_clips(store, settings):
    with pytest.raises(NotFoundError, match="01, 02, 03"):
        pipeline.compose(store, settings, "fake")


def test_overlays_are_drawn_for_every_shot(store, settings):
    report = pipeline.overlays(store, settings)
    assert report.done == ["01", "02", "03"]
    assert all(store.overlay(i).is_file() for i in report.done)


def geo_transport(overpass_status: int = 502) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            q = request.url.params["q"]
            lon = "0.0" if q == "Hotel" else "0.009"
            return httpx.Response(200, json=[{"lat": "0.0", "lon": lon, "name": q, "address": {"city": "T"}}])
        if "/route/v1/foot/" in request.url.path:
            coords = [[0.0, 0.0], [0.009, 0.0]]
            route = {"distance": 1000, "duration": 720, "geometry": {"coordinates": coords}}
            return httpx.Response(200, json={"code": "Ok", "routes": [route]})
        return httpx.Response(overpass_status)

    return httpx.MockTransport(handler)


def test_plan_end_to_end_with_fake_services_and_overpass_down(settings):
    def http_factory() -> GeoHttp:
        return GeoHttp("ua", max_attempts=1, limiter=RateLimiter({}), transport=geo_transport())

    store, project = pipeline.plan(settings, "Hotel", "Gate", walk_shots=2, http_factory=http_factory)
    assert project.slug == "hotel-to-gate"
    assert project.landmarks == []
    assert len(project.shots) == 5
    assert store.load() == project


def test_plan_keeps_an_edited_plan_unless_forced(settings):
    def http_factory() -> GeoHttp:
        return GeoHttp("ua", max_attempts=1, limiter=RateLimiter({}), transport=geo_transport())

    store, project = pipeline.plan(settings, "Hotel", "Gate", http_factory=http_factory)
    project.shots[0].label = "edited"
    store.save(project)
    _, kept = pipeline.plan(settings, "Hotel", "Gate", http_factory=http_factory)
    assert kept.shots[0].label == "edited"
    _, fresh = pipeline.plan(settings, "Hotel", "Gate", force=True, http_factory=http_factory)
    assert fresh.shots[0].label != "edited"
