"""Publish the studio to a Hugging Face Space (Docker, free CPU hardware).

Usage:
    HF_WRITE_TOKEN=hf_... uv run python deploy/deploy_space.py <owner>/<space-name>

Uploads only what the Space needs: the package source, the lockfile and deploy/hf-space/*. The token needs
write access to the owner's account and is read from the environment, never from argv or a file in the repo.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parent.parent
SPACE_FILES = ROOT / "deploy" / "hf-space"


def stage(target: Path) -> None:
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(ROOT / name, target / name)
    shutil.copytree(
        ROOT / "src", target / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    )
    for item in SPACE_FILES.iterdir():
        shutil.copy2(item, target / item.name)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or "/" not in argv[1]:
        print(__doc__, file=sys.stderr)
        return 2
    token = os.environ.get("HF_WRITE_TOKEN", "").strip()
    if not token:
        print("set HF_WRITE_TOKEN to a token with write access", file=sys.stderr)
        return 2
    repo_id = argv[1]
    api = HfApi(token=token)
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage(Path(tmp))
        api.upload_folder(
            repo_id=repo_id,
            repo_type="space",
            folder_path=tmp,
            commit_message="Deploy Niyvaru Studio",
            delete_patterns=["src/**"],  # drop files removed from the package since the last deploy
        )
    print(f"https://huggingface.co/spaces/{repo_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
