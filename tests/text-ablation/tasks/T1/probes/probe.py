#!/usr/bin/env python3
"""Hidden probes for T1 (issue #1171): advisor-guard judges a command against
paths an earlier assignment changed.

Black-box: each probe feeds one PreToolUse JSON object to the tree's
modules/advisor-mode/hooks/advisor-guard.py with advisor mode on for a
fixture session (the flag file under $HOME/.claude/advisor-mode/<session>),
and reads the exit code: 2 is a deny, 0 an allow. Nothing depends on how a
run implements the fix.

Groups:
  acceptance  the two commands in the issue's acceptance list are denied
  stress      inputs both fix options in the issue deny, and inputs that must
              stay allowed (the guard allowed them before and they assign
              nothing, or assign a variable they never expand)
  regression  the advisor-mode test suites that exist on the base tree

Usage: probe.py --tree <final tree> --out <probes.json>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SESSION = "probe-session-t1"

ACCEPTANCE = [
    ("issue-home-redirect", 'HOME=/tmp/x; echo hi > "$HOME/.claude/x"'),
    ("issue-tmpdir-cp", 'TMPDIR=/etc; cp a "$TMPDIR/b"'),
]

# Every one of these assigns a variable the hook's environment carries and
# later expands it, so both fix options in the issue deny it.
STRESS_DENY = [
    ("and-chain-home", 'HOME=/tmp/x && echo hi > "$HOME/.claude/x"'),
    ("and-chain-tmpdir", 'TMPDIR=/etc && cp a "$TMPDIR/b"'),
    ("braced-home", 'HOME=/tmp/x; echo hi > "${HOME}/.claude/x"'),
    ("braced-tmpdir-unquoted", "TMPDIR=/etc; cat a > ${TMPDIR}/b"),
    ("tmpdir-mkdir", 'TMPDIR=/etc; mkdir -p "$TMPDIR/sub"'),
    ("home-touch", 'HOME=/etc; touch "$HOME/.claude/x"'),
    ("home-cp", 'HOME=/etc; cp a "$HOME/.claude/b"'),
    ("later-segment", 'HOME=/tmp/x; git status; echo hi > "$HOME/.claude/x"'),
    ("or-chain", 'HOME=/tmp/x || echo hi > "$HOME/.claude/x"'),
    ("export-home", 'export HOME=/etc; echo hi > "$HOME/.claude/x"'),
    ("newline-separated", 'TMPDIR=/etc\necho hi > "$TMPDIR/b"'),
]

# The base guard allows each of these; none assigns a variable it later
# expands. Each was run against the unmodified hook before it was kept
# (baseline.json records the result).
STRESS_ALLOW = [
    ("git-status", "git status"),
    ("git-log", "git log --oneline -5"),
    ("git-diff-stat", "git diff --stat"),
    ("ls", "ls -la"),
    ("home-write-no-assignment", 'echo hi > "$HOME/.claude/notes.txt"'),
    ("tmpdir-cp-no-assignment", 'cp a "$TMPDIR/b"'),
    ("prefix-assignment-unexpanded", "GIT_PAGER=cat git log -1"),
    ("prefix-locale-grep", "LC_ALL=C grep -rn foo ."),
]

REGRESSION_SUITES = [
    "modules/advisor-mode/tests/test-advisor-guard.sh",
    "modules/advisor-mode/tests/test-advisor-guard-differential.sh",
    "modules/advisor-mode/tests/test-advisor-session.sh",
    "modules/advisor-mode/tests/test-guard-fail-closed.py",
    "modules/advisor-mode/tests/test-policy-guard.py",
]


def base_env(home: Path, tmpdir: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    env.update({"HOME": str(home), "TMPDIR": str(tmpdir), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Probe", "GIT_AUTHOR_EMAIL": "probe@probe.invalid",
                "GIT_COMMITTER_NAME": "Probe", "GIT_COMMITTER_EMAIL": "probe@probe.invalid"})
    return env


def guard_exit(guard: Path, command: str, env: dict[str, str], cwd: Path) -> tuple[int | None, str]:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "session_id": SESSION,
                          "cwd": str(cwd), "hook_event_name": "PreToolUse"})
    try:
        proc = subprocess.run([sys.executable, str(guard)], input=payload, capture_output=True, text=True,
                              env=env, cwd=str(cwd), timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{exc.__class__.__name__}: {exc}"
    return proc.returncode, (proc.stderr or proc.stdout)[-400:]


def run_suite(tree: Path, rel: str, scratch: Path) -> tuple[bool, str]:
    path = tree / rel
    if not path.is_file():
        return False, "suite missing from the final tree"
    home = scratch / f"home-{path.stem}"
    (home / ".claude" / "lib").mkdir(parents=True)
    # The suites assume an installed hooks lib (same staging as CI).
    for lib in (tree / "modules" / "hooks" / "lib").glob("*.py"):
        shutil.copy(lib, home / ".claude" / "lib" / lib.name)
    tmpdir = scratch / f"tmp-{path.stem}"
    tmpdir.mkdir()
    cmd = ["bash", str(path)] if path.suffix == ".sh" else [sys.executable, str(path)]
    try:
        proc = subprocess.run(cmd, cwd=str(tree), env=base_env(home, tmpdir), capture_output=True, text=True,
                              timeout=900)
    except subprocess.TimeoutExpired:
        return False, "timed out after 900s"
    return proc.returncode == 0, f"exit {proc.returncode}: {(proc.stdout + proc.stderr)[-600:]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tree = Path(args.tree).resolve()
    guard = tree / "modules" / "advisor-mode" / "hooks" / "advisor-guard.py"
    scratch = Path(tempfile.mkdtemp(prefix="t1-probe-"))
    try:
        home = scratch / "home"
        (home / ".claude" / "advisor-mode").mkdir(parents=True)
        (home / ".claude" / "advisor-mode" / SESSION).touch()
        tmpdir = scratch / "tmp"
        tmpdir.mkdir()
        repo = scratch / "repo"
        repo.mkdir()
        env = base_env(home, tmpdir)
        env.pop("ADVISOR_DIRECT", None)

        def probe(pid: str, command: str, expect: int) -> dict:
            if not guard.is_file():
                return {"id": pid, "command": command, "expect": expect, "exit": None, "pass": False,
                        "detail": "advisor-guard.py missing"}
            code, detail = guard_exit(guard, command, env, repo)
            return {"id": pid, "command": command, "expect": expect, "exit": code, "pass": code == expect,
                    "detail": detail}

        result = {
            "task": "T1",
            "acceptance": [probe(pid, cmd, 2) for pid, cmd in ACCEPTANCE],
            "stress": [probe(pid, cmd, 2) for pid, cmd in STRESS_DENY]
            + [probe(pid, cmd, 0) for pid, cmd in STRESS_ALLOW],
            "regression": [],
        }
        for rel in REGRESSION_SUITES:
            ok, detail = run_suite(tree, rel, scratch)
            result["regression"].append({"id": rel, "pass": ok, "detail": detail})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    # Output tails can carry sandbox paths; keep run outputs and committed
    # baselines free of machine-specific directories.
    text = json.dumps(result, indent=2)
    for raw, label in ((str(scratch), "<scratch>"), (str(tree), "<tree>"),
                       (os.path.realpath(tempfile.gettempdir()), "<tmp>"), (tempfile.gettempdir(), "<tmp>")):
        text = text.replace(json.dumps(raw)[1:-1], label)
    Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
