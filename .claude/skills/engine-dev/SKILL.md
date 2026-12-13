---
name: engine-dev
description: Change or extend the Niyvaru engine Python code (new image or video backend, new pipeline stage, overlay or planner changes, bug fixes). Use for any code change inside src/ or tests/.
---

# Develop the Niyvaru engine

Read `docs/PLAN.md` before a structural change, and update it when a decision changes.

## Where things go

| Change | File |
| --- | --- |
| New video model (RunPod, fal, local) | new class in `render/`, implement `VideoBackend.animate`, register in `cli.MODELS` |
| New image model | new class in `render/`, implement `ImageBackend.render`, wire in `cli._image_backend` |
| New data source (Firecrawl, Mapillary) | new module in `geo/` using `GeoHttp` (timeouts, retry, rate limit) |
| Shot logic | `plan/shots.py` (deterministic, every name from data) |
| On-screen graphics | `compose/overlay.py` (Pillow; text never comes from the image model) |
| Edit, transitions, export | `compose/ffmpeg.py` (pure command builders + `_run`) |

## Rules

- Backends write one file atomically (temp file, then rename) or raise a typed error from `errors.py`.
  Map quota failures to `QuotaError` so the CLI exits 3 and the run can resume.
- External calls have timeouts; retries use backoff with jitter; free services are called politely.
- Clock, sleep, randomness and HTTP transport are injectable; unit tests never touch the network.
- Secrets come from `Settings.hf_token()` and go to subprocesses via env, never argv or logs.
- New dependencies need a reason in the change summary. Prefer the standard library.

## Done means

```bash
uv run ruff format . && uv run ruff check . && uv run mypy src && uv run pytest --cov=niyvaru_engine
```

All green, 0 warnings, coverage at least 80%, tests for the success and the failure path, README and
CLAUDE.md updated if behavior or commands changed.
