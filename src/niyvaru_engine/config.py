"""Settings, read once from the environment. Secrets are loaded lazily and never logged."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from niyvaru_engine.errors import ConfigError

DEFAULT_USER_AGENT = "niyvaru-engine/0.1 (open-source route video research)"


@dataclass(frozen=True)
class Settings:
    projects_dir: Path
    user_agent: str = DEFAULT_USER_AGENT
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    photon_url: str = "https://photon.komoot.io/api/"
    osrm_foot_url: str = "https://routing.openstreetmap.de/routed-foot"
    overpass_urls: tuple[str, ...] = (
        "https://overpass-api.de/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    )
    mflux_bin: str = "mflux-generate-z-image-turbo"
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    hf_token_file: Path | None = None
    font_path: Path | None = None
    http_timeout_s: float = 30.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if env is None else env
        root = Path(env.get("NIYVARU_PROJECTS_DIR", "projects")).expanduser()
        token_file = env.get("NIYVARU_HF_TOKEN_FILE")
        font = env.get("NIYVARU_FONT")
        return cls(
            projects_dir=root,
            user_agent=env.get("NIYVARU_USER_AGENT", DEFAULT_USER_AGENT),
            mflux_bin=env.get("NIYVARU_MFLUX_BIN", _find_mflux()),
            ffmpeg_bin=env.get("NIYVARU_FFMPEG_BIN", "ffmpeg"),
            ffprobe_bin=env.get("NIYVARU_FFPROBE_BIN", "ffprobe"),
            hf_token_file=Path(token_file).expanduser() if token_file else None,
            font_path=Path(font).expanduser() if font else _default_font(),
        )

    def hf_token(self, env: dict[str, str] | None = None) -> str:
        """Return the Hugging Face token from HF_TOKEN or the token file. Raises if neither is set."""
        env = dict(os.environ) if env is None else env
        token = env.get("HF_TOKEN", "").strip()
        if not token and self.hf_token_file is not None:
            if not self.hf_token_file.is_file():
                raise ConfigError(f"HF token file not found: {self.hf_token_file}")
            token = self.hf_token_file.read_text(encoding="utf-8").strip()
        if not token:
            raise ConfigError("Set HF_TOKEN or NIYVARU_HF_TOKEN_FILE to use Hugging Face Spaces")
        return token


def _find_mflux() -> str:
    found = shutil.which("mflux-generate-z-image-turbo")
    if found:
        return found
    local = Path("~/.local/bin/mflux-generate-z-image-turbo").expanduser()
    return str(local)


def _default_font() -> Path | None:
    for candidate in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        path = Path(candidate)
        if path.is_file():
            return path
    return None
