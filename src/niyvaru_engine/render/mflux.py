"""Keyframes with Z-Image-Turbo (Apache 2.0) on Apple Silicon through the mflux CLI."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from niyvaru_engine.errors import ConfigError, RenderError

log = logging.getLogger(__name__)


class MfluxZImage:
    name = "z-image-turbo"

    def __init__(
        self,
        binary: str,
        steps: int = 9,
        quantize: int = 8,
        timeout_s: float = 3600.0,
        hf_token: str | None = None,
    ) -> None:
        if quantize not in {3, 4, 5, 6, 8}:
            raise ValueError("quantize must be one of 3, 4, 5, 6, 8")
        self._binary = binary
        self._steps = steps
        self._quantize = quantize
        # The first run downloads the model (~20 GB), so the timeout is generous.
        self._timeout_s = timeout_s
        # Optional: a token gives faster, less rate-limited model downloads. Passed via env, never argv.
        self._hf_token = hf_token

    def render(self, prompt: str, out: Path, width: int, height: int, seed: int) -> None:
        if width % 16 or height % 16:
            raise ValueError("width and height must be multiples of 16")
        if not Path(self._binary).is_file():
            raise ConfigError(f"mflux not found at {self._binary}; install it with `uv tool install mflux`")
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
        cmd = [
            self._binary,
            "--quantize", str(self._quantize),
            "--steps", str(self._steps),
            "--width", str(width),
            "--height", str(height),
            "--seed", str(seed),
            "--prompt", prompt,
            "--output", str(tmp),
        ]  # fmt: skip
        try:
            env = {**os.environ, "HF_TOKEN": self._hf_token} if self._hf_token else None
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self._timeout_s, check=False, env=env
            )
        except subprocess.TimeoutExpired as err:
            tmp.unlink(missing_ok=True)
            raise RenderError(f"mflux timed out after {self._timeout_s:.0f}s") from err
        if result.returncode != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise RenderError(f"mflux failed (exit {result.returncode}): {result.stderr[-1500:]}")
        tmp.replace(out)
