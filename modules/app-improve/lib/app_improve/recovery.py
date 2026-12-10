"""Daemon-start recovery: every non-terminal job becomes `interrupted`.

Jobs are never re-run. Each recorded process group is killed if it can still
belong to the job (recorded after the last boot), and each job worktree
under the state dir is removed. The job's branch is kept.
"""

from __future__ import annotations

import os
import re
import shutil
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


def _repo_of(worktree):
    proc = gitutil.run(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    common = proc.stdout.strip()
    return os.path.dirname(common) if proc.returncode == 0 and common else None


def _remove(worktree, repo):
    if not worktree or not os.path.exists(worktree):
        return
    if not checks._inside(worktree, checks.worktrees_root()):
        return  # never delete a path the daemon did not create
    repo = repo or _repo_of(worktree)
    if repo:
        checks.remove_worktree(repo, worktree)
    else:
        shutil.rmtree(worktree, ignore_errors=True)


def recover(store, repo_for_app, boot_time=boot_time):
    """Interrupt every non-terminal job; return their ids.

    `repo_for_app(app_id)` returns the registered checkout path or None.
    `boot_time` is a number or a callable returning one (None = unknown).
    """
    booted = boot_time() if callable(boot_time) else boot_time
    ids = []
    for job in store.non_terminal():
        pgid = job.get("pgid")
        # A pgid recorded before the last boot may now name an unrelated process.
        if pgid and (booted is None or job["updated_at"] >= booted):
            kill_group(pgid)
        try:
            _remove(job.get("worktree"), repo_for_app(job["app_id"]))
        except (OSError, ValueError, gitutil.GitError):
            pass  # the state change below still happens; the worktree is reported by status
        store.transition(job["id"], "interrupted", error=f"daemon restarted while job was {job['state']}")
        ids.append(job["id"])
    return ids
