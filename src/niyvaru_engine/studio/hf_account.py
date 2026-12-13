"""What a Hugging Face token can do today: who it belongs to and how much free ZeroGPU time is left.

Uses /api/whoami-v2 and /api/spaces/zero-gpu/quota. The token is sent only to huggingface.co and is never
logged or returned.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import httpx

from niyvaru_engine.errors import RemoteError

HF_API = "https://huggingface.co/api"
QUOTA_FIELDS = ("gpu_total_s", "gpu_left_s", "gpu_resets_at", "runs_left", "runs_limit")


class InvalidToken(Exception):
    pass


@dataclass(frozen=True)
class Account:
    name: str
    is_pro: bool
    gpu_total_s: float | None
    gpu_left_s: float | None
    gpu_resets_at: str | None
    runs_left: int | None
    runs_limit: int | None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def parse_quota(data: Any) -> dict[str, Any]:
    """Map the quota answer to Account fields; unknown or missing values become None."""
    out: dict[str, Any] = dict.fromkeys(QUOTA_FIELDS)
    if not isinstance(data, dict):
        return out
    runs: dict[str, Any] = data["runs"] if isinstance(data.get("runs"), dict) else {}
    left = _number(data.get("current"))
    runs_left = _number(runs.get("remaining"))
    runs_limit = _number(runs.get("limit"))
    resets = data.get("resetsAt")
    out.update(
        gpu_total_s=_number(data.get("base")),
        gpu_left_s=max(0.0, left) if left is not None else None,
        gpu_resets_at=resets if isinstance(resets, str) else None,
        runs_left=int(runs_left) if runs_left is not None else None,
        runs_limit=int(runs_limit) if runs_limit is not None else None,
    )
    return out


def check(token: str, *, transport: httpx.BaseTransport | None = None, timeout_s: float = 10.0) -> Account:
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(timeout=timeout_s, transport=transport, headers=headers) as client:
        try:
            who = client.get(f"{HF_API}/whoami-v2")
        except httpx.HTTPError as err:
            raise RemoteError(f"Hugging Face is unreachable: {type(err).__name__}") from err
        if who.status_code in {401, 403}:
            raise InvalidToken("Hugging Face does not accept this token")
        if who.status_code != httpx.codes.OK:
            raise RemoteError(f"Hugging Face returned HTTP {who.status_code}")
        try:
            profile = who.json()
        except ValueError as err:
            raise RemoteError("Hugging Face returned an unexpected answer") from err
        quota = parse_quota(None)
        try:  # quota is extra information: a token without the needed scope still works for rendering
            response = client.get(f"{HF_API}/spaces/zero-gpu/quota")
            if response.status_code == httpx.codes.OK:
                quota = parse_quota(response.json())
        except (httpx.HTTPError, ValueError):
            pass
    return Account(
        name=str(profile.get("name") or ""),
        is_pro=bool(profile.get("isPro")),
        gpu_total_s=quota["gpu_total_s"],
        gpu_left_s=quota["gpu_left_s"],
        gpu_resets_at=quota["gpu_resets_at"],
        runs_left=quota["runs_left"],
        runs_limit=quota["runs_limit"],
    )
