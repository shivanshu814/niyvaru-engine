"""Open-source models on free Hugging Face ZeroGPU Spaces: Z-Image keyframes and image-to-video clips.

The GPU quota is charged to the account whose token is passed, so the studio can run on a CPU-only host and
let every person use their own free quota.

Spaces are community-run and can change their API; each model lives in one class so a change stays local.
"""

from __future__ import annotations

import logging
import re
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

    def _call(self, fn: Callable[[Any], Any]) -> Any:
        client = self._connect()
        try:
            return fn(client)
        except Exception as err:
            message = _short(err)
            if any(marker in message.lower() for marker in QUOTA_MARKERS):
                raise QuotaError(_quota_message(self.name, message)) from err
            raise RemoteError(f"{self.name} failed: {message}") from err

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None:
        if not image.is_file():
            raise FileNotFoundError(image)
        if not 1.0 <= seconds <= 8.0:
            raise ValueError("seconds must be within 1..8")
        result = self._call(lambda client: self._predict(client, image, prompt, seconds, seed))
        _copy_result(
            Path(result["video"] if isinstance(result, dict) else result), out, "video from " + self.name
        )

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


class HFSpaceZImage(_SpaceBackend):
    """Z-Image-Turbo keyframes (Apache 2.0) on the official ZeroGPU Space: no local GPU needed."""

    space = "Tongyi-MAI/Z-Image-Turbo"
    name = "z-image"
    SIZES: frozenset[tuple[int, int]] = frozenset({(1280, 720), (1536, 864), (2048, 1152)})

    def render(self, prompt: str, out: Path, width: int, height: int, seed: int) -> None:
        if (width, height) not in self.SIZES:
            raise ValueError(f"{width}x{height} is not a 16:9 size this Space offers")
        result = self._call(
            lambda client: client.predict(
                prompt,
                f"{width}x{height} ( 16:9 )",
                seed,
                9,
                3.0,
                False,
                [],
                api_name="/generate",
            )
        )
        gallery = result[0] if isinstance(result, list | tuple) and result else None
        if not gallery:
            raise RemoteError(f"{self.name} returned no image")
        item = gallery[0]
        image = item.get("image") if isinstance(item, dict) else item
        path = image.get("path") if isinstance(image, dict) else image
        if not isinstance(path, str):
            raise RemoteError(f"{self.name} returned no image file")
        _copy_result(Path(path), out, "image from " + self.name)


def _copy_result(path: Path, out: Path, what: str) -> None:
    """Move a downloaded result into place atomically."""
    if not path.is_file():
        raise RemoteError(f"{what}: no file came back")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
    shutil.copyfile(path, tmp)
    tmp.replace(out)


VIDEO_BACKENDS: dict[str, type[_SpaceBackend]] = {"wan": HFSpaceWan, "ltx": HFSpaceLTX}


def _quota_message(name: str, message: str) -> str:
    """A plain sentence a person can act on, keeping the wait time Hugging Face reports."""
    wait = re.search(r"try again in (\d+):(\d+):\d+", message, re.IGNORECASE)
    when = f" Try again in about {int(wait[1])} h {int(wait[2])} min" if wait else " Try again later"
    return (
        f"{name}: the free Hugging Face GPU time on this token is used up for today.{when}, "
        "or use a token from another account with GPU time left."
    )


def _short(err: BaseException, limit: int = 300) -> str:
    return f"{type(err).__name__}: {err}"[:limit]
