"""Thin git subprocess helper shared by the core modules.

Every call is an argv list (never a shell string) and runs with hooks disabled,
so a daemon-side git action never executes repo code outside a sandbox.
"""

from __future__ import annotations

import os
import subprocess

GIT_BIN = os.environ.get("APP_IMPROVE_GIT_BIN", "git")

# Hooks would run repo-controlled code (for example a post-merge script the
# agent edited) with the owner's rights. The daemon never runs them.
NO_HOOKS = ["-c", "core.hooksPath=/dev/null"]


class GitError(RuntimeError):
    def __init__(self, args, returncode, stdout, stderr):
        self.args_list = list(args)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(f"git {' '.join(args)} failed ({returncode}): {stderr.strip()}")


def run(repo, *args, check=True, input_text=None):
    """Run `git -C repo <args>`; return CompletedProcess (text mode)."""
    argv = [GIT_BIN, "-C", str(repo), *NO_HOOKS, *args]
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        input=input_text,
        stdin=None if input_text is not None else subprocess.DEVNULL,
    )
    if check and proc.returncode != 0:
        raise GitError(args, proc.returncode, proc.stdout, proc.stderr)
    return proc


def out(repo, *args):
    """Run git and return stripped stdout; raise GitError on failure."""
    return run(repo, *args).stdout.strip()


def head(repo):
    return out(repo, "rev-parse", "HEAD")


def current_branch(repo):
    """Return the checked-out branch name, or None when HEAD is detached."""
    proc = run(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return proc.stdout.strip() or None


def changed_paths(repo, base, head_ref):
    """Paths changed between base and head, renames split into delete + add."""
    data = run(repo, "diff", "--name-only", "--no-renames", "-z", f"{base}..{head_ref}").stdout
    return [p for p in data.split("\0") if p]


def is_ancestor(repo, ancestor, descendant):
    return run(repo, "merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


def safe_ref(ref):
    """Refuse refs that git would parse as options or that hold odd bytes."""
    if not isinstance(ref, str) or not ref or ref.startswith("-") or any(c in ref for c in "\0\n "):
        raise ValueError(f"unsafe git ref: {ref!r}")
    return ref
