"""Daemon-start recovery: every non-terminal job becomes `interrupted`.

Jobs are never re-run. Each recorded process group is killed if it can still
belong to the job (recorded after the last boot), and each job worktree
under the state dir is removed. The job's branch is kept.
"""

from __future__ import annotations

import os
import re
import subprocess

from . import checks, gitutil
from .runner import kill_group


def boot_time():
    """Seconds since the epoch at last boot, or None when unknown."""
    try:
        if os.path.exists("/proc/stat"):
            with open("/proc/stat") as fh:
                for line in fh:
                    if line.startswith("btime "):
                        return float(line.split()[1])
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
        m = re.search(r"sec = (\d+)", out)
        return float(m.group(1)) if m else None
    except OSError:
        return None


def _remove(job, repo, pgid):
    """Delete the job's worktree without running git inside it (its `.git`
    may be agent-written). The prune target comes from the registry or from
    the gitdir recorded on the job, never from the worktree itself."""
    worktree = job.get("worktree")
    # Never delete a path the daemon did not create.
    if worktree and os.path.lexists(worktree) and checks._inside(worktree, checks.worktrees_root()):
        # remove_worktree kills the group before it deletes anything.
        checks.remove_worktree(repo or checks.repo_of_git_dir(job.get("git_dir")), worktree, pgid=pgid)
    elif pgid:
        kill_group(pgid)


def recover(store, repo_for_app, boot_time=boot_time):
    """Interrupt every non-terminal job; return their ids.

    `repo_for_app(app_id)` returns the registered checkout path or None.
    `boot_time` is a number or a callable returning one (None = unknown).
    """
    booted = boot_time() if callable(boot_time) else boot_time
    ids = []
    for job in store.non_terminal():
        # A pgid recorded before the last boot may now name an unrelated process.
        pgid = job.get("pgid")
        if pgid and not (booted is None or job["updated_at"] >= booted):
            pgid = None
        try:
            _remove(job, repo_for_app(job["app_id"]), pgid)
        except (OSError, ValueError, RuntimeError, gitutil.GitError):
            pass  # the state change below still happens; the worktree is reported by status
        store.transition(job["id"], "interrupted", error=f"daemon restarted while job was {job['state']}")
        ids.append(job["id"])
    return ids
