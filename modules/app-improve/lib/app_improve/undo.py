"""Undo a landed job (D9).

dev-tree: in a scratch worktree off the checkout's current HEAD, run
`git revert --no-edit base..landed`. On conflict abort and change nothing,
naming the later job whose commits touch the conflicting files when known.
On success land the revert by the D8 rule (which may fall back to
pr-review, leaving the revert on its branch). pr-review: close the PR and
delete the branch.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import checks, gitutil, land

RANGE_RE = re.compile(r"^([0-9a-f]{7,64})\.\.([0-9a-f]{7,64})$")


@dataclass
class UndoResult:
    ok: bool
    reason: str | None = None
    conflict: bool = False
    conflict_paths: list = field(default_factory=list)
    conflict_job: str | None = None
    land: land.LandResult | None = None


def _parse_range(landed_range):
    m = RANGE_RE.match(landed_range or "")
    if not m:
        raise ValueError(f"landed_range must be '<base>..<landed>' shas, got {landed_range!r}")
    return m.group(1), m.group(2)


def _later_conflicting_job(repo, landed, paths, later_jobs):
    touching = gitutil.out(repo, "rev-list", f"{landed}..HEAD", "--", *paths).split()
    for sha in touching:  # newest first
        for job in later_jobs:
            try:
                base, top = _parse_range(job.get("landed_range"))
            except ValueError:
                continue
            if sha in gitutil.out(repo, "rev-list", f"{base}..{top}").split():
                return job["id"]
    return None


def undo_dev_tree(repo, landed_range, *, job_id, later_jobs=()):
    base, landed = _parse_range(landed_range)
    head, branch = land.record_start(repo)
    if not gitutil.is_ancestor(repo, landed, head):
        return UndoResult(ok=False, reason="the job's commits are not in the checkout's history; nothing to revert")

    undo_branch = f"app-improve/undo-{job_id}"
    # A retry starts clean: an earlier attempt that fell back to pr-review kept
    # its revert branch, and a crash may have left the scratch worktree.
    leftover = checks.worktrees_root() / f"undo-{job_id}"
    if os.path.lexists(leftover):
        checks.remove_worktree(repo, leftover)
    gitutil.run(repo, "branch", "-D", undo_branch, check=False)
    wt = checks.create_worktree(repo, f"undo-{job_id}", undo_branch, head)
    keep_branch = False
    try:
        # The revert is the daemon's commit: same fixed identity as commit_worktree.
        proc = checks.worktree_git(wt, *checks.COMMIT_IDENTITY, "revert", "--no-edit", f"{base}..{landed}",
                                   check=False)
        if proc.returncode != 0:
            diff = checks.worktree_git(wt, "diff", "--name-only", "--diff-filter=U").stdout
            paths = [p for p in diff.splitlines() if p]
            checks.worktree_git(wt, "revert", "--abort", check=False)
            job = _later_conflicting_job(repo, landed, paths, later_jobs) if paths else None
            who = f"later request {job}" if job else "later changes"
            return UndoResult(ok=False, conflict=True, conflict_paths=paths, conflict_job=job,
                              reason=f"undo conflicts with {who} in: {', '.join(paths) or 'unknown files'}")
        revert_sha = checks.worktree_git(wt, "rev-parse", "HEAD").stdout.strip()
        result = land.land_dev_tree(repo, head, branch, revert_sha, undo_branch)
        keep_branch = result.mode == "pr-review"
        return UndoResult(ok=True, land=result, reason=result.reason)
    finally:
        checks.remove_worktree(repo, wt)
        if not keep_branch:
            gitutil.run(repo, "branch", "-D", undo_branch, check=False)


def undo_pr_review(github, pr_url, branch):
    """Close the job's PR and delete its branch."""
    github.close_pr(pr_url)
    github.delete_branch(branch)
