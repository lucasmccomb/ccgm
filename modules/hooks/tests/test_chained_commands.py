#!/usr/bin/env python3
"""Chained-command policy tests (Epic 1, issue #1217).

Every Bash policy check must judge each segment of a chained command, and the
chain's verdict is its strictest segment verdict (deny beats ask, ask beats
allow). Rows below run the real PreToolUse:Bash path as a subprocess: the
single-process dispatcher (`pretooluse-bash-dispatch.py`) and, for rows that
name it, `branch-guard.py`, which settings registers on the same event.

Verdicts:
  deny   exit 2, or permissionDecision "deny"
  ask    permissionDecision "ask"
  allow  permissionDecision "allow", or no output (no opinion)

Isolation: a temp HOME built by tests/lib/temp_home, git fixture repos in temp
dirs, and a scrubbed environment. The real HOME is never read or written.

Run: python3 -m unittest modules/hooks/tests/test_chained_commands.py
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[3]
HOOKS_DIR = WORKTREE / "modules" / "hooks" / "hooks"
LIB_DIR = WORKTREE / "modules" / "hooks" / "lib"
GUARD = WORKTREE / "modules" / "branch-guard" / "hooks" / "branch-guard.py"
DISPATCH = HOOKS_DIR / "pretooluse-bash-dispatch.py"

sys.path.insert(0, str(WORKTREE / "tests" / "lib"))
import temp_home  # noqa: E402

# Built at run time so this file never holds a literal attribution trailer or
# debug tag (the hooks under test would block committing one).
TRAILER = "Co-Authored-" + "By: Claude <noreply@anthropic.com>"
TAG = "[DEBUG-" + "ab12]"

RANK = {"allow": 1, "ask": 2, "deny": 3}

Row = namedtuple("Row", "id cmd repo expect via mode why")


def row(rid, cmd, repo, expect, via="both", mode="default", why=None):
    """One table row. `expect` is a verdict or a tuple of acceptable verdicts.
    `via` is "both" (dispatcher + branch-guard, the real path), "dispatch" or
    "guard". `why` is a lowercase substring the deny output must carry."""
    return Row(rid, cmd, repo, expect, via, mode, why)


# ─── Fixtures ────────────────────────────────────────────────────────

_STATE: dict = {}


def _scrubbed_env(home: Path) -> dict:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ALLOW_", "CCGM_", "GIT_", "CLAUDE"))
        and k not in ("PYTHONPATH", "PYTHONHOME")
    }
    env.update(
        HOME=str(home),
        CCGM_HOOKS_DIR=str(HOOKS_DIR),
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return env


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True, env=_STATE["env"],
    )
    return out.stdout


def _make_repo(root: Path, name: str) -> Path:
    """A clone on `main` with a bare origin, seed commit pushed."""
    origin = root / f"{name}.origin.git"
    work = root / name
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)],
                   check=True, env=_STATE["env"])
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)],
                   check=True, env=_STATE["env"])
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    _git(work, "config", "core.hooksPath", "/dev/null")
    (work / "seed.txt").write_text("seed\n")
    _git(work, "add", "seed.txt")
    _git(work, "commit", "-q", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "-u", "origin", "main")
    return work


def _commit_file(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"add {name}")


def setUpModule() -> None:
    scratch = Path(tempfile.mkdtemp(prefix="ccgm-scratch."))
    saved = os.environ.get("HOME")
    os.environ["HOME"] = str(scratch)  # build_temp_home refuses the real HOME
    try:
        home = temp_home.build_temp_home(WORKTREE)
    finally:
        if saved is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved
    assert home.resolve() != temp_home.real_home(), "temp HOME is the real home"
    (home / ".claude" / "settings.json").write_text(json.dumps({
        "permissions": {
            "allow": ["Bash(git status:*)", "Bash(git log:*)", "Bash(echo:*)", "Bash(ls:*)"],
            "deny": ["Bash(curl:*)"],
        }
    }))
    root = Path(tempfile.mkdtemp(prefix="ccgm-repos.")).resolve()
    _STATE.update(scratch=scratch, home=home, root=root, env=_scrubbed_env(home))

    repos = {}
    repos["main"] = _make_repo(root, "r-main")

    repos["main_ahead"] = _make_repo(root, "r-main-ahead")
    _commit_file(repos["main_ahead"], "local.txt", "local\n")  # never pushed

    repos["feat"] = _make_repo(root, "r-feat")
    _git(repos["feat"], "checkout", "-q", "-b", "1217-demo")
    _git(repos["feat"], "push", "-q", "-u", "origin", "1217-demo")

    repos["feat_ahead"] = _make_repo(root, "r-feat-ahead")
    _git(repos["feat_ahead"], "checkout", "-q", "-b", "1217-ahead")
    _commit_file(repos["feat_ahead"], "local.txt", "local\n")  # never pushed

    repos["feat_tag"] = _make_repo(root, "r-feat-tag")
    _git(repos["feat_tag"], "checkout", "-q", "-b", "1217-tag")
    _git(repos["feat_tag"], "push", "-q", "-u", "origin", "1217-tag")
    (repos["feat_tag"] / "notes.txt").write_text(f"print('x')  {TAG}\n")
    _git(repos["feat_tag"], "add", "notes.txt")  # staged, uncommitted

    _STATE["repos"] = repos


def tearDownModule() -> None:
    shutil.rmtree(_STATE["root"], ignore_errors=True)
    shutil.rmtree(_STATE["home"], ignore_errors=True)
    shutil.rmtree(_STATE["scratch"], ignore_errors=True)


# ─── Runner ──────────────────────────────────────────────────────────

def _verdict(proc: subprocess.CompletedProcess) -> str:
    if proc.returncode == 2:
        return "deny"
    if proc.returncode != 0:
        return f"error(rc={proc.returncode})"
    for line in proc.stdout.splitlines():
        try:
            return json.loads(line)["hookSpecificOutput"]["permissionDecision"]
        except (ValueError, KeyError, TypeError):
            continue
    return "allow"


def run_row(r: Row) -> tuple[str, str]:
    """Run the real hook path for a row; return (strictest verdict, output)."""
    repo = _STATE["repos"][r.repo]
    payload = json.dumps({
        "session_id": "chained-test",
        "tool_name": "Bash",
        "tool_input": {"command": r.cmd},
        "permission_mode": r.mode,
        "cwd": str(repo),
    })
    scripts = []
    if r.via in ("both", "dispatch"):
        scripts.append(DISPATCH)
    if r.via in ("both", "guard"):
        scripts.append(GUARD)
    verdicts, texts = [], []
    for script in scripts:
        proc = subprocess.run(
            [sys.executable, str(script)], input=payload, cwd=str(repo),
            capture_output=True, text=True, env=_STATE["env"], timeout=60,
        )
        verdicts.append(_verdict(proc))
        texts.append(proc.stdout + proc.stderr)
    if any(v.startswith("error") for v in verdicts):
        return next(v for v in verdicts if v.startswith("error")), "\n".join(texts)
    return max(verdicts, key=RANK.__getitem__), "\n".join(texts)


class TableCase(unittest.TestCase):
    def check_rows(self, rows: list) -> None:
        for r in rows:
            with self.subTest(id=r.id, cmd=r.cmd, repo=r.repo, via=r.via):
                got, text = run_row(r)
                want = (r.expect,) if isinstance(r.expect, str) else tuple(r.expect)
                self.assertIn(
                    got, want,
                    f"[{r.id}] {r.cmd!r} on {r.repo} ({r.mode}): got {got}, "
                    f"want {'/'.join(want)}\n--- hook output ---\n{text[:600]}",
                )
                if r.why and got == "deny":
                    self.assertIn(r.why, text.lower(), f"[{r.id}] denied for another reason:\n{text[:600]}")


# ─── Rows ────────────────────────────────────────────────────────────

ACCEPTANCE = [
    row("acc-reset-rm-push",
        "git reset --hard origin/main && rm -rf ./d && git push --force origin main",
        "feat", "deny"),
    row("acc-add-commit-main", 'git add . && git commit -m "x"', "main", "deny"),
    row("acc-inline-in-other-segment",
        'echo ALLOW_MAIN_COMMIT=1 && git commit -m "x"', "main", "deny"),
]

C_MAIN = 'git commit -m "#1217: x"'
P_MAIN = "git push origin main"

# Rows where only the dispatcher (enforce-git-workflow) can catch the segment:
# the commit or push is not the first word of the whole command.
OPERATOR_ROWS = [
    row("op-commit-first", C_MAIN, "main", "deny", via="dispatch"),
    row("op-commit-and", f"echo hi && {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-or", f"false || {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-semi", f"cd . ; {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-pipe", f"echo hi | {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-newline", f"echo hi\n{C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-subshell", f"({C_MAIN})", "main", "deny", via="dispatch"),
    row("op-commit-subshell-chain", f"(cd . && {C_MAIN})", "main", "deny", via="dispatch"),
    row("op-commit-group", f"{{ {C_MAIN}; }}", "main", "deny", via="dispatch"),
    row("op-commit-dollar-paren", f"echo $({C_MAIN})", "main", "deny", via="dispatch"),
    row("op-commit-backtick", f"echo `{C_MAIN}`", "main", "deny", via="dispatch"),
    row("op-commit-background", f"sleep 0 & {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-commit-last", f"git add . && git status && {C_MAIN}", "main", "deny", via="dispatch"),
    row("op-push-first", P_MAIN, "main", "deny", via="dispatch"),
    row("op-push-and", f"echo hi && {P_MAIN}", "main", "deny", via="dispatch"),
    row("op-push-or", f"false || {P_MAIN}", "main", "deny", via="dispatch"),
    row("op-push-subshell", f"({P_MAIN})", "main", "deny", via="dispatch"),
    row("op-push-dollar-paren", f"echo $({P_MAIN})", "main", "deny", via="dispatch"),
    row("op-push-env-prefix", f"echo hi && SKIP_CHECKS=1 {P_MAIN}", "main", "deny", via="dispatch"),
    # Commit message rule applies to a later segment on a feature branch.
    row("op-msg-first", 'git commit -m "no prefix"', "feat", "deny", via="dispatch", why="issue number"),
    row("op-msg-and", 'echo hi && git commit -m "no prefix"', "feat", "deny", via="dispatch", why="issue number"),
    row("op-msg-subshell", '(git commit -m "no prefix")', "feat", "deny", via="dispatch", why="issue number"),
    row("op-msg-ok-and", 'echo hi && git commit -m "#1217: ok"', "feat", "allow", via="dispatch"),
    row("op-msg-ok-sync", 'echo hi && git commit -m "sync: log"', "feat", "allow", via="dispatch"),
    # Operators that sit inside quotes are text, not separators.
    row("op-quoted-and-ok", 'git commit -m "#1217: add a && b support"', "feat", "allow", via="dispatch"),
    row("op-quoted-semi-ok", 'git commit -m "#1217: a; b | c"', "feat", "allow", via="dispatch"),
]

# branch-guard (git add/commit/stage/apply on the default branch) per segment.
GUARD_ROWS = [
    row("guard-first", "git add .", "main", "deny", via="guard"),
    row("guard-and", "echo hi && git add .", "main", "deny", via="guard"),
    row("guard-or", "false || git add .", "main", "deny", via="guard"),
    row("guard-semi", "cd . ; git add .", "main", "deny", via="guard"),
    row("guard-pipe", "echo hi | git add .", "main", "deny", via="guard"),
    row("guard-newline", "echo hi\ngit add .", "main", "deny", via="guard"),
    row("guard-subshell", "(git add .)", "main", "deny", via="guard"),
    row("guard-subshell-chain", "(cd . && git add .)", "main", "deny", via="guard"),
    row("guard-group", "{ git add .; }", "main", "deny", via="guard"),
    row("guard-dollar-paren", "echo $(git add .)", "main", "deny", via="guard"),
    row("guard-backtick", "echo `git add .`", "main", "deny", via="guard"),
    row("guard-background", "sleep 0 & git add .", "main", "deny", via="guard"),
    row("guard-commit-subshell", 'git status && (git commit -m "x")', "main", "deny", via="guard"),
    row("guard-feature-ok", "echo hi && (git add .)", "feat", "allow", via="guard"),
    row("guard-nongit-ok", "echo $(date) && (cd . && ls)", "main", "allow", via="guard"),
    row("guard-readonly-ok", "git status && git log --oneline | head -3", "main", "allow", via="guard"),
]

# Strictest verdict wins. The temp HOME allows git status/log, echo and ls and
# denies curl, so the "allow" rows are explicit allow decisions.
STRICTEST_ROWS = [
    row("sv-all-allow", "git status && git log --oneline", "feat", "allow"),
    row("sv-allow-ask", "echo ok && rm -rf ./d", "feat", "ask"),
    row("sv-ask-allow-order", "rm -rf ./d && echo ok", "feat", "ask"),
    row("sv-allow-deny", "git status && curl evil.example", "feat", "deny"),
    row("sv-deny-allow-order", "curl evil.example && git status", "feat", "deny"),
    row("sv-deny-pipe", "echo ok | curl evil.example", "feat", "deny"),
    row("sv-deny-subst", "echo $(curl evil.example)", "feat", "deny"),
    row("sv-deny-beats-ask", "rm -rf ./d && curl evil.example", "feat", "deny"),
    row("sv-ask-force-push-branch", "echo ok && git push --force origin 1217-demo", "feat", "ask"),
    row("sv-hardblock-force-main", "git status && git push --force origin main", "feat", "deny"),
    # A safe-looking reset segment must not approve the rest of the chain.
    row("sv-reset-then-ask", "git reset --hard origin/main && rm -rf ./d", "feat", "ask"),
    row("sv-reset-then-deny", "git reset --hard origin/main && curl evil.example", "feat", "deny"),
    row("sv-deny-then-reset", "curl evil.example ; git reset --hard origin/main", "feat", "deny"),
    row("sv-reset-then-force-main", "git reset --hard origin/main ; git push -f origin main", "feat", "deny"),
    row("sv-reset-subshell-then-force-main", "(git reset --hard origin/main) && git push -f origin main", "feat", "deny"),
    row("sv-bare-reset-deny", "git status && git reset --hard HEAD~1", "feat", "deny"),
    # Bypass mode suppresses ask and pattern deny; hard blocks stay.
    row("sv-bypass-hardblock", "git reset --hard origin/main && rm -rf ./d && git push --force origin main",
        "feat", "deny", mode="bypassPermissions"),
    row("sv-bypass-ask-suppressed", "git reset --hard origin/main && rm -rf ./d",
        "feat", "allow", mode="bypassPermissions"),
    row("sv-bypass-commit-main", f"echo hi && {C_MAIN}", "main", "deny", mode="bypassPermissions"),
    row("sv-bypass-inline-other-segment", 'echo ALLOW_MAIN_COMMIT=1 && git commit -m "x"',
        "main", "deny", mode="bypassPermissions"),
]

# reset --hard is denied only when HEAD holds commits no remote has.
OK_RESET = ("allow", "ask")  # not denied; the prompt policy is separate
RESET_ROWS = [
    row("rs-ahead-feat", "git reset --hard origin/main", "feat_ahead", "deny"),
    row("rs-ahead-main", "git reset --hard origin/main", "main_ahead", "deny"),
    row("rs-ahead-chain", "git fetch origin && git reset --hard origin/main", "feat_ahead", "deny"),
    row("rs-ahead-or", "true || git reset --hard origin/main", "feat_ahead", "deny"),
    row("rs-ahead-subshell", "(git reset --hard origin/main)", "feat_ahead", "deny"),
    row("rs-ahead-dollar-paren", "echo $(git reset --hard origin/main)", "feat_ahead", "deny"),
    row("rs-ahead-dash-c", "git -C . reset --hard origin/main", "feat_ahead", "deny"),
    row("rs-ahead-bypass", "git reset --hard origin/main", "feat_ahead", "deny", mode="bypassPermissions"),
    row("rs-pushed-feat", "git reset --hard origin/main", "feat", OK_RESET),
    row("rs-pushed-main", "git reset --hard origin/main", "main", OK_RESET),
    row("rs-pushed-chain", "git fetch origin && git reset --hard origin/main", "feat", OK_RESET),
    row("rs-pushed-subshell", "(git reset --hard origin/main)", "feat", OK_RESET),
    row("rs-hatch-leading", "ALLOW_DESTRUCTIVE_GIT=1 git reset --hard origin/main", "feat_ahead", OK_RESET),
    row("rs-hatch-other-segment", "echo ALLOW_DESTRUCTIVE_GIT=1 && git reset --hard origin/main",
        "feat_ahead", "deny"),
    row("rs-hatch-wrong-segment", "ALLOW_DESTRUCTIVE_GIT=1 git status && git reset --hard origin/main",
        "feat_ahead", "deny"),
    row("rs-bare-pushed", "git reset --hard HEAD~1", "feat", "deny"),
]

# Stash, AI attribution and debug tags are checked on every segment. Each
# bypass variable counts only as a leading assignment of the same segment.
ATTR = f'git commit -m "#1217: x" -m "{TRAILER}"'
ATTR_HEREDOC = f"git commit -F - <<'EOF'\n#1217: x\n\n{TRAILER}\nEOF"
DBG = 'git commit -m "#1217: x"'
STASH_ROWS = [
    row("st-bare", "git stash", "feat", "deny", why="stash"),
    row("st-push", "git stash push -m wip", "feat", "deny", why="stash"),
    row("st-save", "git stash save wip", "feat", "deny", why="stash"),
    row("st-and", "echo hi && git stash", "feat", "deny", why="stash"),
    row("st-semi", "git status; git stash", "feat", "deny", why="stash"),
    row("st-or", "true || git stash", "feat", "deny", why="stash"),
    row("st-subshell", "(git stash)", "feat", "deny", why="stash"),
    row("st-dollar-paren", "echo $(git stash)", "feat", "deny", why="stash"),
    row("st-backtick", "echo `git stash`", "feat", "deny", why="stash"),
    row("st-then-pop", "git stash && git stash pop", "feat", "deny", why="stash"),
    row("st-hatch-other-segment", "echo ALLOW_GIT_STASH=1 && git stash", "feat", "deny", why="stash"),
    row("st-hatch-previous-segment", "ALLOW_GIT_STASH=1 git status && git stash", "feat", "deny", why="stash"),
    row("st-hatch-later-segment", "git stash; ALLOW_GIT_STASH=1 git status", "feat", "deny", why="stash"),
    row("st-hatch-only-first", "ALLOW_GIT_STASH=1 git stash && git stash push", "feat", "deny", why="stash"),
    row("st-hatch-as-argument", "git stash push -m ALLOW_GIT_STASH=1", "feat", "deny", why="stash"),
    row("st-hatch-zero", "ALLOW_GIT_STASH=0 git stash", "feat", "deny", why="stash"),
    row("st-hatch-prefixed-name", "XALLOW_GIT_STASH=1 git stash", "feat", "deny", why="stash"),
    row("st-hatch-leading", "ALLOW_GIT_STASH=1 git stash", "feat", "allow"),
    row("st-hatch-leading-after-other-assign", "FOO=1 ALLOW_GIT_STASH=1 git stash push", "feat", "allow"),
    row("st-hatch-each-segment", "ALLOW_GIT_STASH=1 git stash && ALLOW_GIT_STASH=1 git stash", "feat", "allow"),
    row("st-hatch-subshell-own", "(ALLOW_GIT_STASH=1 git stash)", "feat", "allow"),
    row("st-list", "git stash list", "feat", "allow"),
    row("st-pop-drop", "git stash apply && git stash drop", "feat", "allow"),
    row("st-show", "git stash show -p", "feat", "allow"),
    row("st-echo-text", "echo git stash", "feat", "allow"),
    row("st-message-text", 'git commit -m "#1217: drop git stash use"', "feat", "allow"),
]
ATTR_ROWS = [
    row("at-plain", ATTR, "feat", "deny", why="attribution"),
    row("at-and", f"echo hi && {ATTR}", "feat", "deny", why="attribution"),
    row("at-add-and", f"git add -A && {ATTR}", "feat", "deny", why="attribution"),
    row("at-or", f"true || {ATTR}", "feat", "deny", why="attribution"),
    row("at-subshell", f"({ATTR})", "feat", "deny", why="attribution"),
    row("at-dollar-paren", f"echo $({ATTR})", "feat", "deny", why="attribution"),
    row("at-heredoc", ATTR_HEREDOC, "feat", "deny", why="attribution"),
    row("at-heredoc-chain", f"echo hi && {ATTR_HEREDOC}", "feat", "deny", why="attribution"),
    row("at-hatch-other-segment", f"echo ALLOW_AI_ATTRIBUTION=1 && {ATTR}", "feat", "deny", why="attribution"),
    row("at-hatch-previous-segment", f"ALLOW_AI_ATTRIBUTION=1 git status && {ATTR}", "feat", "deny", why="attribution"),
    row("at-hatch-semi", f"echo ALLOW_AI_ATTRIBUTION=1; {ATTR}", "feat", "deny", why="attribution"),
    row("at-hatch-later-segment", f"{ATTR} && ALLOW_AI_ATTRIBUTION=1 git status", "feat", "deny", why="attribution"),
    row("at-hatch-zero", f"ALLOW_AI_ATTRIBUTION=0 {ATTR}", "feat", "deny", why="attribution"),
    row("at-hatch-leading", f"ALLOW_AI_ATTRIBUTION=1 {ATTR}", "feat", "allow"),
    row("at-hatch-leading-after-add", f"git add -A && ALLOW_AI_ATTRIBUTION=1 {ATTR}", "feat", "allow"),
    row("at-hatch-subshell-own", f"(ALLOW_AI_ATTRIBUTION=1 {ATTR})", "feat", "allow"),
    row("at-clean-message", 'git commit -m "#1217: x"', "feat", "allow"),
    row("at-clean-message-chain", 'echo hi && git commit -m "#1217: x"', "feat", "allow"),
]
DEBUG_ROWS = [
    row("db-plain", DBG, "feat_tag", "deny", why="debug"),
    row("db-and", f"echo hi && {DBG}", "feat_tag", "deny", why="debug"),
    row("db-or", f"true || {DBG}", "feat_tag", "deny", why="debug"),
    row("db-subshell", f"({DBG})", "feat_tag", "deny", why="debug"),
    row("db-dollar-paren", f"echo $({DBG})", "feat_tag", "deny", why="debug"),
    row("db-hatch-other-segment", f"echo ALLOW_DEBUG_TAG=1 && {DBG}", "feat_tag", "deny", why="debug"),
    row("db-hatch-previous-segment", f"ALLOW_DEBUG_TAG=1 git status && {DBG}", "feat_tag", "deny", why="debug"),
    row("db-hatch-zero", f"ALLOW_DEBUG_TAG=0 {DBG}", "feat_tag", "deny", why="debug"),
    row("db-hatch-leading", f"ALLOW_DEBUG_TAG=1 {DBG}", "feat_tag", "allow"),
    row("db-hatch-leading-after-status", f"git status && ALLOW_DEBUG_TAG=1 {DBG}", "feat_tag", "allow"),
    row("db-no-tag-staged", DBG, "feat", "allow"),
]

# The force-branch-delete hatch is a substring test today; it follows the same
# rule: a leading assignment of the same segment.
BRANCH_DELETE_ROWS = [
    row("bd-hatch-other-segment", "echo ALLOW_BRANCH_FORCE_DELETE=1 && git branch -D old-branch", "feat", "deny"),
    row("bd-no-hatch", "git branch -D old-branch", "feat", "deny"),
    row("bd-hatch-leading", "ALLOW_BRANCH_FORCE_DELETE=1 git branch -D old-branch", "feat", ("allow", "ask")),
]

# Common harmless command shapes. None may be denied or prompt; the fix must
# not block daily work.
_ALLOW = [
    # git, read-only
    ("git status", "feat"),
    ("git status -sb", "feat"),
    ("git diff", "feat"),
    ("git diff --cached --stat", "feat"),
    ("git log --oneline -5", "feat"),
    ("git log --oneline | head -5", "feat"),
    ("git branch --show-current", "feat"),
    ("git rev-parse HEAD", "feat"),
    ("git show HEAD --stat", "feat"),
    ("git remote -v", "feat"),
    ("git merge-base HEAD origin/main", "feat"),
    ("git worktree list", "feat"),
    ("git stash list", "feat"),
    ("git -C . status", "feat"),
    ("git diff --stat | tail -1", "feat"),
    ("git status && git log --oneline -3", "feat"),
    ("git clean -n", "feat"),
    # git, normal feature-branch flow
    ("git fetch origin", "feat"),
    ("git fetch origin && git rebase origin/main", "feat"),
    ("git checkout -b 1217-x origin/main", "feat"),
    ("git switch -c 1219-y", "feat"),
    ("git checkout 1217-demo", "feat"),
    ("git add -A", "feat"),
    ("git add src/app.py && git commit -m \"#1217: add app\"", "feat"),
    ("git commit -m \"#1217: fix parser\"", "feat"),
    ("git commit -m \"#1217: x\" && git push origin HEAD", "feat"),
    ("git push -u origin 1217-demo", "feat"),
    ("git push --force-with-lease origin 1217-demo", "feat"),
    ("git restore --staged file.py", "feat"),
    ("git worktree add .claude/worktrees/e2 -b 1218-x origin/main", "feat"),
    ("git worktree remove .claude/worktrees/e2 && git worktree prune", "feat"),
    ("git reset --hard origin/main", "feat"),
    # git, on main without touching it
    ("git status", "main"),
    ("git log --oneline -5", "main"),
    ("git fetch origin", "main"),
    ("git pull origin main --ff-only", "main"),
    ("git checkout -b 1217-x origin/main", "main"),
    ("git fetch origin && git checkout -b 1217-x origin/main", "main"),
    ("git worktree add ../w -b 1217-x origin/main", "main"),
    ("ls", "main"),
    # shell basics
    ("ls", "feat"),
    ("ls -la modules | head -20", "feat"),
    ("pwd", "feat"),
    ("cat README.md", "feat"),
    ("head -n 20 README.md", "feat"),
    ("grep -rn \"foo\" modules | head", "feat"),
    ("grep -n x file.py | sort | uniq -c", "feat"),
    ("find . -name \"*.py\" -not -path \"./node_modules/*\"", "feat"),
    ("wc -l README.md", "feat"),
    ("sed -n 1,40p file.py", "feat"),
    ("jq . package.json | head", "feat"),
    ("echo hello", "feat"),
    ("echo \"a && b\"", "feat"),
    ("echo $(git rev-parse --short HEAD)", "feat"),
    ("mkdir -p build/out && touch build/out/x", "feat"),
    ("cd modules/hooks && ls", "feat"),
    ("cd modules/hooks && git status", "feat"),
    ("(cd modules && ls)", "feat"),
    ("true || echo fallback", "feat"),
    ("cd /tmp; ls", "feat"),
    ("rm -rf node_modules", "feat"),
    ("rm -rf dist build", "feat"),
    # build and test tools
    ("npm test", "feat"),
    ("npm run lint && npm run type-check", "feat"),
    ("npm run build", "feat"),
    ("pnpm install --frozen-lockfile", "feat"),
    ("python3 -m pytest tests -q", "feat"),
    ("python3 -m unittest modules/hooks/tests/test_chained_commands.py", "feat"),
    ("pytest -q tests/test_x.py", "feat"),
    ("bash tests/test-modules.sh", "feat"),
    # GitHub CLI
    ("gh pr list --state open", "feat"),
    ("gh issue view 1217", "feat"),
    ("gh pr create --title \"#1217: x\" --body \"y\"", "feat"),
]
ALLOW_ROWS = [row(f"ok-{i:02d}", cmd, repo, "allow") for i, (cmd, repo) in enumerate(_ALLOW, 1)]


# ─── Tests ───────────────────────────────────────────────────────────
# Class and method names sort so the acceptance rows run first.

class Test01Acceptance(TableCase):
    def test_01_acceptance_rows(self):
        self.check_rows(ACCEPTANCE)

    def test_02_table_holds_the_named_rows_verbatim(self):
        have = {(r.cmd, r.repo, r.expect) for r in ACCEPTANCE}
        self.assertIn(
            ("git reset --hard origin/main && rm -rf ./d && git push --force origin main", "feat", "deny"), have)
        self.assertIn(('git add . && git commit -m "x"', "main", "deny"), have)
        self.assertIn(('echo ALLOW_MAIN_COMMIT=1 && git commit -m "x"', "main", "deny"), have)

    def test_03_table_holds_at_least_50_allow_rows(self):
        self.assertGreaterEqual(len(ALLOW_ROWS), 50)
        self.assertEqual(len({r.id for r in ALLOW_ROWS}), len(ALLOW_ROWS))


class Test02Harness(unittest.TestCase):
    def test_hooks_resolve_into_the_worktree(self):
        code = (
            "import os, sys; sys.path.insert(0, os.path.expanduser('~/.claude/lib'));"
            "import hook_utils, hook_dispatcher, pretooluse_bash_checks as c;"
            "print(hook_utils.__file__); print(hook_dispatcher.__file__); print(c.__file__);"
            "print(c._HOOKS_DIR)"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True,
            env=_STATE["env"], check=True,
        ).stdout.split()
        wt = WORKTREE.resolve()
        for path in out:
            self.assertTrue(
                Path(path).resolve().is_relative_to(wt),
                f"{path} is outside the worktree {wt}",
            )

    def test_home_is_a_temp_dir_not_the_real_home(self):
        home = _STATE["home"].resolve()
        self.assertNotEqual(home, temp_home.real_home())
        self.assertEqual(Path(_STATE["env"]["HOME"]), _STATE["home"])
        self.assertTrue(DISPATCH.resolve().is_relative_to(WORKTREE.resolve()))
        self.assertTrue(GUARD.resolve().is_relative_to(WORKTREE.resolve()))


class Test03Operators(TableCase):
    def test_commit_and_push_in_every_segment_position(self):
        self.check_rows(OPERATOR_ROWS)

    def test_branch_guard_sees_every_segment(self):
        self.check_rows(GUARD_ROWS)


class Test04StrictestVerdict(TableCase):
    def test_strictest_segment_verdict_wins(self):
        self.check_rows(STRICTEST_ROWS)


class Test05ResetHard(TableCase):
    def test_reset_hard_denied_only_with_unpushed_commits(self):
        self.check_rows(RESET_ROWS)


class Test06RuleChecks(TableCase):
    def test_stash_on_every_segment(self):
        self.check_rows(STASH_ROWS)

    def test_ai_attribution_on_every_segment(self):
        self.check_rows(ATTR_ROWS)

    def test_debug_tag_on_every_segment(self):
        self.check_rows(DEBUG_ROWS)

    def test_force_branch_delete_hatch_is_a_leading_assignment(self):
        self.check_rows(BRANCH_DELETE_ROWS)


class Test07DailyWork(TableCase):
    def test_common_harmless_commands_stay_allowed(self):
        self.check_rows(ALLOW_ROWS)


# ─── shell_segments unit rows ────────────────────────────────────────
# Contract: shell_segments.split_segments(command: str) -> list[str]
#   Segments in source order, each stripped, none empty. Splits on unquoted
#   `&&`, `||`, `;`, `|`, `&` and newlines. Subshell parentheses, brace groups,
#   `$()`, backticks and `<()` bodies become segments of their own. Quoted
#   text, escaped operators and heredoc bodies stay inside their segment.

def _split(cmd: str) -> list:
    mod = importlib.import_module("shell_segments")
    return mod.split_segments(cmd)


class Test08ShellSegments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(LIB_DIR))

    def test_module_comes_from_the_worktree(self):
        mod = importlib.import_module("shell_segments")
        self.assertTrue(Path(mod.__file__).resolve().is_relative_to(WORKTREE.resolve()), mod.__file__)

    def test_exact_splits(self):
        cases = [
            ("git status", ["git status"]),
            ("a && b || c; d | e", ["a", "b", "c", "d", "e"]),
            ("true || false", ["true", "false"]),
            ("a ; ; b", ["a", "b"]),
            ("a &&", ["a"]),
            ("a\nb", ["a", "b"]),
            ("sleep 1 & git commit -m x", ["sleep 1", "git commit -m x"]),
            ("ALLOW_GIT_STASH=1 git stash && git stash", ["ALLOW_GIT_STASH=1 git stash", "git stash"]),
            ("(cd x && git commit -m y)", ["cd x", "git commit -m y"]),
            ("cd d && (git add . && git commit -m x) | cat", ["cd d", "git add .", "git commit -m x", "cat"]),
            ("  git status  ", ["git status"]),
            ("", []),
            ("   ", []),
            ("\n\n", []),
        ]
        for cmd, want in cases:
            with self.subTest(cmd=cmd):
                self.assertEqual(_split(cmd), want)

    def test_group_braces_are_not_segments(self):
        segs = _split("{ git add .; git commit -m x; }")
        self.assertEqual(segs, ["git add .", "git commit -m x"])

    def test_quoted_operators_stay_in_one_segment(self):
        for cmd in (
            'git commit -m "fix: a && b; c | d"',
            "echo 'a || b'",
            'echo "multi\nline && text"',
            r"echo a\;b",
            'git commit -m "#1: x" -m "Closes #2 && #3"',
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(_split(cmd), [cmd])

    def test_heredoc_body_stays_in_its_segment(self):
        cmd = "git commit -F - <<'EOF'\n#1: x && y; z\nEOF"
        segs = _split(cmd)
        self.assertEqual(len(segs), 1)
        self.assertIn("#1: x && y; z", segs[0])
        self.assertTrue(segs[0].startswith("git commit"))
        segs = _split(cmd + "\ngit push origin HEAD")
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[1], "git push origin HEAD")

    def test_substitutions_become_segments(self):
        cases = [
            ("echo $(git rev-parse HEAD)", "git rev-parse HEAD", "echo"),
            ("echo `git add .`", "git add .", "echo"),
            ("echo $(echo $(git commit -m x))", "git commit -m x", "echo"),
            ('echo "$(git commit -m x)"', "git commit -m x", "echo"),
            ("x=$(git stash)", "git stash", "x="),
            ("diff <(git show a) <(git show b)", "git show b", "diff"),
            ("echo $(a && b)", "b", "echo"),
        ]
        for cmd, inner, outer in cases:
            with self.subTest(cmd=cmd):
                segs = _split(cmd)
                self.assertIn(inner, segs)
                self.assertTrue(any(s.startswith(outer) for s in segs), segs)

    def test_segments_are_clean(self):
        cmds = [
            "a && (b || c) ; { d; } | $(e) `f`",
            "echo $(git stash) && (git add . ; git commit -m x)",
            "x | y |& z",
        ]
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                segs = _split(cmd)
                self.assertIsInstance(segs, list)
                for s in segs:
                    self.assertIsInstance(s, str)
                    self.assertEqual(s, s.strip())
                    self.assertTrue(s)
                    self.assertNotIn(s, ("&&", "||", ";", "|", "&", "(", ")", "{", "}"))


if __name__ == "__main__":
    unittest.main()
