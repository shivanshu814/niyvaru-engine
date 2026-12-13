# Niyvaru Engine

Real route in, cinematic walking video out.

Give the engine a hotel and a destination. It finds the real walking route on OpenStreetMap, plans a short film
(aerial, leaving the hotel, the walk, arrival), renders a keyframe for every shot with an open-source image
model, animates each keyframe with an open-source video model, and edits it all into one MP4. Names, distances
and the route map in the video are drawn from real data by code, so they are always correct. Only the scenery is
AI-generated, and every frame says so.

Everything is open: OpenStreetMap data, Z-Image-Turbo and Wan 2.2 (both Apache 2.0), LTX-Video, ffmpeg and
Pillow. It runs on a Mac plus free GPU quota. Design decisions: [docs/PLAN.md](docs/PLAN.md).

## How the engine flows

### The big picture

```mermaid
flowchart TD
    IN[/"--from 'Address Jabal Omar Makkah'<br/>--to 'King Fahd Gate @ 21.4212,39.8240'"/] --> GEO

    subgraph S1[1. Geo: real facts]
        GEO[Geocode both places<br/>Nominatim] --> ROUTE[Walking route<br/>OSRM foot profile]
        ROUTE --> LM[Landmarks near the route<br/>Overpass, optional]
    end

    subgraph S2[2. Plan: the film]
        SHOTS[Shot list<br/>aerial, origin, walk x3, arrival]
    end

    subgraph S3[3. Keyframes: on this Mac]
        KF[One image per shot<br/>Z-Image-Turbo via mflux]
    end

    subgraph S4[4. Clips: motion]
        CL[5 s clip per keyframe<br/>Wan 2.2 / LTX on free GPU<br/>or stills, no GPU]
    end

    subgraph S5[5. Overlays: data drawn by code]
        OV[Title, shot label, distance,<br/>mini route map, credit line<br/>Pillow]
    end

    subgraph S6[6. Compose: the final edit]
        CO[Normalize to 1280x720 24 fps,<br/>overlay, crossfade, fade in and out<br/>ffmpeg]
    end

    LM --> SHOTS
    SHOTS --> PJ[(project.json<br/>editable)]
    PJ --> KF --> CL --> CO
    PJ --> OV --> CO
    CO --> OUT[/"out/&lt;slug&gt;-wan.mp4"/]
```

### One run, step by step

```mermaid
sequenceDiagram
    actor You
    participant CLI as niyvaru CLI
    participant OSM as OpenStreetMap services
    participant Disk as projects/&lt;slug&gt;/
    participant Mac as Z-Image-Turbo (Mac)
    participant GPU as Wan 2.2 (HF ZeroGPU)
    participant FF as Pillow + ffmpeg

    You->>CLI: niyvaru run --from ... --to ...
    CLI->>OSM: geocode origin and destination (max 1 request/s)
    CLI->>OSM: walking route (foot profile)
    CLI->>OSM: landmarks along the route (skipped if servers are down)
    CLI->>Disk: write project.json (route, landmarks, shots)
    loop every shot without a keyframe
        CLI->>Mac: image prompt + style
        Mac-->>Disk: keyframes/03.png
    end
    loop every shot without a clip
        CLI->>GPU: keyframe + motion prompt, fixed seed
        GPU-->>Disk: clips/wan/03.mp4
    end
    CLI->>FF: draw overlays from project.json
    CLI->>FF: overlay + crossfade every clip
    FF-->>Disk: out/<slug>-wan.mp4
    CLI-->>You: path to the video
```

### What each stage takes and gives

| # | Stage | Command | Input | Output | Tool | Cost | If it fails |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Geo | `plan` | two place names or pinned points | route (metres, minutes, line), landmarks | Nominatim, OSRM, Overpass | free | Retries with backoff. No landmarks is fine. Unknown place: pin it as `Name @ lat,lon` |
| 2 | Plan | `plan` | route facts, `--context` hint | shots in `project.json` | deterministic templates | free | Bad input exits 2 |
| 3 | Keyframes | `keyframes` | each shot's image prompt + style | `keyframes/<id>.png` (1280x720) | Z-Image-Turbo via mflux | free, local | Exits 2 with the mflux error; finished frames stay |
| 4 | Clips | `clips -m wan` | keyframe + motion prompt | `clips/<model>/<id>.mp4` (5 s) | Wan 2.2, LTX, or ffmpeg stills | free quota | Quota used up: exits 3, finished clips stay, rerun later |
| 5 | Overlays | `compose` | `project.json` | `overlays/<id>.png` | Pillow | free | Redrawn every time, so edits always show |
| 6 | Compose | `compose -m wan` | clips + overlays | `out/<slug>-<model>.mp4` | ffmpeg | free | Lists missing clips; never leaves a half-written file |

### The film the planner writes

```mermaid
flowchart LR
    A["01 Aerial<br/>the city from above<br/>progress 0%"] --> B["02 Origin<br/>leaving the hotel<br/>0%"]
    B --> C["03 Walk<br/>landmark or street<br/>25%"]
    C --> D["04 Walk<br/>50%"]
    D --> E["05 Walk<br/>75%"]
    E --> F["06 Arrival<br/>the destination<br/>100%"]
```

- `--walk-shots` sets how many walk shots there are (1 to 6).
- A walk shot is anchored on a real landmark that lies close to that point of the route. Without one, the scene
  follows the stage of the walk: leaving the district, the middle stretch, the destination coming into view.
- `--context` adds who is there to every image, for example `"pilgrims in white ihram clothes"`.
- Image prompts never ask for text, because image models misspell it. Text is the overlay's job.

### Every shot moves through these states

```mermaid
stateDiagram-v2
    [*] --> Planned: niyvaru plan
    Planned --> Planned: edit prompt or label in project.json
    Planned --> Keyframe: niyvaru keyframes
    Keyframe --> Keyframe: --shot id --force (redo a bad frame)
    Keyframe --> Clip: niyvaru clips -m model
    Clip --> InVideo: niyvaru compose -m model
    InVideo --> [*]
```

Each stage skips a shot whose file already exists, so any command can be run again safely: after a crash, a
quota stop or an edit. `--force` redoes the shots you name. Files are written to a temp name and renamed, so a
half-written file never counts as done.

### What the overlay draws (from data, not AI)

| Where | What | Example |
| --- | --- | --- |
| Top left | Route title | Address Jabal Omar Makkah  to  King Fahd Gate |
| Top right | Mini route map: whole route dim, walked part gold, a marker where this shot is | |
| Bottom left | Shot label and progress | Jabal Omar walkway / 214 m of 857 m, about 9 min to go |
| Bottom right | Credit line | Route and names: OpenStreetMap, Scenery: AI-generated |

The centre of the frame stays clear for the scene.

## Setup (about 10 minutes, plus a one-time model download)

Needs macOS on Apple Silicon (for keyframes), Python 3.12, [uv](https://docs.astral.sh/uv/) and ffmpeg.

```bash
brew install ffmpeg
uv tool install mflux            # Z-Image-Turbo runner for Apple Silicon
uv sync                          # engine + dev tools
cp .env.example .env             # then fill in the values
```

- A free Hugging Face read token (huggingface.co, Settings, Access Tokens) is needed for the video models and
  makes the model download faster. Put it in `HF_TOKEN`, or in a file named by `NIYVARU_HF_TOKEN_FILE`
  (this repo uses `.hf_token`, mode 600). Never commit it.
- The first keyframe downloads Z-Image-Turbo once (about 33 GB) into `~/.cache/huggingface`. Later runs start
  straight away.

## Run

```bash
set -a; source .env; set +a

# Everything in one go (resumes where it stopped):
uv run niyvaru run --from "Address Jabal Omar Makkah" --to "King Fahd Gate @ 21.421232,39.8240461" \
  --slug makkah-jabal-omar --context "pilgrims in white ihram clothes" -m wan

# Or stage by stage, reviewing in between:
uv run niyvaru plan --from "..." --to "..." --slug makkah-jabal-omar
uv run niyvaru show makkah-jabal-omar
#   edit projects/makkah-jabal-omar/project.json to sharpen prompts or labels, then:
uv run niyvaru keyframes makkah-jabal-omar             # --shot 03 --force to redo one frame
uv run niyvaru clips makkah-jabal-omar -m wan          # or ltx, or stills
uv run niyvaru compose makkah-jabal-omar -m wan
```

Output: `projects/<slug>/out/<slug>-<model>.mp4`, 1280x720, 24 fps, H.264.

| Model (`-m`) | What | Cost |
| --- | --- | --- |
| `wan` | Wan 2.2 image-to-video on a free ZeroGPU Space, 480p upscaled. Best realism | Free, daily quota |
| `ltx` | LTX-Video distilled on a free ZeroGPU Space. Faster, lower fidelity | Free, daily quota |
| `stills` | Slow push-in on each keyframe with ffmpeg. No AI motion | Free, local, no quota |

Exit codes: `0` done, `2` bad input or a failed step (the message says which), `3` free GPU quota used up
(finished work is saved; run the same command later).

## Studio: type a prompt, watch it being made

```bash
uv tool install mlx-lm                                               # once
mlx_lm.server --model mlx-community/Qwen2.5-7B-Instruct-4bit --port 8080 &   # the director (about 4 GB)
set -a; source .env; set +a
uv run niyvaru studio                                                # open http://127.0.0.1:8000
```

Type something like "Eiffel Tower to the Louvre on a misty morning" and press **Make video**. The page shows,
live: each stage with its own timer, every keyframe the moment it renders, every clip as it finishes (playing
in place), which shots fell back to stills, the full event log, and the final video with a download link.

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as Studio server
    participant W as Worker (one job at a time)
    participant D as Director (local LLM)
    B->>S: POST /api/jobs {prompt, video_model}
    S-->>B: 201 job id
    B->>S: GET /api/jobs/{id}/events (Server-Sent Events)
    W->>D: prompt
    D-->>W: brief: from, to, scene, mood, shots
    W->>W: geocode (worldwide), route, landmarks, plan
    W->>D: route facts + draft shots
    D-->>W: shot prompts (validated)
    loop every shot
        W-->>S: keyframes started / done
        S-->>B: event, then the image appears
    end
    loop every shot
        W-->>S: clips started / done / fallback
        S-->>B: event, then the clip plays
    end
    W-->>S: compose done
    S-->>B: final video
```

- **Any place on earth**: pinned gazetteer, then Nominatim, then Photon, which forgives typos.
- **Director is optional**: without it (`NIYVARU_DIRECTOR_URL=off`, or the server is not running) write the
  prompt as "from A to B" and the template prompts are used. Any OpenAI-compatible endpoint works, for
  example Ollama at `http://127.0.0.1:11434/v1` with `NIYVARU_DIRECTOR_MODEL=qwen2.5:7b`.
- **Never stuck on quota**: in the studio, a shot whose clip hits the free GPU quota is made with stills and
  marked "stills fallback", so the video always finishes.
- **Local only**: the server binds to 127.0.0.1 and has no login. Media is served only from inside the job's
  project folder (png, mp4, json). Prompts are capped at 1,000 characters; at most 10 jobs wait in the queue.

### Public demo on a free Hugging Face Space

The same studio runs on a free CPU Space with no Mac involved (`deploy/hf-space/`). Set `NIYVARU_HOSTED=1`
and the studio changes three things: every job must carry the person's own Hugging Face token, keyframes
render on the Z-Image-Turbo ZeroGPU Space instead of this machine, and each browser lists only its own jobs.
GPU time is charged to that person's free quota (about one full video a day on a free account; extra shots
fall back to stills), so the demo costs nothing to run. The director is Qwen2.5-3B-Instruct on the Space CPU
via llama.cpp.

```bash
HF_WRITE_TOKEN=hf_... uv run python deploy/deploy_space.py <owner>/niyvaru-studio
```

Tokens are validated, used only while that job runs, never written to disk or logs, scrubbed from error
messages, and never returned by the API. One person can have one video in progress at a time; old finished
jobs and their files are evicted after 100.

| Endpoint | What |
| --- | --- |
| `POST /api/jobs` | `{"prompt": "...", "video_model": "wan" \| "ltx" \| "stills", "hf_token": "hf_..."}` (token required when hosted), returns 201 with the job; 409, 422 or 429 as `application/problem+json` |
| `GET /api/config` | `{"token_required": bool}` |
| `GET /api/jobs?ids=a,b` | those jobs (hosted needs `ids`; local without `ids` lists the 50 newest) |
| `GET /api/jobs/{id}` | one job with its full event log |
| `GET /api/jobs/{id}/events` | Server-Sent Events; resumes from `Last-Event-ID` or `?after=<seq>` |
| `GET /api/jobs/{id}/files/{path}` | a keyframe, clip, plan or the final video of that job |

## CI/CD

```mermaid
flowchart LR
    PR[Pull request] --> CI[ci: format, lint, types, tests with coverage]
    CI --> M[Squash merge to main]
    M --> CK[cd: same checks]
    CK --> IMG[Image: build, Trivy scan, push ghcr.io tagged with the SHA]
    IMG --> DEP[Render deploy of that commit]
    DEP --> SM[Smoke test of the live URL]
    M --> RP[release-please: release PR, CHANGELOG, tag, GitHub release]
```

- Render auto-deploy is off; only `cd.yml` deploys, and only after the checks and the image scan pass.
- Secrets in GitHub Actions: `RENDER_API_KEY`, `RENDER_SERVICE_ID`. The Groq key lives only in Render.
  Render has no OIDC, so its API key is a long-lived secret: rotate it on a schedule.
- Releases are automated by release-please from Conventional Commits; never tag or edit `CHANGELOG.md` by hand.
- Rollback: revert the commit on `main` (the pipeline redeploys), or redeploy a previous deploy in Render.

## Code layout

```
src/niyvaru_engine/
  cli.py              niyvaru command: plan, show, keyframes, clips, compose, run, studio
  pipeline.py         the stages above; skip-if-done; stable seed per shot; progress events
  progress.py         ProgressEvent (stage, status, shot, elapsed, artifact)
  director.py         prompt to brief, route facts to shot prompts; validated LLM output
  studio/             jobs (queue, events), run (the studio job), server (FastAPI, SSE), static UI
  config.py           settings from env; HF token loaded only when needed
  models.py           Place, Route, Landmark, Shot, Project (+ JSON)
  store.py            project folder paths, atomic writes
  errors.py           ConfigError, NotFoundError, RemoteError, QuotaError, RenderError
  geo/                http (timeouts, retry, rate limit), geocode (+ gazetteer, Photon), routing,
                      landmarks, geometry
  data/places.json    pinned places map search cannot find by name
  plan/shots.py       the shot planner
  render/             mflux (keyframes), hf_space (Wan, LTX); one class per model
  compose/            overlay (Pillow), ffmpeg (stills motion, final edit)
tests/                unit tests with fakes, plus one real ffmpeg test
.claude/skills/       route-video, engine-dev (Claude Code skills for this repo)
```

Adding a model is one class: implement `render(...)` for images or `animate(...)` for video, then register it in
`cli.py`. See `.claude/skills/engine-dev/SKILL.md`.

## Project folder

```
projects/<slug>/
  project.json            route, landmarks, shots (edit freely)
  keyframes/<id>.png
  clips/<model>/<id>.mp4
  overlays/<id>.png       redrawn on every compose
  out/<slug>-<model>.mp4
```

## Test

```bash
uv run pytest --cov=niyvaru_engine     # unit tests make no network calls
uv run ruff format --check . && uv run ruff check . && uv run mypy src
```

## Data and licenses

- Map data © OpenStreetMap contributors (ODbL). Nominatim is called at most once per second with a real
  User-Agent; Photon (komoot), Overpass and OSRM with timeouts and polite retries.
- Every frame says the scenery is AI-generated and the route and names come from OpenStreetMap.
- Wan 2.2, Z-Image-Turbo and Qwen2.5-7B-Instruct are Apache 2.0. LTX-Video uses the Lightricks license; check it before commercial use.

## Owner

Shivanshu Pathak.
