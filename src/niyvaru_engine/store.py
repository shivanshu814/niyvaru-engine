"""Project folder layout and atomic JSON persistence."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from niyvaru_engine.errors import NotFoundError
from niyvaru_engine.models import Project

PROJECT_FILE = "project.json"


def slugify(text: str, max_len: int = 60) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:max_len].rstrip("-") or "route"


class ProjectStore:
    """One folder per project: project.json plus keyframes/, clips/<model>/, overlays/, out/."""

    def __init__(self, root: Path, slug: str) -> None:
        if slug != slugify(slug):
            raise ValueError(f"invalid project slug: {slug!r}")
        self.dir = root / slug

    @property
    def project_file(self) -> Path:
        return self.dir / PROJECT_FILE

    def keyframe(self, shot_id: str) -> Path:
        return self.dir / "keyframes" / f"{shot_id}.png"

    def clip(self, model: str, shot_id: str) -> Path:
        return self.dir / "clips" / model / f"{shot_id}.mp4"

    def overlay(self, shot_id: str) -> Path:
        return self.dir / "overlays" / f"{shot_id}.png"

    def output(self, model: str) -> Path:
        return self.dir / "out" / f"{self.dir.name}-{model}.mp4"

    def exists(self) -> bool:
        return self.project_file.is_file()

    def load(self) -> Project:
        if not self.exists():
            raise NotFoundError(f"no project at {self.dir}; run `niyvaru plan` first")
        data = json.loads(self.project_file.read_text(encoding="utf-8"))
        return Project.from_json(data)

    def save(self, project: Project) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_atomic(self.project_file, json.dumps(project.to_json(), indent=2, ensure_ascii=False) + "\n")


def write_atomic(path: Path, text: str) -> None:
    """Write via a temp file and rename, so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
