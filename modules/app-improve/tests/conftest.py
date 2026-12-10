"""Shared fixtures for the app-improve core library tests.

Puts `lib/` on sys.path, isolates state and config dirs per test, and offers a
real-git temp repo builder (user.name/email set locally, never globally).

Tests marked `real_sandbox` need sandbox-exec (macOS) or a working bwrap
(Linux). They skip without one, unless APP_IMPROVE_REQUIRE_BWRAP=1 (set on
Linux CI), which turns the skip into a failure so a broken bwrap cannot hide.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parent.parent / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

REQUIRE_BWRAP_ENV = "APP_IMPROVE_REQUIRE_BWRAP"
REAL_SANDBOX_REASON = "needs sandbox-exec (macOS) or a working bwrap (Linux)"


def bwrap_works():
    """True when bwrap is on PATH and can create the namespaces checks use."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    proc = subprocess.run([bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid",
                           "--unshare-ipc", "--new-session", "true"], capture_output=True)
    return proc.returncode == 0


def real_sandbox_available():
    return sys.platform == "darwin" or (sys.platform.startswith("linux") and bwrap_works())


REAL_SANDBOX = real_sandbox_available()


def require_real_sandbox(available=None):
    """Skip when no real sandbox is available; fail instead under REQUIRE_BWRAP_ENV=1."""
    if REAL_SANDBOX if available is None else available:
        return
    if os.environ.get(REQUIRE_BWRAP_ENV) == "1":
        pytest.fail(f"{REAL_SANDBOX_REASON}; {REQUIRE_BWRAP_ENV}=1 forbids skipping. "
                    "Install bubblewrap and allow unprivileged user namespaces.", pytrace=False)
    pytest.skip(REAL_SANDBOX_REASON)


def pytest_configure(config):
    config.addinivalue_line("markers", f"real_sandbox: {REAL_SANDBOX_REASON}; see require_real_sandbox")


def pytest_runtest_setup(item):
    if item.get_closest_marker("real_sandbox"):
        require_real_sandbox()


def pytest_terminal_summary(terminalreporter):
    """Name the real-sandbox tests that passed, so a CI log shows they ran."""
    ran = [r.nodeid for r in terminalreporter.stats.get("passed", [])
           if r.when == "call" and "real_sandbox" in r.keywords]
    if ran:
        terminalreporter.write_line(f"real_sandbox tests passed: {len(ran)}")
        for nodeid in ran:
            terminalreporter.write_line(f"  real_sandbox ran: {nodeid}")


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
