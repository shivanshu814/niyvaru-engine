from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from factories import project

from niyvaru_engine.config import Settings
from niyvaru_engine.store import ProjectStore


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(projects_dir=tmp_path / "projects", font_path=None)


@pytest.fixture
def store(settings: Settings) -> ProjectStore:
    s = ProjectStore(settings.projects_dir, "test-route")
    s.save(project())
    return s
