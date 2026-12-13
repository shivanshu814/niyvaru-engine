"""Backend protocols. A backend writes exactly one file to `out` or raises."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class ImageBackend(Protocol):
    name: str

    def render(self, prompt: str, out: Path, width: int, height: int, seed: int) -> None: ...


class VideoBackend(Protocol):
    name: str

    def animate(self, image: Path, prompt: str, out: Path, seconds: float, seed: int) -> None: ...
