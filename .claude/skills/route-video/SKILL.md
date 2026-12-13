---
name: route-video
description: Make a cinematic walking video for a real route (hotel to destination) with the Niyvaru engine. Use when asked to generate, regenerate, preview or improve a route video, keyframes or clips for any city.
---

# Make a route video with the Niyvaru engine

Work in the project root (the folder with `pyproject.toml`). Load the env first: `set -a; source .env; set +a`.

## 1. Plan

```bash
uv run niyvaru plan --from "<hotel>" --to "<destination>" --slug <short-slug> --context "<who walks there>"
uv run niyvaru show <slug>
```

- If Nominatim cannot find a place, pin it: `"Name @ lat,lon"` (look up coordinates with an Overpass query).
- An existing plan is kept; `--replan` overwrites it.

## 2. Improve the prompts before rendering

Open `projects/<slug>/project.json` and rewrite each shot's `image_prompt` and `label` with real, specific
details of the place (landmarks, materials, skyline, who is there). Rules:

- Describe what a camera would see; never ask for text, signs with words, or logos.
- Keep it respectful for religious sites. No close-up faces of worshippers.
- Labels are short, true names from OSM or well-known facts.

## 3. Keyframes (Mac, free)

```bash
uv run niyvaru keyframes <slug>                 # first run downloads Z-Image-Turbo, about 20 GB
uv run niyvaru keyframes <slug> --shot 03 --force
```

Look at every keyframe (Read the PNG). Redo any with wrong geography, warped buildings, gibberish text or odd
people. Change the prompt or the seed shot by shot; do not move on with a bad frame.

## 4. Clips

```bash
uv run niyvaru clips <slug> -m wan      # best open model, free quota
uv run niyvaru clips <slug> -m ltx      # faster, lower fidelity, for comparison
uv run niyvaru clips <slug> -m stills   # free local fallback, slow push-in
```

Exit code 3 means the free GPU quota ran out: finished clips are saved, rerun later. Check a clip by extracting a
contact sheet: `ffmpeg -i clip.mp4 -vf "fps=1.2,scale=420:-1,tile=3x2" -frames:v 1 sheet.jpg`.

## 5. Compose and review

```bash
uv run niyvaru compose <slug> -m wan    # -> projects/<slug>/out/<slug>-wan.mp4
```

Review the output with a contact sheet before showing anyone. Report honestly what is generated, what is real
data, and what still looks off.
