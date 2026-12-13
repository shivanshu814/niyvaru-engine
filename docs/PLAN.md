# Niyvaru Engine: plan

Turn two real places (a hotel and a destination) into a short cinematic walking video, built only from open data
and open-source models. Labels, distances and the route map come from data and are drawn by code, so they are
always correct. Only the scenery is generated.

## Goals

- One command: `niyvaru run --from "Address Jabal Omar Makkah" --to "King Fahd Gate Masjid al-Haram"`.
- Open source end to end: OpenStreetMap data, Z-Image-Turbo (Apache 2.0) for keyframes, Wan 2.2 (Apache 2.0) or
  LTX-Video for motion, ffmpeg and Pillow for the edit.
- Near zero cost: keyframes run on the Mac, clips on free Hugging Face ZeroGPU quota (or a rented GPU later).
- Resumable: every stage writes its result to disk and skips work that is already done.
- Swappable backends: a new image or video model is one class, not a rewrite.

## Non-goals (for now)

- Pixel-exact reproduction of real buildings. Scenery is generated; the overlay says what is real.
- A web UI. The engine is a library plus CLI; the existing Next.js player can read its output later.
- Paid APIs.

## Pipeline

```mermaid
flowchart TD
    A[1. Geo<br/>Nominatim geocode, OSRM foot route, Overpass landmarks] --> B[2. Plan<br/>shot list from route facts, editable JSON]
    B --> C[3. Keyframes<br/>Z-Image-Turbo via mflux on Apple Silicon]
    C --> D[4. Clips<br/>Wan 2.2 or LTX image-to-video on HF ZeroGPU]
    D --> E[5. Overlays<br/>Pillow: title, shot label, distance, mini route map]
    E --> F[6. Compose<br/>ffmpeg: normalize, overlay, crossfade, export MP4]
```

| Stage | Input | Output (in `projects/<slug>/`) | Backend |
| --- | --- | --- | --- |
| geo | place names | `project.json` (route, landmarks) | Nominatim, OSRM, Overpass |
| plan | route, landmarks | `project.json` (shots) | deterministic templates |
| keyframes | shot prompts | `keyframes/<id>.png` | `MfluxZImage` |
| clips | keyframes, motion prompts | `clips/<model>/<id>.mp4` | `HFSpaceWan`, `HFSpaceLTX` |
| overlays | route, shots | `overlays/<id>.png` | Pillow |
| compose | clips, overlays | `out/<slug>-<model>.mp4` | ffmpeg |

## Package layout

```
niyvaru-engine/
  pyproject.toml
  README.md
  docs/PLAN.md
  src/niyvaru_engine/
    config.py        settings from env, paths, token loading
    errors.py        typed errors
    models.py        dataclasses: Place, Route, Landmark, Shot, Project (+ JSON round trip)
    store.py         project folder, atomic JSON writes
    geo/http.py      shared HTTP client: timeouts, retry with backoff and jitter, rate limit, User-Agent
    geo/geocode.py   Nominatim
    geo/routing.py   OSRM foot route
    geo/landmarks.py Overpass landmarks near the route
    geo/geometry.py  haversine, polyline length, point at fraction, nearest landmark
    plan/shots.py    shot planner
    render/base.py   ImageBackend and VideoBackend protocols
    render/mflux.py  Z-Image-Turbo keyframes
    render/hf_space.py  Wan 2.2 and LTX clips on ZeroGPU
    compose/overlay.py  Pillow overlay cards and mini map
    compose/ffmpeg.py   build and run the ffmpeg graph
    pipeline.py      stage orchestration, skip-if-done
    cli.py           `niyvaru` command
  tests/             unit tests with fakes, no network; one ffmpeg integration test
```

## Design decisions

- **Data first, pixels second.** Every number and name on screen comes from OSM. The image model never draws
  text (prompts say so), because generated text comes out misspelled.
- **Editable plan.** `niyvaru plan` writes the shot list into `project.json`. A person can rewrite prompts and rerun
  later stages; nothing is regenerated unless its output file is missing or `--force` is given.
- **Polite to free services.** Nominatim at most 1 request per second with a real User-Agent, Overpass and OSRM
  with timeouts, retry on 429 and 5xx with exponential backoff and jitter, responses stored in the project.
- **Secrets.** The HF token is read from `HF_TOKEN` or a token file, never logged, never written to the project.
- **Injected clock and sleep** for the rate limiter and retries, so tests are deterministic.

## Risks

| Risk | Mitigation |
| --- | --- |
| Free ZeroGPU quota runs out mid-run | Stage stops cleanly, finished clips are kept, rerun resumes |
| A Space changes its API | Backend isolated in one class; second model available |
| Generated scenery differs from reality | Overlay labels what is real; future: reference-image conditioning |
| Sensitive places (Haram) rendered wrongly | Human review of keyframes before clips; prompts kept respectful |

## Done when

- `niyvaru run` produces an MP4 for the Makkah route with title, labels, distance and a mini map.
- Tests pass, ruff and mypy are clean.
- README explains setup, run and cost.
