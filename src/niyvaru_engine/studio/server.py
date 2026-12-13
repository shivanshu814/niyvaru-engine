"""Studio web server: submit a prompt, follow the job live over Server-Sent Events, view every file it makes.

Local tool: binds to 127.0.0.1 by default and has no login. Do not expose it to a network as is.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from niyvaru_engine.director import MAX_PROMPT_CHARS
from niyvaru_engine.store import ProjectStore
from niyvaru_engine.studio.jobs import JobManager, QueueFull

MEDIA_TYPES = {".png": "image/png", ".mp4": "video/mp4", ".json": "application/json"}
STATIC_FILES = {"index.html": "text/html", "app.js": "text/javascript", "app.css": "text/css"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self'; media-src 'self'; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str = Field(min_length=3, max_length=MAX_PROMPT_CHARS)
    video_model: Literal["wan", "ltx", "stills"] = "wan"


def problem(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    body = {"type": "about:blank", "status": status, "code": code, "title": message, **extra}
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def _sse(event: dict[str, Any] | None) -> str:
    if event is None:
        return ": keep-alive\n\n"
    return f"id: {event['seq']}\nevent: progress\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


def create_app(manager: JobManager, projects_dir: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        manager.start()
        yield
        manager.stop()

    app = FastAPI(title="Niyvaru Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    static = resources.files("niyvaru_engine.studio").joinpath("static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return problem(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors()]
        return problem(422, "invalid_request", "check the request fields", fields=fields)

    @app.get("/", include_in_schema=False)
    @app.get("/static/{name}", include_in_schema=False)
    def page(name: str = "index.html") -> Response:
        if name not in STATIC_FILES:
            return problem(404, "not_found", "no such file")
        return Response(static.joinpath(name).read_bytes(), media_type=STATIC_FILES[name])

    @app.post("/api/jobs", status_code=201)
    def submit(body: JobRequest) -> Any:
        try:
            job = manager.submit(body.prompt, body.video_model)
        except QueueFull as err:
            return problem(429, "queue_full", str(err))
        return job.summary()

    @app.get("/api/jobs")
    def jobs() -> list[dict[str, Any]]:
        return [j.summary() for j in manager.list()[:50]]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> Any:
        found = manager.get(job_id)
        if found is None:
            return problem(404, "job_not_found", "no such job")
        return {**found.summary(), "event_log": list(found.events)}

    @app.get("/api/jobs/{job_id}/events")
    def events(job_id: str, after: int = -1, last_event_id: str | None = Header(default=None)) -> Any:
        if manager.get(job_id) is None:
            return problem(404, "job_not_found", "no such job")
        start = after + 1
        if last_event_id is not None and last_event_id.isdigit():
            start = int(last_event_id) + 1

        def stream() -> Iterator[str]:
            for event in manager.follow(job_id, after=start):
                yield _sse(event)
            yield "event: end\ndata: {}\n\n"

        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)

    @app.get("/api/jobs/{job_id}/files/{path:path}")
    def file(job_id: str, path: str) -> Any:
        found = manager.get(job_id)
        if found is None or found.slug is None:
            return problem(404, "job_not_found", "no such job")
        root = ProjectStore(projects_dir, found.slug).dir.resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root) or target.suffix not in MEDIA_TYPES or not target.is_file():
            return problem(404, "file_not_found", "no such file")
        return FileResponse(
            target, media_type=MEDIA_TYPES[target.suffix], headers={"Cache-Control": "no-cache"}
        )

    return app
