"""Tests for app_improve.undo (D9) with real git repos."""

import types

import pytest

from conftest import commit_file, git
from app_improve import checks, land, undo


def landed_job(repo, job_id, rel, content):
    """Run one job through a worktree and dev-tree land; return its landed_range."""
    base, branch = land.record_start(repo)
    wt = checks.create_worktree(repo, job_id, f"app-improve/{job_id}", base).path
    sha = commit_file(wt, rel, content, f"{job_id} change")
    res = land.land_dev_tree(repo, base, branch, sha, f"app-improve/{job_id}")
    assert res.mode == "dev-tree", res.reason
    checks.remove_worktree(repo, wt)
    return res.landed_range


def test_undo_reverts_and_lands(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "new\n")
    res = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert res.ok, res.reason
    assert res.land.mode == "dev-tree"
    assert (repo / "src" / "app.ts").read_text() == "old\n"
    assert git(repo, "log", "-1", "--format=%s").startswith("Revert")
    assert "undo-job1" not in git(repo, "worktree", "list")


def test_undo_after_unrelated_later_job(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n", "src/other.ts": "o\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "new\n")
    landed_job(repo, "job2", "src/other.ts", "o2\n")
    res = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert res.ok, res.reason
    assert (repo / "src" / "app.ts").read_text() == "old\n"
    assert (repo / "src" / "other.ts").read_text() == "o2\n"


def test_undo_revert_has_daemon_identity_despite_env(make_repo, monkeypatch, tmp_path):
    repo = make_repo(files={"src/app.ts": "old\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "new\n")
    marker = tmp_path / "injected"
    for k in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{k}_NAME", "Someone Else")
        monkeypatch.setenv(f"{k}_EMAIL", "someone@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", f"touch {marker}")
    res = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert res.ok, res.reason
    for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"):
        monkeypatch.delenv(name)
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "app-improve <app-improve@localhost>|app-improve <app-improve@localhost>")
    assert not marker.exists()


def test_undo_conflict_changes_nothing_and_names_later_job(make_repo):
    repo = make_repo(files={"src/app.ts": "line\n"})
    rng1 = landed_job(repo, "job1", "src/app.ts", "job1\n")
    rng2 = landed_job(repo, "job2", "src/app.ts", "job2\n")
    head = git(repo, "rev-parse", "HEAD")
    later = [{"id": "job2", "landed_range": rng2}]
    res = undo.undo_dev_tree(repo, rng1, job_id="job1", later_jobs=later)
    assert not res.ok and res.conflict
    assert res.conflict_job == "job2"
    assert "src/app.ts" in res.conflict_paths
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / "src" / "app.ts").read_text() == "job2\n"
    assert git(repo, "status", "--porcelain") == ""
    assert "undo-job1" not in git(repo, "worktree", "list")
    assert git(repo, "branch", "--list", "app-improve/undo-job1") == ""


def test_undo_conflict_with_owner_commit_has_no_job(make_repo):
    repo = make_repo(files={"src/app.ts": "line\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "job1\n")
    commit_file(repo, "src/app.ts", "owner\n")
    res = undo.undo_dev_tree(repo, rng, job_id="job1", later_jobs=[])
    assert res.conflict and res.conflict_job is None


def test_undo_falls_back_to_pr_review_when_checkout_dirty_on_same_file(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "new\n")
    (repo / "src" / "app.ts").write_text("owner typing\n")
    res = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert res.ok and res.land.mode == "pr-review"
    assert res.land.branch == "app-improve/undo-job1"
    assert "src/app.ts" in res.land.reason
    assert (repo / "src" / "app.ts").read_text() == "owner typing\n"
    # The revert commit waits on its branch for the PR.
    assert git(repo, "log", "-1", "--format=%s", "app-improve/undo-job1").startswith("Revert")


def test_undo_refuses_range_not_in_history(make_repo):
    repo = make_repo()
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "side")
    side = commit_file(repo, "x.txt", "x\n")
    git(repo, "checkout", "-q", "main")
    res = undo.undo_dev_tree(repo, f"{base}..{side}", job_id="job9")
    assert not res.ok and not res.conflict
    assert "history" in res.reason


def test_undo_rejects_malformed_range(make_repo):
    repo = make_repo()
    with pytest.raises(ValueError):
        undo.undo_dev_tree(repo, "not-a-range", job_id="job1")


def test_undo_pr_review_closes_and_deletes():
    calls = []
    fake = types.SimpleNamespace(
        close_pr=lambda url: calls.append(("close", url)),
        delete_branch=lambda b: calls.append(("delete", b)),
    )
    undo.undo_pr_review(fake, "https://github.com/example-owner/example-app/pull/8", "app-improve/job1")
    assert calls == [("close", "https://github.com/example-owner/example-app/pull/8"),
                     ("delete", "app-improve/job1")]


def test_undo_retry_after_fallback_cleans_the_kept_branch(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n"})
    rng = landed_job(repo, "job1", "src/app.ts", "new\n")
    (repo / "src" / "app.ts").write_text("dirty\n")
    first = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert first.ok and first.land.mode == "pr-review"
    assert git(repo, "branch", "--list", "app-improve/undo-job1")
    git(repo, "checkout", "--", "src/app.ts")
    second = undo.undo_dev_tree(repo, rng, job_id="job1")
    assert second.ok and second.land.mode == "dev-tree", second.reason
    assert (repo / "src" / "app.ts").read_text() == "old\n"
    assert git(repo, "branch", "--list", "app-improve/undo-job1") == ""
    assert "undo-job1" not in git(repo, "worktree", "list")
