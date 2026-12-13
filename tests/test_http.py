import random

import httpx
import pytest

from niyvaru_engine.errors import RemoteError
from niyvaru_engine.geo.http import GeoHttp, RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_http(handler, sleeps: list[float], attempts: int = 3) -> GeoHttp:
    return GeoHttp(
        "test-agent",
        max_attempts=attempts,
        limiter=RateLimiter({}),
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        rng=random.Random(1),
    )


def test_returns_json_and_sends_user_agent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, json={"ok": True})

    with make_http(handler, []) as http:
        assert http.get_json("https://example.org/x") == {"ok": True}
    assert seen["ua"] == "test-agent"


def test_retries_503_with_growing_backoff_then_succeeds():
    calls = iter([503, 429, 200])
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(calls)
        return httpx.Response(status, json={"n": 1} if status == 200 else None)

    with make_http(handler, sleeps) as http:
        assert http.get_json("https://example.org/x") == {"n": 1}
    assert len(sleeps) == 2
    assert 1.0 <= sleeps[0] <= 1.5
    assert 2.0 <= sleeps[1] <= 3.0


def test_does_not_retry_client_errors():
    sleeps: list[float] = []
    with make_http(lambda r: httpx.Response(404), sleeps) as http, pytest.raises(RemoteError, match="404"):
        http.get_json("https://example.org/x")
    assert sleeps == []


def test_gives_up_after_max_attempts_on_transport_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    sleeps: list[float] = []
    with make_http(handler, sleeps, attempts=3) as http, pytest.raises(RemoteError, match="after 3 attempts"):
        http.get_json("https://example.org/x")
    assert len(sleeps) == 2


def test_invalid_json_is_a_remote_error():
    with (
        make_http(lambda r: httpx.Response(200, text="<html>"), []) as http,
        pytest.raises(RemoteError, match="invalid JSON"),
    ):
        http.get_json("https://example.org/x")


def test_rejects_zero_attempts():
    with pytest.raises(ValueError):
        GeoHttp("ua", max_attempts=0)


def test_rate_limiter_waits_only_the_remaining_interval():
    clock = FakeClock()
    limiter = RateLimiter({"a.org": 1.0}, clock=clock, sleep=clock.sleep)
    limiter.wait("a.org")
    clock.now += 0.25
    limiter.wait("a.org")
    limiter.wait("other.org")
    assert clock.slept == [pytest.approx(0.75)]
