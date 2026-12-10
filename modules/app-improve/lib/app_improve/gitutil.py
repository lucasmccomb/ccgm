"""Thin git subprocess helper shared by the core modules.

Every call is an argv list (never a shell string) and runs with hooks disabled,
so a daemon-side git action never executes repo code outside a sandbox.
"""

from __future__ import annotations

import os
import subprocess

GIT_BIN = os.environ.get("APP_IMPROVE_GIT_BIN", "git")

# Hooks and fsmonitor would run repo-controlled code (for example a
# post-merge script the agent edited) with the owner's rights. The daemon
# never runs them.
NO_HOOKS = [
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "core.untrackedCache=false",
]
# Extra settings for git run against a job worktree the agent could write to.
WORKTREE_SAFE = [
    "-c", "core.attributesFile=/dev/null",
    "-c", "submodule.recurse=false",
    "-c", "diff.ignoreSubmodules=all",
]
# Environment that would redirect git or inject config past the -c settings.
_GIT_ENV_DROP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")
_GIT_ENV_DROP_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
# Every commit the daemon makes in a job worktree is its own. Identity env
# vars beat `-c user.name`, so the identity is set through the env.
DAEMON_IDENTITY = {
    "GIT_AUTHOR_NAME": "app-improve",
    "GIT_AUTHOR_EMAIL": "app-improve@localhost",
    "GIT_COMMITTER_NAME": "app-improve",
    "GIT_COMMITTER_EMAIL": "app-improve@localhost",
}


def _base_env():
    """os.environ without git redirection or config-injection variables."""
    return {k: v for k, v in os.environ.items()
            if k not in _GIT_ENV_DROP and not k.startswith(_GIT_ENV_DROP_PREFIXES)}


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
        env=_base_env(),
        capture_output=True,
        text=True,
        input=input_text,
        stdin=None if input_text is not None else subprocess.DEVNULL,
    )
    if check and proc.returncode != 0:
        raise GitError(args, proc.returncode, proc.stdout, proc.stderr)
    return proc


def run_explicit(git_dir, work_tree, *args, check=True, input_text=None):
    """Run git with an explicit --git-dir and --work-tree: no repo discovery.

    For job worktrees, whose files (including `.git`) the agent can write.
    Every inherited GIT_* variable is dropped (identity, config injection,
    redirection). System and global config are skipped so no owner-level
    filter or helper runs on agent-written files; the repo's own config
    still applies. Commits carry the fixed daemon identity.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env.update(DAEMON_IDENTITY)
    argv = [GIT_BIN, f"--git-dir={git_dir}", f"--work-tree={work_tree}", *NO_HOOKS, *WORKTREE_SAFE, *args]
    proc = subprocess.run(
        argv,
        cwd=str(work_tree),
        env=env,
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
