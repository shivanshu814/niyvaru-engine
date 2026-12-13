import json
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_pipeline import FakeImages, FakeVideo, geo_transport

from niyvaru_engine import pipeline
from niyvaru_engine.director import Director
from niyvaru_engine.errors import QuotaError
from niyvaru_engine.geo.http import GeoHttp, RateLimiter
from niyvaru_engine.progress import ProgressEvent
from niyvaru_engine.store import ProjectStore
from niyvaru_engine.studio.jobs import Busy, Job, JobContext, JobManager, QueueFull
from niyvaru_engine.studio.run import Backends, make_runner, style_for
from niyvaru_engine.studio.server import create_app


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        self.t += 1
        return self.t


def manager(tmp_path: Path, runner=None, **kw) -> JobManager:
    return JobManager(runner or (lambda ctx: "out/x.mp4"), tmp_path / "_studio", clock=Clock(), **kw)


# ---- job manager ----


def test_job_lifecycle_records_events_and_log(tmp_path):
    def runner(ctx: JobContext) -> str:
        ctx.update(title="T", slug="s")
        ctx.emit(ProgressEvent("plan", "done", message="3 shots"))
        return "out/s.mp4"

    m = manager(tmp_path, runner)
    job = m.submit("A to B", "wan")
    m.run_one(job)
    assert (job.status, job.title, job.output) == ("done", "T", "out/s.mp4")
    assert [(e["stage"], e["status"]) for e in job.events] == [
        ("job", "queued"), ("job", "started"), ("plan", "done"), ("job", "done"),
    ]  # fmt: skip
    assert [e["seq"] for e in job.events] == [0, 1, 2, 3]
    lines = (tmp_path / "_studio" / f"{job.id}.jsonl").read_text().splitlines()
    assert len(lines) == 4
    assert json.loads(lines[2])["message"] == "3 shots"


def test_job_failure_is_recorded(tmp_path):
    def runner(ctx: JobContext) -> str:
        raise QuotaError("free GPU quota used up")

    m = manager(tmp_path, runner)
    job = m.submit("A to B", "wan")
    m.run_one(job)
    assert job.status == "failed"
    assert "quota" in job.error
    assert job.events[-1]["status"] == "failed"


def test_update_rejects_unknown_fields(tmp_path):
    m = manager(tmp_path)
    job = m.submit("A to B", "wan")
    with pytest.raises(ValueError):
        m.update(job, prompt="changed")


def test_queue_limit(tmp_path):
    m = manager(tmp_path, max_waiting=1)
    m.submit("A to B", "wan")
    with pytest.raises(QueueFull):
        m.submit("C to D", "wan")


def test_get_rejects_malformed_ids(tmp_path):
    m = manager(tmp_path)
    assert m.get("../etc") is None
    assert m.get("0" * 12) is None


def test_follow_replays_then_waits_then_ends(tmp_path):
    release = threading.Event()

    def runner(ctx: JobContext) -> str:
        release.wait(5)
        return "out/x.mp4"

    m = manager(tmp_path, runner)
    job = m.submit("A to B", "wan")
    worker = threading.Thread(target=m.run_one, args=(job,))
    worker.start()
    seen = []
    for event in m.follow(job.id, wait_s=0.05):
        seen.append(event)
        if event is None:
            release.set()
    worker.join(5)
    statuses = [e["status"] for e in seen if e is not None]
    assert statuses == ["queued", "started", "done"]
    assert None in seen  # a keep-alive was sent while the job worked
    assert list(m.follow(job.id, after=3)) == []
    assert list(m.follow("f" * 12)) == []


def test_worker_thread_runs_queue_and_stops(tmp_path):
    done = threading.Event()

    def runner(ctx: JobContext) -> str:
        done.set()
        return "out/x.mp4"

    m = manager(tmp_path, runner)
    m.start()
    m.submit("A to B", "wan")
    assert done.wait(5)
    m.stop()


def test_log_write_failure_does_not_break_the_job(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    m = JobManager(lambda ctx: "out/x.mp4", blocker / "sub", clock=Clock())
    job = m.submit("A to B", "wan")
    m.run_one(job)
    assert job.status == "done"


# ---- runner ----


def chat(contents: list[str]) -> httpx.MockTransport:
    answers = iter(contents)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": next(answers)}}]})

    return httpx.MockTransport(handler)


class Stills(FakeVideo):
    name = "stills"


class QuotaWan(FakeVideo):
    name = "wan"

    def animate(self, image, prompt, out, seconds, seed):
        raise QuotaError("quota used up")


@pytest.fixture
def geo(monkeypatch):
    def http(settings):
        return GeoHttp("ua", max_attempts=1, limiter=RateLimiter({}), transport=geo_transport())

    real_plan = pipeline.plan

    def plan(settings, *args, **kwargs):
        return real_plan(settings, *args, http_factory=lambda: http(settings), **kwargs)

    monkeypatch.setattr(pipeline, "plan", plan)

    def compose(store, settings, model, progress=None):
        out = store.output(model)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")
        if progress:
            progress.emit(ProgressEvent("compose", "done", artifact=str(out.relative_to(store.dir))))
        return str(out)

    monkeypatch.setattr(pipeline, "compose", compose)


def run_job(settings, tmp_path, backends, prompt="Hotel to Gate", model="wan"):
    m = JobManager(make_runner(settings, backends), tmp_path / "_studio", clock=Clock())
    job = m.submit(prompt, model)
    m.run_one(job)
    return job


def test_runner_end_to_end_with_director_and_quota_fallback(settings, tmp_path, geo):
    brief = '{"from": "Hotel", "to": "Gate", "scene": "families", "mood": "blue hour", "walk_shots": 1,'
    brief += ' "title": "Hotel walk"}'
    shots = json.dumps({"shots": [{"id": f"0{i}", "image_prompt": f"scene {i}"} for i in range(1, 5)]})
    stills = Stills()
    backends = Backends(
        director=lambda: Director("http://llm.test/v1", "m", transport=chat([brief, shots])),
        image=lambda token: FakeImages(),
        video=lambda model, token: QuotaWan(),
        stills=lambda: stills,
    )
    job = run_job(settings, tmp_path, backends)
    assert job.status == "done", job.error
    assert job.title == "Hotel walk"
    assert job.slug is not None and job.slug.startswith("hotel-walk-")
    assert job.output == "out/hotel-walk-wan.mp4".replace("hotel-walk", job.slug)
    project = ProjectStore(settings.projects_dir, job.slug).load()
    assert project.shots[0].image_prompt == "scene 1"
    assert "blue hour" in project.style
    assert project.context == "families"
    stages = {(e["stage"], e["status"]) for e in job.events}
    assert {("director", "done"), ("route", "done"), ("plan", "done"), ("keyframes", "done")} <= stages
    assert ("clips", "fallback") in stages
    assert len(stills.calls) == len(project.shots)


def test_runner_without_director_reads_from_to(settings, tmp_path, geo):
    backends = Backends(
        director=lambda: None,
        image=lambda token: FakeImages(),
        video=lambda m, token: Stills(),
        stills=Stills,
    )
    job = run_job(settings, tmp_path, backends, prompt="from Hotel to Gate", model="stills")
    assert job.status == "done", job.error
    assert job.title == "Hotel to Gate"


def test_runner_falls_back_when_director_is_offline(settings, tmp_path, geo):
    def offline(request):
        raise httpx.ConnectError("refused")

    backends = Backends(
        director=lambda: Director("http://llm.test/v1", "m", transport=httpx.MockTransport(offline)),
        image=lambda token: FakeImages(),
        video=lambda m, token: Stills(),
        stills=Stills,
    )
    job = run_job(settings, tmp_path, backends)
    assert job.status == "done", job.error
    assert ("director", "fallback") in {(e["stage"], e["status"]) for e in job.events}
    assert ("plan", "fallback") in {(e["stage"], e["status"]) for e in job.events}


def test_runner_reports_unreadable_prompt(settings, tmp_path, geo):
    backends = Backends(
        director=lambda: None,
        image=lambda token: FakeImages(),
        video=lambda m, token: Stills(),
        stills=Stills,
    )
    job = run_job(settings, tmp_path, backends, prompt="something nice")
    assert job.status == "failed"
    assert "from <place> to <place>" in job.error


def test_style_for_mood():
    assert "blue hour" in style_for("blue hour")
    assert "golden hour" in style_for("")


# ---- HTTP API ----


@pytest.fixture
def api(tmp_path, settings):
    m = manager(tmp_path)
    with TestClient(create_app(m, settings.projects_dir)) as client:
        client.manager = m  # type: ignore[attr-defined]
        yield client


def test_page_and_static_files_have_security_headers(api):
    page = api.get("/")
    assert page.status_code == 200
    assert "Niyvaru Studio" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert api.get("/static/app.js").headers["content-type"].startswith("text/javascript")
    assert api.get("/static/secret.txt").status_code == 404


def test_submit_validates_input(api):
    bad = api.post("/api/jobs", json={"prompt": "x", "video_model": "sora", "extra": 1})
    assert bad.status_code == 422
    assert bad.headers["content-type"] == "application/problem+json"
    assert set(bad.json()["fields"]) == {"prompt", "video_model", "extra"}
    too_long = api.post("/api/jobs", json={"prompt": "x" * 1001})
    assert too_long.status_code == 422


def test_submit_list_get_and_stream(api):
    created = api.post("/api/jobs", json={"prompt": "Hotel to Gate", "video_model": "stills"})
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert any(j["id"] == job_id for j in api.get("/api/jobs").json())
    for _ in range(100):
        if api.get(f"/api/jobs/{job_id}").json()["status"] == "done":
            break
        threading.Event().wait(0.05)
    detail = api.get(f"/api/jobs/{job_id}").json()
    assert detail["status"] == "done"
    assert [e["stage"] for e in detail["event_log"]] == ["job", "job", "job"]
    body = api.get(f"/api/jobs/{job_id}/events").text
    assert body.count("event: progress") == 3
    assert body.endswith("event: end\ndata: {}\n\n")
    resumed = api.get(f"/api/jobs/{job_id}/events", headers={"Last-Event-ID": "1"}).text
    assert resumed.count("event: progress") == 1
    assert api.get(f"/api/jobs/{job_id}/events?after=2").text.count("event: progress") == 0


def test_unknown_jobs_are_404(api):
    for path in (
        "/api/jobs/abc",
        "/api/jobs/aaaaaaaaaaaa/events",
        "/api/jobs/aaaaaaaaaaaa/files/project.json",
    ):
        response = api.get(path)
        assert response.status_code == 404
        assert response.json()["code"] in {"job_not_found", "http_error"}


def test_queue_full_is_429(tmp_path, settings):
    m = manager(tmp_path, max_waiting=0)
    with TestClient(create_app(m, settings.projects_dir)) as client:
        response = client.post("/api/jobs", json={"prompt": "Hotel to Gate"})
    assert response.status_code == 429
    assert response.json()["code"] == "queue_full"


def test_files_are_served_only_from_the_project(api, settings):
    m = api.manager
    job = m.submit("A to B", "wan")
    m.update(job, slug="demo")
    root = ProjectStore(settings.projects_dir, "demo").dir
    (root / "keyframes").mkdir(parents=True)
    (root / "keyframes" / "01.png").write_bytes(b"png")
    (root / "notes.txt").write_text("private")
    (settings.projects_dir / "secret.png").write_bytes(b"x")

    ok = api.get(f"/api/jobs/{job.id}/files/keyframes/01.png")
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "image/png"
    assert api.get(f"/api/jobs/{job.id}/files/notes.txt").status_code == 404
    assert api.get(f"/api/jobs/{job.id}/files/../secret.png").status_code == 404
    assert api.get(f"/api/jobs/{job.id}/files/%2e%2e/secret.png").status_code == 404
    assert api.get(f"/api/jobs/{job.id}/files/keyframes/02.png").status_code == 404


# ---- hosted mode ----

TOKEN = "hf_" + "a" * 34


@pytest.fixture
def hosted(tmp_path, settings):
    m = manager(tmp_path)
    with TestClient(create_app(m, settings.projects_dir, hosted=True)) as client:
        client.manager = m  # type: ignore[attr-defined]
        yield client


def test_hosted_requires_a_token_and_never_returns_it(hosted):
    assert hosted.get("/api/config").json()["token_required"] is True
    missing = hosted.post("/api/jobs", json={"prompt": "Hotel to Gate"})
    assert (missing.status_code, missing.json()["code"]) == (422, "token_required")
    bad = hosted.post("/api/jobs", json={"prompt": "Hotel to Gate", "hf_token": "not-a-token"})
    assert bad.status_code == 422
    assert "not-a-token" not in bad.text
    ok = hosted.post("/api/jobs", json={"prompt": "Hotel to Gate", "hf_token": TOKEN})
    assert ok.status_code == 201
    assert TOKEN not in ok.text
    assert TOKEN not in hosted.get(f"/api/jobs/{ok.json()['id']}").text


def test_hosted_lists_only_the_jobs_a_page_asks_for(hosted):
    mine = hosted.manager.submit("A to B", "stills", token=TOKEN)
    hosted.manager.submit("C to D", "stills", token="hf_" + "b" * 34)
    assert hosted.get("/api/jobs").json() == []
    listed = hosted.get(f"/api/jobs?ids={mine.id},nonsense").json()
    assert [j["id"] for j in listed] == [mine.id]


def test_one_active_job_per_person(tmp_path):
    m = manager(tmp_path)
    m.submit("A to B", "wan", token=TOKEN)
    with pytest.raises(Busy):
        m.submit("C to D", "wan", token=TOKEN)
    m.submit("C to D", "wan", token="hf_" + "c" * 34)  # someone else is fine
    m.submit("E to F", "wan")  # local jobs without a token are not limited per person


def test_busy_is_409(tmp_path, settings):
    release = threading.Event()
    m = manager(tmp_path, lambda ctx: release.wait(5) and "out/x.mp4")
    with TestClient(create_app(m, settings.projects_dir, hosted=True)) as client:
        first = client.post("/api/jobs", json={"prompt": "Hotel to Gate", "hf_token": TOKEN})
        second = client.post("/api/jobs", json={"prompt": "Hotel to Gate", "hf_token": TOKEN})
        release.set()
    assert first.status_code == 201
    assert (second.status_code, second.json()["code"]) == (409, "busy")


def test_token_is_dropped_after_the_job_and_scrubbed_from_errors(tmp_path):
    seen = {}

    def runner(ctx: JobContext) -> str:
        seen["token"] = ctx.job.token
        raise RuntimeError(f"upstream said: bad token {ctx.job.token}")

    m = manager(tmp_path, runner)
    job = m.submit("A to B", "wan", token=TOKEN)
    m.run_one(job)
    assert seen["token"] == TOKEN
    assert job.token == ""
    assert TOKEN not in job.error and "[token]" in job.error
    assert TOKEN not in (tmp_path / "_studio" / f"{job.id}.jsonl").read_text()
    assert TOKEN not in repr(job)


def test_old_finished_jobs_are_evicted(tmp_path):
    evicted = []
    m = manager(tmp_path, max_kept=1, on_evict=evicted.append)
    first = m.submit("A to B", "wan")
    m.run_one(first)
    second = m.submit("C to D", "wan")
    m.run_one(second)
    m.submit("E to F", "wan")
    assert evicted == [first]
    assert m.get(first.id) is None
    assert m.get(second.id) is not None


def test_wiring_uses_zerogpu_images_when_hosted(tmp_path):
    from niyvaru_engine.config import Settings
    from niyvaru_engine.render.hf_space import HFSpaceWan, HFSpaceZImage
    from niyvaru_engine.render.mflux import MfluxZImage
    from niyvaru_engine.studio.wiring import build_app, build_backends

    hosted_backends = build_backends(Settings(projects_dir=tmp_path, hosted=True, director_url="off"))
    assert isinstance(hosted_backends.image(TOKEN), HFSpaceZImage)
    assert isinstance(hosted_backends.video("wan", TOKEN), HFSpaceWan)
    assert hosted_backends.video("stills", "").name == "stills"
    assert hosted_backends.director() is None

    local = build_backends(Settings(projects_dir=tmp_path))
    assert isinstance(local.image(""), MfluxZImage)
    assert local.director() is not None
    assert build_app(Settings(projects_dir=tmp_path, hosted=True)).title == "Niyvaru Studio"


def test_hosted_eviction_removes_project_files(tmp_path):
    from niyvaru_engine.config import Settings
    from niyvaru_engine.studio import wiring

    settings = Settings(projects_dir=tmp_path, hosted=True)
    captured = {}
    real = wiring.JobManager

    def spy(*args, **kwargs):
        captured["evict"] = kwargs["on_evict"]
        return real(*args, **kwargs)

    wiring.JobManager = spy  # type: ignore[misc]
    try:
        wiring.build_app(settings)
    finally:
        wiring.JobManager = real  # type: ignore[misc]
    folder = ProjectStore(tmp_path, "old-walk").dir
    folder.mkdir(parents=True)
    job = Job("a" * 12, "p", "wan", 0.0, slug="old-walk")
    captured["evict"](job)
    assert not folder.exists()


# ---- account and GPU time ----


def account_transport(who_status=200, quota_status=200, quota=None):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        if request.url.path.endswith("/whoami-v2"):
            return httpx.Response(who_status, json={"name": "abdi", "isPro": False})
        body = quota if quota is not None else {
            "base": 300, "current": 29.3, "resetsAt": "2026-12-14T19:06:09Z",
            "runs": {"used": 6, "limit": 8, "remaining": 2},
        }  # fmt: skip
        return httpx.Response(quota_status, json=body)

    return httpx.MockTransport(handler)


def test_account_check_reads_profile_and_quota():
    from niyvaru_engine.studio.hf_account import check

    acc = check(TOKEN, transport=account_transport())
    assert (acc.name, acc.is_pro, acc.gpu_total_s, acc.runs_left, acc.runs_limit) == (
        "abdi",
        False,
        300.0,
        2,
        8,
    )
    assert acc.gpu_left_s == pytest.approx(29.3)
    assert acc.gpu_resets_at == "2026-12-14T19:06:09Z"


def test_account_check_survives_missing_quota_scope():
    from niyvaru_engine.studio.hf_account import check

    acc = check(TOKEN, transport=account_transport(quota_status=403))
    assert acc.name == "abdi"
    assert acc.gpu_left_s is None


def test_account_check_rejects_bad_tokens_and_reports_outages():
    from niyvaru_engine.errors import RemoteError
    from niyvaru_engine.studio.hf_account import InvalidToken, check

    with pytest.raises(InvalidToken):
        check(TOKEN, transport=account_transport(who_status=401))
    with pytest.raises(RemoteError):
        check(TOKEN, transport=account_transport(who_status=500))

    def down(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(RemoteError, match="unreachable"):
        check(TOKEN, transport=httpx.MockTransport(down))


def test_parse_quota_ignores_junk():
    from niyvaru_engine.studio.hf_account import parse_quota

    assert parse_quota("nope")["gpu_left_s"] is None
    odd = parse_quota({"base": True, "current": -5, "runs": "x", "resetsAt": 3})
    assert odd["gpu_total_s"] is None and odd["gpu_left_s"] == 0.0 and odd["runs_left"] is None
    assert odd["gpu_resets_at"] is None


def test_account_endpoint(tmp_path, settings):
    from niyvaru_engine.errors import RemoteError
    from niyvaru_engine.studio.hf_account import Account, InvalidToken

    def fake_check(token):
        if token == TOKEN:
            return Account("abdi", False, 300.0, 29.0, None, 2, 8)
        if token == "hf_" + "b" * 34:
            raise InvalidToken("Hugging Face does not accept this token")
        raise RemoteError("Hugging Face is unreachable")

    m = manager(tmp_path)
    with TestClient(create_app(m, settings.projects_dir, hosted=True, account_check=fake_check)) as client:
        ok = client.post("/api/account", json={"hf_token": TOKEN})
        assert ok.status_code == 200 and ok.json()["gpu_left_s"] == 29.0 and TOKEN not in ok.text
        assert client.post("/api/account", json={}).json()["code"] == "token_required"
        assert client.post("/api/account", json={"hf_token": "hf_" + "b" * 34}).status_code == 401
        assert client.post("/api/account", json={"hf_token": "hf_" + "c" * 34}).status_code == 502
    with TestClient(
        create_app(m, settings.projects_dir, host_token=lambda: TOKEN, account_check=fake_check)
    ) as local:
        assert local.post("/api/account", json={}).json()["name"] == "abdi"  # local uses the host token


def test_download_sets_attachment(api, settings):
    m = api.manager
    job = m.submit("A to B", "wan")
    m.update(job, slug="demo2")
    out = ProjectStore(settings.projects_dir, "demo2").dir / "out"
    out.mkdir(parents=True)
    (out / "demo2-wan.mp4").write_bytes(b"mp4")
    inline = api.get(f"/api/jobs/{job.id}/files/out/demo2-wan.mp4")
    assert "content-disposition" not in inline.headers
    attached = api.get(f"/api/jobs/{job.id}/files/out/demo2-wan.mp4?download=1")
    assert attached.headers["content-disposition"].startswith("attachment")


def test_jobs_survive_a_restart_without_their_token(tmp_path):
    m = manager(tmp_path)
    done = m.submit("A to B", "wan", token=TOKEN)
    m.update(done, title="Walk", slug="walk")
    m.run_one(done)
    cut = m.submit("C to D", "stills")
    m.update(cut, status="running")
    (tmp_path / "_studio" / "zzzz.json").write_text("{}")  # ignored: not a job id
    (tmp_path / "_studio" / f"{'b' * 12}.json").write_text("not json")  # unreadable: skipped

    again = manager(tmp_path)
    restored = again.get(done.id)
    assert restored is not None
    assert (restored.status, restored.title, restored.slug, restored.output) == (
        "done",
        "Walk",
        "walk",
        "out/x.mp4",
    )
    assert restored.token == "" and restored.owner == ""
    assert [e["status"] for e in restored.events][-1] == "done"
    assert TOKEN not in (tmp_path / "_studio" / f"{done.id}.json").read_text()
    stopped = again.get(cut.id)
    assert stopped is not None and stopped.status == "failed" and "restarted" in stopped.error
    assert again.get("b" * 12) is None


def test_evicted_jobs_lose_their_files(tmp_path):
    m = manager(tmp_path, max_kept=0)
    job = m.submit("A to B", "wan")
    m.run_one(job)
    m.submit("C to D", "wan")
    assert not (tmp_path / "_studio" / f"{job.id}.json").exists()
    assert not (tmp_path / "_studio" / f"{job.id}.jsonl").exists()
