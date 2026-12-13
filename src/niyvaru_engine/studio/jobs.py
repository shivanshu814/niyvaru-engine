"""Job queue for the studio: one job renders at a time, because the Mac GPU is a single resource.

Every job keeps an ordered event list. The web page replays it from any point and then waits for more, so a
reload or a second tab sees the same history. Events are also appended to `_studio/<job>.jsonl` for later
inspection.
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from niyvaru_engine.errors import QuotaError
from niyvaru_engine.progress import ProgressEvent

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "running", "done", "failed"]
JOB_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_WAITING = 10
MAX_KEPT = 100  # finished jobs kept in memory; older ones are evicted (and their files, via on_evict)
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
    # The person's Hugging Face token: used for their GPU quota, kept in memory only while the job runs,
    # never logged, never returned by the API.
    token: str = field(default="", repr=False)
    owner: str = field(default="", repr=False)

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


class Busy(Exception):
    """The same person already has a video waiting or in progress."""


def owner_of(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16] if token else ""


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
        max_kept: int = MAX_KEPT,
        on_evict: Callable[[Job], None] | None = None,
    ) -> None:
        self._runner = runner
        self._log_dir = log_dir
        self._clock = clock
        self._max_waiting = max_waiting
        self._max_kept = max_kept
        self._on_evict = on_evict
        self._jobs: dict[str, Job] = {}
        self._changed = threading.Condition()
        self._queue: queue.Queue[Job | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._restore()

    # persistence: <id>.json holds the summary (never the token), <id>.jsonl the events

    def _restore(self) -> None:
        """Bring back jobs from an earlier run, so finished videos survive a restart."""
        if not self._log_dir.is_dir():
            return
        for meta in self._log_dir.glob("*.json"):
            if not JOB_ID.match(meta.stem):
                continue
            try:
                data = json.loads(meta.read_text("utf-8"))
                log_file = meta.with_suffix(".jsonl")
                lines = log_file.read_text("utf-8").splitlines() if log_file.is_file() else []
                events = [json.loads(line) for line in lines if line.strip()]
                job = Job(
                    id=meta.stem,
                    prompt=str(data["prompt"]),
                    video_model=str(data["video_model"]),
                    created_at=float(data["created_at"]),
                    status=data["status"] if data["status"] in {"done", "failed"} else "failed",
                    title=str(data.get("title") or ""),
                    slug=data.get("slug"),
                    output=data.get("output"),
                    error=str(data.get("error") or ""),
                    events=events,
                )
            except (OSError, ValueError, KeyError, TypeError) as err:
                log.warning("skipping unreadable job %s: %s", meta.stem, err)
                continue
            self._jobs[job.id] = job
            if data["status"] not in {"done", "failed"}:  # it was cut off by the restart
                job.error = "stopped because the studio restarted; make the video again"
                self.record(job, ProgressEvent("job", "failed", message=job.error).to_json())
                self._save_meta(job)

    def _save_meta(self, job: Job) -> None:
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            data = {k: v for k, v in job.summary().items() if k not in {"id", "events"}}
            tmp = self._log_dir / f".{job.id}.json.partial"
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._log_dir / f"{job.id}.json")
        except OSError as err:
            log.warning("could not save job %s: %s", job.id, err)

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

    def submit(self, prompt: str, video_model: str, token: str = "") -> Job:
        owner = owner_of(token)
        with self._changed:
            active = [j for j in self._jobs.values() if j.status in {"queued", "running"}]
            if owner and any(j.owner == owner for j in active):
                raise Busy("you already have a video in progress; wait for it to finish")
            waiting = sum(1 for j in active if j.status == "queued")
            if waiting >= self._max_waiting:
                raise QueueFull(f"{waiting} jobs are already waiting")
            job = Job(
                uuid.uuid4().hex[:12], prompt, video_model, created_at=self._clock(), token=token, owner=owner
            )
            self._jobs[job.id] = job
        self._save_meta(job)
        self._evict_old()
        self.record(job, ProgressEvent("job", "queued").to_json())
        self._queue.put(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id) if JOB_ID.match(job_id) else None

    def list(self, ids: Collection[str] | None = None) -> list[Job]:
        """All jobs, newest first; or only the given ids (a hosted page lists just its own)."""
        with self._changed:
            jobs = self._jobs.values() if ids is None else [self._jobs[i] for i in ids if i in self._jobs]
            return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def _evict_old(self) -> None:
        with self._changed:
            finished = sorted(
                (j for j in self._jobs.values() if j.status in {"done", "failed"}), key=lambda j: j.created_at
            )
            evicted = finished[: max(0, len(finished) - self._max_kept)]
            for job in evicted:
                del self._jobs[job.id]
        for job in evicted:
            for suffix in (".json", ".jsonl"):
                (self._log_dir / f"{job.id}{suffix}").unlink(missing_ok=True)
            if self._on_evict is not None:
                try:
                    self._on_evict(job)
                except OSError as err:
                    log.warning("could not clean up job %s: %s", job.id, err)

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
        self._save_meta(job)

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
            message = str(err)
            if job.token:
                message = message.replace(job.token, "[token]")
            message = message[:500] or kind
            log.warning("job %s failed (%s): %s", job.id, kind, message)
            self.record(
                job,
                ProgressEvent(
                    "job", "failed", elapsed_s=time.monotonic() - started, message=message
                ).to_json(),
            )
            self.update(job, status="failed", error=message)
            return
        finally:
            job.token = ""  # the token is needed only while the job runs
        self.record(
            job, ProgressEvent("job", "done", elapsed_s=time.monotonic() - started, artifact=output).to_json()
        )
        self.update(job, status="done", output=output)
