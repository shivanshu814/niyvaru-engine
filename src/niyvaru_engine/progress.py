"""Progress events emitted by the pipeline, so a CLI log or a live web page can follow a run."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

Status = Literal["queued", "started", "done", "skipped", "failed", "fallback"]
STATUSES: frozenset[str] = frozenset({"queued", "started", "done", "skipped", "failed", "fallback"})


@dataclass(frozen=True)
class ProgressEvent:
    stage: str  # director, route, plan, keyframes, clips, compose, job
    status: Status
    shot: str | None = None
    elapsed_s: float | None = None
    artifact: str | None = None  # path relative to the project folder
    message: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


class Progress(Protocol):
    def emit(self, event: ProgressEvent) -> None: ...


class NullProgress:
    def emit(self, event: ProgressEvent) -> None:
        del event
