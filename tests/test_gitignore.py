"""Licensed and local data must never show up for git, even when data/ folders are symlinks (as in a second
worktree that links the main checkout's data). "data/processed/" with a trailing slash matched only real
directories, so a symlinked data/processed showed as untracked and could have been committed."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_symlinked_data_folders_are_ignored(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    shutil.copy(ROOT / ".gitignore", repo / ".gitignore")
    target = tmp_path / "real_data"
    target.mkdir()
    (repo / "data").mkdir()
    for name in ("processed", "raw"):
        (repo / "data" / name).symlink_to(target, target_is_directory=True)
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo,
                            capture_output=True, text=True, check=True).stdout
    assert "data/" not in status, status
