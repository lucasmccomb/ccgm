"""Tests for app_improve.land (D8) with real git repos."""

import fcntl
import os
import threading
import time

import pytest

from conftest import commit_file, git
from app_improve import checks, land
from app_improve.queue import JobStore


@pytest.fixture
def setup_job(make_repo):
    """A checkout on main plus a job worktree with one agent commit to src/app.ts."""
    repo = make_repo(files={"src/app.ts": "old\n", "src/other.ts": "o\n", "README.md": "r\n"})
    base_sha, base_branch = land.record_start(repo)
    wt = checks.create_worktree(repo, "job1", "app-improve/job1", base_sha).path
    job_sha = commit_file(wt, "src/app.ts", "new\n", "agent change")
    return repo, base_sha, base_branch, job_sha


def do_land(repo, base_sha, base_branch, job_sha, **kw):
    return land.land_dev_tree(repo, base_sha, base_branch, job_sha, "app-improve/job1", **kw)


def test_record_start(make_repo):
    repo = make_repo()
    sha, branch = land.record_start(repo)
    assert sha == git(repo, "rev-parse", "HEAD") and branch == "main"


def test_happy_path_fast_forwards_checkout(setup_job):
    repo, base, branch, job = setup_job
    res = do_land(repo, base, branch, job)
    assert res.mode == "dev-tree", res.reason
    assert git(repo, "rev-parse", "HEAD") == job
    assert (repo / "src" / "app.ts").read_text() == "new\n"
    assert res.landed_range == f"{base}..{job}"
    assert res.landed_sha == job


def test_dirty_overlap_falls_back(setup_job):
    repo, base, branch, job = setup_job
    (repo / "src" / "app.ts").write_text("owner edit\n")
    res = do_land(repo, base, branch, job)
    assert res.mode == "pr-review"
    assert "src/app.ts" in res.reason
    assert git(repo, "rev-parse", "HEAD") == base
    assert (repo / "src" / "app.ts").read_text() == "owner edit\n"
    assert res.branch == "app-improve/job1"


def test_untracked_overlap_falls_back(make_repo):
    repo = make_repo()
    base, branch = land.record_start(repo)
    wt = checks.create_worktree(repo, "job1", "app-improve/job1", base).path
    job = commit_file(wt, "src/new.ts", "agent\n")
    (repo / "src").mkdir()
    (repo / "src" / "new.ts").write_text("owner scratch\n")
    res = do_land(repo, base, branch, job)
    assert res.mode == "pr-review" and "src/new.ts" in res.reason


def test_dirty_without_overlap_lands_and_keeps_owner_edit(setup_job):
    repo, base, branch, job = setup_job
    (repo / "src" / "other.ts").write_text("owner edit\n")
    res = do_land(repo, base, branch, job)
    assert res.mode == "dev-tree", res.reason
    assert (repo / "src" / "other.ts").read_text() == "owner edit\n"
    assert (repo / "src" / "app.ts").read_text() == "new\n"


def test_branch_changed_falls_back(setup_job):
    repo, base, branch, job = setup_job
    git(repo, "checkout", "-q", "-b", "owner-feature")
    res = do_land(repo, base, branch, job)
    assert res.mode == "pr-review" and "branch" in res.reason
    assert git(repo, "rev-parse", "main") == base


def test_head_moved_falls_back(setup_job):
    repo, base, branch, job = setup_job
    moved = commit_file(repo, "README.md", "owner commit\n")
    res = do_land(repo, base, branch, job)
    assert res.mode == "pr-review" and "HEAD" in res.reason
    assert git(repo, "rev-parse", "HEAD") == moved


def test_detached_head_at_start_falls_back(setup_job):
    repo, base, _, job = setup_job
    res = do_land(repo, base, None, job)
    assert res.mode == "pr-review"


def test_job_not_descending_from_base_falls_back(make_repo):
    repo = make_repo()
    base, branch = land.record_start(repo)
    git(repo, "checkout", "-q", "--orphan", "stray")
    stray = commit_file(repo, "x.txt", "x\n")
    git(repo, "checkout", "-q", "main")
    res = land.land_dev_tree(repo, base, branch, stray, "stray")
    assert res.mode == "pr-review" and "descend" in res.reason


def test_persistent_index_lock_falls_back(setup_job):
    repo, base, branch, job = setup_job
    (repo / ".git" / "index.lock").write_text("")
    res = do_land(repo, base, branch, job, index_lock_retries=3, retry_delay=0.05)
    assert res.mode == "pr-review" and "index.lock" in res.reason
    assert git(repo, "rev-parse", "HEAD") == base


def test_transient_index_lock_is_retried(setup_job):
    repo, base, branch, job = setup_job
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    threading.Timer(0.3, lock.unlink).start()
    res = do_land(repo, base, branch, job, index_lock_retries=40, retry_delay=0.05)
    assert res.mode == "dev-tree", res.reason


def test_concurrent_land_lock_falls_back(setup_job):
    repo, base, branch, job = setup_job
    path = land.lock_path(repo)
    with open(path, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        res = do_land(repo, base, branch, job, lock_timeout=0.3)
    assert res.mode == "pr-review" and "lock" in res.reason


def test_hooks_do_not_run_on_land(setup_job):
    repo, base, branch, job = setup_job
    hook = repo / ".git" / "hooks" / "post-merge"
    marker = repo.parent / "hook-ran"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    res = do_land(repo, base, branch, job)
    assert res.mode == "dev-tree"
    assert not marker.exists()


def test_pr_review_land_returns_branch(setup_job):
    repo, base, branch, job = setup_job
    res = land.land_pr_review(base, job, "app-improve/job1")
    assert res.mode == "pr-review" and res.branch == "app-improve/job1"
    assert res.landed_range == f"{base}..{job}"
    assert res.reason is None


def test_record_writes_landed_range():
    store = JobStore()
    j = store.create("example-app", {})
    land.record(store, j, land.land_pr_review("a" * 40, "b" * 40, "br"))
    assert store.get(j)["landed_range"] == f"{'a' * 40}..{'b' * 40}"
    store.close()
