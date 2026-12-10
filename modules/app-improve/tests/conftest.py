"""Shared fixtures for the app-improve core library tests.

Puts `lib/` on sys.path, isolates state and config dirs per test, and offers a
real-git temp repo builder (user.name/email set locally, never globally).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parent.parent / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))


def git(repo, *args, check=True):
    """Run git in `repo` and return stripped stdout."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr}")
    return proc.stdout.strip()


def commit_file(repo, rel, content, message=None):
    path = Path(repo) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", message or f"edit {rel}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    """Every test gets its own state and config dirs and a clean git env."""
    monkeypatch.setenv("APP_IMPROVE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("APP_IMPROVE_CONFIG_DIR", str(tmp_path / "config"))
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    yield


@pytest.fixture
def make_repo(tmp_path):
    """Build a git repo with one commit on `main`; returns its Path."""
    counter = {"n": 0}

    def _make(name=None, files=None):
        counter["n"] += 1
        repo = tmp_path / (name or f"repo{counter['n']}")
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "commit.gpgsign", "false")
        for rel, content in (files or {"README.md": "hello\n"}).items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")
        return repo

    return _make
