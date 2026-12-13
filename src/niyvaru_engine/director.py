"""Director: turns one free-text prompt into a brief, then writes shot prompts from the route facts.

It talks to any OpenAI-compatible chat endpoint (default: `mlx_lm.server` on localhost; Ollama and LM Studio
also work). The model only fills in words. Places, distances, labels and shot order come from map data, and
every answer is validated: a shot prompt that fails a check keeps its template text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import Any

import httpx

from niyvaru_engine.errors import RemoteError
from niyvaru_engine.models import Project, Shot
from niyvaru_engine.plan.shots import MAX_WALK_SHOTS, MIN_WALK_SHOTS

MAX_PROMPT_CHARS = 1000
MAX_FIELD_CHARS = 200
MAX_SHOT_PROMPT_CHARS = 600
# Diffusion models do not understand negation: "the Kaaba is not visible" draws the Kaaba.
NEGATION = re.compile(r"\b(not|no|without|never|avoid|isn't|aren't|don't)\b", re.IGNORECASE)

BRIEF_SYSTEM = """You plan short cinematic travel videos of a real walk between two real places.
Read the user's request and answer with one JSON object and nothing else:
{"from": "...", "to": "...", "scene": "...", "mood": "...", "walk_shots": 3, "title": "..."}
- from, to: the start and end places, as precise as a map search needs (name plus city or country).
  If the user gave only one place, use a well-known nearby landmark or the city center as the other.
- scene: who and what is in the streets, a short visual phrase (for example "families and tourists").
- mood: light, weather and time of day as a short visual phrase (for example "golden hour, warm light").
- walk_shots: 1 to 6 street-level shots between start and end; more for longer or richer walks.
- title: a short human title for the video.
Describe only what should be seen. Never use words like not, no or without."""

SHOTS_SYSTEM = """You write prompts for an image model and a video model, one pair per shot, for a real walk.
You get the route facts and a draft shot list. Improve every image_prompt so it looks like the real place:
architecture, materials, street furniture, vegetation, people and light that fit this city and culture.
Rules:
- Keep each shot's id. Keep the order. One sentence each, under 80 words.
- image_prompt: a photograph at eye level (the aerial shot from above), describing only visible things.
- Never ask for text, signs, letters or logos. Never use the words not, no, without, never or avoid.
- Only name landmarks that appear in the facts. Leave out any landmark the shot should not show.
- motion_prompt: the camera move, smooth and steady, with buildings staying rigid.
Answer with one JSON object and nothing else:
{"shots": [{"id": "01", "image_prompt": "...", "motion_prompt": "..."}]}"""


@dataclass(frozen=True)
class Brief:
    origin: str
    destination: str
    scene: str
    mood: str
    walk_shots: int
    title: str

    def to_json(self) -> dict[str, Any]:
        return {
            "from": self.origin,
            "to": self.destination,
            "scene": self.scene,
            "mood": self.mood,
            "walk_shots": self.walk_shots,
            "title": self.title,
        }


def _clean(value: Any, field: str, *, required: bool = True, limit: int = MAX_FIELD_CHARS) -> str:
    text = " ".join(str(value or "").split())[:limit].strip()
    if required and not text:
        raise RemoteError(f"director left {field!r} empty")
    return text


def _json_object(text: str) -> dict[str, Any]:
    """Parse the first JSON object in a model answer, tolerating code fences and chatter around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RemoteError("director answer has no JSON object")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as err:
        raise RemoteError(f"director answer is not valid JSON: {err.msg}") from err
    if not isinstance(data, dict):
        raise RemoteError("director answer is not a JSON object")
    return data


def parse_brief(text: str) -> Brief:
    data = _json_object(text)
    try:
        walk_shots = int(data.get("walk_shots", 3))
    except (TypeError, ValueError):
        walk_shots = 3
    scene = _clean(data.get("scene"), "scene", required=False)
    mood = _clean(data.get("mood"), "mood", required=False)
    return Brief(
        origin=_clean(data.get("from"), "from"),
        destination=_clean(data.get("to"), "to"),
        scene="" if NEGATION.search(scene) else scene,
        mood="" if NEGATION.search(mood) else mood,
        walk_shots=max(MIN_WALK_SHOTS, min(MAX_WALK_SHOTS, walk_shots)),
        title=_clean(data.get("title"), "title", required=False),
    )


FROM_TO = re.compile(r"^(?:.*?\bfrom\s+)?(?P<a>.+?)\s+(?:to|->|until|till)\s+(?P<b>.+?)[.!]?$", re.IGNORECASE)


def brief_from_text(prompt: str) -> Brief:
    """Fallback when no director model is reachable: understand "from A to B" and "A to B"."""
    match = FROM_TO.match(" ".join(prompt.split()))
    if not match:
        raise ValueError('the director model is offline; write the prompt as "from <place> to <place>"')
    origin, destination = match["a"].strip(" ,"), match["b"].strip(" ,")
    return Brief(origin, destination, scene="", mood="", walk_shots=3, title=f"{origin} to {destination}")


def apply_shot_prompts(shots: list[Shot], text: str) -> tuple[list[Shot], list[str]]:
    """Merge the director's prompts into the template shots. Returns the shots and the ids that were kept."""
    data = _json_object(text)
    answers = data.get("shots")
    if not isinstance(answers, list):
        raise RemoteError("director answer has no shots list")
    by_id = {str(a.get("id")): a for a in answers if isinstance(a, dict)}
    out: list[Shot] = []
    kept: list[str] = []
    for shot in shots:
        answer = by_id.get(shot.id) or {}
        image = _clean(
            answer.get("image_prompt"), "image_prompt", required=False, limit=MAX_SHOT_PROMPT_CHARS
        )
        motion = _clean(
            answer.get("motion_prompt"), "motion_prompt", required=False, limit=MAX_SHOT_PROMPT_CHARS
        )
        if not image or NEGATION.search(image):
            kept.append(shot.id)
            out.append(shot)
            continue
        if not motion or NEGATION.search(motion):
            motion = shot.motion_prompt
        out.append(replace(shot, image_prompt=image, motion_prompt=motion))
    return out, kept


def route_facts(project: Project) -> dict[str, Any]:
    return {
        "from": {"name": project.origin.name, "area": project.origin.area},
        "to": {"name": project.destination.name, "area": project.destination.area},
        "walk": {"meters": round(project.route.distance_m), "minutes": round(project.route.duration_s / 60)},
        "landmarks_on_route": [{"name": lm.name, "kind": lm.kind} for lm in project.landmarks],
        "scene": project.context,
        "shots": [
            {"id": s.id, "label": s.label, "progress": s.progress, "image_prompt": s.image_prompt}
            for s in project.shots
        ],
    }


class Director:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout_s: float = 300.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=timeout_s, transport=transport, headers=headers)
        # Reasoning models (gpt-oss) spend tokens thinking; keep it short so the JSON answer fits.
        self._extra: dict[str, Any] = {"reasoning_effort": "low"} if "gpt-oss" in model else {}

    def close(self) -> None:
        self._client.close()

    def _chat(self, system: str, user: str) -> str:
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions",
                json={
                    "model": self.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "temperature": 0.4,
                    "max_tokens": 3000,
                    **self._extra,
                },
            )
        except httpx.HTTPError as err:
            raise RemoteError(f"director model unreachable at {self.base_url}: {type(err).__name__}") from err
        if response.status_code != httpx.codes.OK:
            raise RemoteError(f"director model returned HTTP {response.status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as err:
            raise RemoteError("director model returned an unexpected shape") from err
        if not isinstance(content, str):
            raise RemoteError("director model returned no text")
        return content

    def brief(self, prompt: str) -> Brief:
        prompt = " ".join(prompt.split())
        if not prompt:
            raise ValueError("prompt is empty")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise ValueError(f"prompt is longer than {MAX_PROMPT_CHARS} characters")
        return parse_brief(self._chat(BRIEF_SYSTEM, prompt))

    def write_shots(self, project: Project) -> tuple[list[Shot], list[str]]:
        answer = self._chat(SHOTS_SYSTEM, json.dumps(route_facts(project), ensure_ascii=False))
        return apply_shot_prompts(project.shots, answer)
