"""HTTP access to free public services: timeouts, a per-host rate limit, and retry with backoff and jitter."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

from niyvaru_engine.errors import RemoteError

log = logging.getLogger(__name__)

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class RateLimiter:
    """Allow at most one call per `min_interval_s` per host. Clock and sleep are injectable for tests."""

    def __init__(
        self,
        min_interval_s: Mapping[str, float],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = dict(min_interval_s)
        self._last: dict[str, float] = {}
        self._clock = clock
        self._sleep = sleep

    def wait(self, host: str) -> None:
        interval = self._interval.get(host, 0.0)
        last = self._last.get(host)
        if last is not None and interval > 0:
            remaining = interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._clock()


class GeoHttp:
    """Small wrapper over one shared httpx.Client."""

    def __init__(
        self,
        user_agent: str,
        timeout_s: float = 30.0,
        max_attempts: int = 4,
        base_backoff_s: float = 1.0,
        limiter: RateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            timeout=timeout_s,
            transport=transport,
            follow_redirects=True,
        )
        self._max_attempts = max_attempts
        self._base_backoff_s = base_backoff_s
        # Nominatim's usage policy: at most one request per second.
        self._limiter = limiter or RateLimiter({"nominatim.openstreetmap.org": 1.0})
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GeoHttp:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        return self._request("GET", url, params=params)

    def post_form_json(self, url: str, data: Mapping[str, str]) -> Any:
        return self._request("POST", url, data=data)

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        host = urlsplit(url).hostname or ""
        last_error = ""
        for attempt in range(1, self._max_attempts + 1):
            self._limiter.wait(host)
            try:
                resp = self._client.request(method, url, **kwargs)
            except httpx.TransportError as err:
                last_error = f"{type(err).__name__}: {err}"
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError as err:
                        raise RemoteError(f"{host} returned invalid JSON") from err
                last_error = f"HTTP {resp.status_code}"
                if resp.status_code not in RETRY_STATUS:
                    raise RemoteError(f"{method} {host} failed: {last_error}")
            if attempt < self._max_attempts:
                delay = self._base_backoff_s * 2 ** (attempt - 1)
                delay += self._rng.uniform(0, delay / 2)
                log.warning("%s %s failed (%s), retry %d in %.1fs", method, host, last_error, attempt, delay)
                self._sleep(delay)
        raise RemoteError(f"{method} {host} failed after {self._max_attempts} attempts: {last_error}")
