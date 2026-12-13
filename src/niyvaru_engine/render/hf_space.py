"""Image-to-video with open-source models on free Hugging Face ZeroGPU Spaces.

Spaces are community-run and can change their API; each model lives in one class so a change stays local.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from niyvaru_engine.errors import QuotaError, RemoteError

log = logging.getLogger(__name__)

NEGATIVE_PROMPT = (
    "morphing buildings, warping architecture, distorted faces, extra limbs, text, captions, watermark, "
    "flicker, jitter, blurry, low quality, static frame"
)
QUOTA_MARKERS = ("quota", "exceeded", "rate limit", "too many requests")

ClientFactory = Callable[[str, str], Any]


def _gradio_client(space: str, token: str) -> Any:
    from gradio_client import Client  # imported lazily: heavy, and not needed for planning

    return Client(space, token=token, verbose=False)


class _SpaceBackend:
    space: str
    name: str

    def __init__(self, token: str, client_factory: ClientFactory = _gradio_client) -> None:
        if not token:
            raise ValueError("a Hugging Face token is required")
        self._token = token
        self._factory = client_factory
        self._client: Any = None

    def _connect(self) -> Any:
        if self._client is None:
            try:
                self._client = self._factory(self.space, self._token)
            except Exception as err:
                raise RemoteError(f"cannot reach Space {self.space}: {_short(err)}") from err
        return self._client

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None:
        if not image.is_file():
            raise FileNotFoundError(image)
        if not 1.0 <= seconds <= 8.0:
            raise ValueError("seconds must be within 1..8")
        client = self._connect()
        try:
            result = self._predict(client, image, prompt, seconds, seed)
        except Exception as err:
            message = _short(err)
            if any(marker in message.lower() for marker in QUOTA_MARKERS):
                raise QuotaError(f"{self.name}: free GPU quota used up ({message})") from err
            raise RemoteError(f"{self.name} failed: {message}") from err
        path = Path(result["video"] if isinstance(result, dict) else result)
        if not path.is_file():
            raise RemoteError(f"{self.name} returned no video file")
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
        shutil.copyfile(path, tmp)
        tmp.replace(out)

    def _predict(self, client: Any, image: Path, prompt: str, seconds: float, seed: int) -> Any:
        raise NotImplementedError


class HFSpaceWan(_SpaceBackend):
    """Wan 2.2 image-to-video (Apache 2.0), fp8 + distilled for speed: 480p, 16 fps."""

    space = "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
    name = "wan"

    def _predict(self, client: Any, image: Path, prompt: str, seconds: float, seed: int) -> Any:
        from gradio_client import handle_file

        video, _ = client.predict(
            handle_file(str(image)),
            prompt,
            steps=6,
            negative_prompt=NEGATIVE_PROMPT,
            duration_seconds=seconds,
            seed=seed,
            randomize_seed=False,
            api_name="/generate_video",
        )
        return video


class HFSpaceLTX(_SpaceBackend):
    """LTX-Video distilled image-to-video (Lightricks open weights): fast, lower fidelity."""

    space = "Lightricks/ltx-video-distilled"
    name = "ltx"

    def _predict(self, client: Any, image: Path, prompt: str, seconds: float, seed: int) -> Any:
        from gradio_client import handle_file

        video, _ = client.predict(
            prompt,
            NEGATIVE_PROMPT,
            handle_file(str(image)),
            None,
            704,
            1216,
            "image-to-video",
            seconds,
            9,
            seed,
            False,
            1,
            True,
            api_name="/image_to_video",
        )
        return video


VIDEO_BACKENDS: dict[str, type[_SpaceBackend]] = {"wan": HFSpaceWan, "ltx": HFSpaceLTX}


def _short(err: BaseException, limit: int = 300) -> str:
    return f"{type(err).__name__}: {err}"[:limit]
