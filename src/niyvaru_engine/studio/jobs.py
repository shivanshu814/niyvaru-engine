"""Job queue for the studio: one job renders at a time, because the Mac GPU is a single resource.

Every job keeps an ordered event list. The web page replays it from any point and then waits for more, so a
reload or a second tab sees the same history. Events are also appended to `_studio/<job>.jsonl` for later
inspection.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from niyvaru_engine.errors import QuotaError
from niyvaru_engine.progress import ProgressEvent

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "running", "done", "failed"]
JOB_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_WAITING = 10
WAIT_TIMEOUT_S = 15.0


@dataclass
class Job:
    id: str
    prompt: str
    video_model: str
    created_at: float
    status: JobStatus = "queued"
    title: str = ""
    slug: str | None = None
    output: str | None = None  # path relative to the project folder
    error: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "video_model": self.video_model,
            "created_at": self.created_at,
            "status": self.status,
            "title": self.title,
            "slug": self.slug,
            "output": self.output,
            "error": self.error,
            "events": len(self.events),
        }


class QueueFull(Exception):
    pass


class JobContext:
    """What a running job may change: its progress, title, project and output."""

    def __init__(self, manager: JobManager, job: Job) -> None:
        self._manager = manager
        self.job = job

    def emit(self, event: ProgressEvent) -> None:
        self._manager.record(self.job, event.to_json())

    def update(self, **changes: Any) -> None:
        self._manager.update(self.job, **changes)


Runner = Callable[[JobContext], str]  # returns the output path relative to the project folder


class JobManager:
    def __init__(
        self,
        runner: Runner,
        log_dir: Path,
        *,
        clock: Callable[[], float] = time.time,
        max_waiting: int = MAX_WAITING,
    ) -> None:
        self._runner = runner
        self._log_dir = log_dir
        self._clock = clock
        self._max_waiting = max_waiting
        self._jobs: dict[str, Job] = {}
        self._changed = threading.Condition()
        self._queue: queue.Queue[Job | None] = queue.Queue()
        self._worker: threading.Thread | None = None

    # lifecycle

    def start(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, name="studio-worker", daemon=True)
            self._worker.start()

    def stop(self, timeout_s: float = 5.0) -> None:
        """Stop after the current job. A render in progress is not interrupted."""
        if self._worker is not None:
            self._queue.put(None)
            self._worker.join(timeout_s)
            self._worker = None

    # public API

    def submit(self, prompt: str, video_model: str) -> Job:
        with self._changed:
            waiting = sum(1 for j in self._jobs.values() if j.status == "queued")
            if waiting >= self._max_waiting:
                raise QueueFull(f"{waiting} jobs are already waiting")
            job = Job(uuid.uuid4().hex[:12], prompt, video_model, created_at=self._clock())
            self._jobs[job.id] = job
        self.record(job, ProgressEvent("job", "queued").to_json())
        self._queue.put(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id) if JOB_ID.match(job_id) else None

    def list(self) -> list[Job]:
        with self._changed:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def follow(
        self, job_id: str, after: int = 0, wait_s: float = WAIT_TIMEOUT_S
    ) -> Iterator[dict[str, Any] | None]:
        """Yield events from index `after`, None as a keep-alive while waiting; stop when finished."""
        job = self.get(job_id)
        if job is None:
            return
        index = max(0, after)
        while True:
            with self._changed:
                if index >= len(job.events) and job.status not in {"done", "failed"}:
                    self._changed.wait(wait_s)
                batch = job.events[index:]
                finished = job.status in {"done", "failed"}
            if batch:
                index += len(batch)
                yield from batch
            elif finished:
                return
            else:
                yield None

    # used by the runner and the worker

    def record(self, job: Job, event: dict[str, Any]) -> None:
        with self._changed:
            stamped = {**event, "seq": len(job.events), "ts": self._clock()}
            job.events.append(stamped)
            self._changed.notify_all()
        self._append_log(job.id, stamped)

    def update(self, job: Job, **changes: Any) -> None:
        allowed = {"status", "title", "slug", "output", "error"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
        with self._changed:
            for key, value in changes.items():
                setattr(job, key, value)
            self._changed.notify_all()

    def _append_log(self, job_id: str, event: dict[str, Any]) -> None:
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            with (self._log_dir / f"{job_id}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError as err:  # the in-memory events still drive the page
            log.warning("could not write job log: %s", err)

    def _work(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            self.run_one(job)

    def run_one(self, job: Job) -> None:
        started = time.monotonic()
        self.update(job, status="running")
        self.record(job, ProgressEvent("job", "started").to_json())
        try:
            output = self._runner(JobContext(self, job))
        except Exception as err:
            kind = "quota" if isinstance(err, QuotaError) else type(err).__name__
            log.warning("job %s failed (%s): %s", job.id, kind, err)
            message = str(err)[:500] or kind
            self.record(
                job,
                ProgressEvent(
                    "job", "failed", elapsed_s=time.monotonic() - started, message=message
                ).to_json(),
            )
            self.update(job, status="failed", error=message)
            return
        self.record(
            job, ProgressEvent("job", "done", elapsed_s=time.monotonic() - started, artifact=output).to_json()
        )
        self.update(job, status="done", output=output)
