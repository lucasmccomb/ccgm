"""Tests for app_improve.recovery: crash recovery at each non-terminal state."""

import os
import subprocess
import time

import pytest

from conftest import git
from app_improve import checks, recovery
from app_improve.queue import JobStore

ORDER = ["setup", "running", "checking", "landing"]


@pytest.fixture
def store():
    s = JobStore()
    yield s
    s.close()


def advance(store, job_id, state):
    if state == "queued":
        return
    for s in ORDER[: ORDER.index(state) + 1]:
        store.transition(job_id, s)


def spawn_group():
    proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
    return proc


def gone(proc, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("state", ["queued", "setup", "running", "checking", "landing"])
def test_each_non_terminal_state_becomes_interrupted(store, make_repo, state):
    repo = make_repo()
    job = store.create("example-app", {"text": "x"})
    advance(store, job, state)
    proc = spawn_group()
    wt = checks.create_worktree(repo, job, f"app-improve/{job[:8]}", git(repo, "rev-parse", "HEAD")).path
    store.update(job, pgid=proc.pid, worktree=str(wt))

    ids = recovery.recover(store, lambda app_id: str(repo) if app_id == "example-app" else None)

    assert ids == [job]
    j = store.get(job)
    assert j["state"] == "interrupted"
    assert state in j["error"]
    assert gone(proc), "recorded process group survived recovery"
    assert not wt.exists()
    assert str(wt) not in git(repo, "worktree", "list")


def test_terminal_jobs_untouched(store):
    done = store.create("example-app", {})
    for s in ORDER + ["landed"]:
        store.transition(done, s)
    refused = store.create("example-app", {})
    store.transition(refused, "refused")
    assert recovery.recover(store, lambda a: None) == []
    assert store.get(done)["state"] == "landed"
    assert store.get(refused)["state"] == "refused"


def test_pgid_from_before_boot_is_not_killed(store):
    job = store.create("example-app", {})
    advance(store, job, "running")
    proc = spawn_group()
    store.update(job, pgid=proc.pid)
    try:
        recovery.recover(store, lambda a: None, boot_time=time.time() + 1000)
        assert proc.poll() is None, "a pgid recorded before boot may belong to another process"
        assert store.get(job)["state"] == "interrupted"
    finally:
        proc.kill()
        proc.wait()


def test_worktree_removed_without_registered_repo(store, make_repo):
    repo = make_repo()
    job = store.create("gone-app", {})
    advance(store, job, "setup")
    w = checks.create_worktree(repo, job, "b-gone", git(repo, "rev-parse", "HEAD"))
    store.update(job, worktree=str(w.path), git_dir=w.git_dir, git_file=w.git_file)
    recovery.recover(store, lambda a: None)
    assert not w.path.exists()
    # Pruned through the recorded gitdir, not by asking the worktree.
    assert str(w.path) not in git(repo, "worktree", "list")


def test_tampered_worktree_is_removed_without_running_its_git(store, make_repo, tmp_path):
    repo = make_repo()
    job = store.create("example-app", {})
    advance(store, job, "running")
    w = checks.create_worktree(repo, job, "b-evil", git(repo, "rev-parse", "HEAD"))
    store.update(job, worktree=str(w.path), git_dir=w.git_dir, git_file=w.git_file)
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil"
    git(tmp_path, "init", "-q", str(evil))
    with open(evil / ".git" / "config", "a") as fh:
        fh.write(f"[core]\n\tfsmonitor = touch {marker}\n\thooksPath = {tmp_path}\n")
    (w.path / ".git").unlink()
    os.symlink(evil / ".git", w.path / ".git")
    (w.path / "locked").mkdir()
    (w.path / "locked" / "f").write_text("x")
    (w.path / "locked").chmod(0o500)
    recovery.recover(store, lambda a: str(repo))
    assert not w.path.exists()
    assert not marker.exists()
    assert (evil / ".git" / "config").exists()  # the symlink target is untouched
    assert store.get(job)["state"] == "interrupted"


def test_worktree_path_outside_state_is_left_alone(store, tmp_path):
    outside = tmp_path / "not-a-worktree"
    outside.mkdir()
    job = store.create("example-app", {})
    advance(store, job, "setup")
    store.update(job, worktree=str(outside))
    recovery.recover(store, lambda a: None)
    assert outside.exists()
    assert store.get(job)["state"] == "interrupted"


def test_boot_time_is_plausible():
    bt = recovery.boot_time()
    assert bt is None or 0 < bt <= time.time()
