"""Land a finished job (D8, D10).

dev-tree lands only when the checkout's HEAD sha and branch are unchanged
since job start and no dirty path overlaps a changed path; then it runs
`git merge --ff-only` under a per-checkout lock, with hooks off. Any failed
precondition returns a pr-review result with a human-readable reason.
pr-review returns the branch for the caller to push (see github.py).
"""

from __future__ import annotations

import fcntl
import os
import time
from dataclasses import dataclass

from . import gitutil

LOCK_NAME = "app-improve-land.lock"


@dataclass
class LandResult:
    mode: str  # "dev-tree" (landed in the checkout) or "pr-review"
    branch: str | None = None
    landed_range: str | None = None
    landed_sha: str | None = None
    reason: str | None = None  # why dev-tree fell back to pr-review


def record_start(repo):
    """Return (HEAD sha, branch or None) to store on the job at start."""
    return gitutil.head(repo), gitutil.current_branch(repo)


def lock_path(repo):
    return os.path.join(gitutil.out(repo, "rev-parse", "--absolute-git-dir"), LOCK_NAME)


def dirty_paths(repo):
    """Paths with staged, unstaged or untracked changes (both sides of renames)."""
    data = gitutil.run(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    entries = data.split("\0")
    out, i = [], 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        out.append(path)
        if "R" in xy or "C" in xy:
            if i < len(entries) and entries[i]:
                out.append(entries[i])
            i += 1
    return out


def land_pr_review(base_sha, job_sha, branch, reason=None):
    return LandResult(mode="pr-review", branch=branch, landed_range=f"{base_sha}..{job_sha}", reason=reason)


def _acquire(path, timeout):
    fh = open(path, "a")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(0.05)


def land_dev_tree(repo, base_sha, base_branch, job_sha, job_branch,
                  lock_timeout=10.0, index_lock_retries=20, retry_delay=0.25):
    """Fast-forward the owner's checkout to `job_sha`, or explain why not."""

    def fallback(reason):
        return land_pr_review(base_sha, job_sha, job_branch, reason=reason)

    fh = _acquire(lock_path(repo), lock_timeout)
    if fh is None:
        return fallback("another land into this checkout holds the lock")
    try:
        branch_now = gitutil.current_branch(repo)
        if base_branch is None or branch_now != base_branch:
            return fallback(f"checkout branch changed since the job started ({base_branch} -> {branch_now})")
        head_now = gitutil.head(repo)
        if head_now != base_sha:
            return fallback(f"checkout HEAD moved since the job started ({base_sha[:12]} -> {head_now[:12]})")
        if not gitutil.is_ancestor(repo, base_sha, job_sha):
            return fallback("job commit does not descend from the job's base")
        changed = set(gitutil.changed_paths(repo, base_sha, job_sha))
        overlap = sorted(changed.intersection(dirty_paths(repo)))
        if overlap:
            return fallback("uncommitted changes in the checkout overlap the job's files: " + ", ".join(overlap))

        for _ in range(max(1, index_lock_retries)):
            proc = gitutil.run(repo, "merge", "--ff-only", "--quiet", job_sha, check=False)
            if proc.returncode == 0:
                break
            if "index.lock" not in proc.stderr:
                return fallback(f"git merge --ff-only failed: {proc.stderr.strip()}")
            time.sleep(retry_delay)
        else:
            return fallback("git index.lock stayed held by another git process; try again later")

        if gitutil.head(repo) != job_sha:
            return fallback("checkout HEAD did not reach the job commit after the merge")
        return LandResult(mode="dev-tree", branch=job_branch, landed_range=f"{base_sha}..{job_sha}",
                          landed_sha=job_sha)
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def record(store, job_id, result):
    """Store the landed range (base..landed) on the job."""
    store.update(job_id, landed_range=result.landed_range)
