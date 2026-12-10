#!/usr/bin/env python3
"""branch-guard inline override tests (Epic 1, issue #1217).

`ALLOW_MAIN_COMMIT=1` lifts the default-branch block only as a leading
assignment of the same command segment. A substring, a quoted argument, a
different variable name, or an assignment in another segment does not count.
The denial message names one branch format: {issue#}-{short-desc}.

Rows run branch-guard.py as a subprocess against git fixture repos in temp
dirs, with a temp HOME from tests/lib/temp_home and a scrubbed environment.

Run: python3 -m unittest modules/branch-guard/tests/test_inline_override.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[3]
GUARD = WORKTREE / "modules" / "branch-guard" / "hooks" / "branch-guard.py"

sys.path.insert(0, str(WORKTREE / "tests" / "lib"))
import temp_home  # noqa: E402

BRANCH_FORMAT = "{issue#}-{short-desc}"
_STATE: dict = {}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True, env=_STATE["env"])


def _make_repo(root: Path, name: str, branch: str) -> Path:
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
    if branch != "main":
        _git(work, "checkout", "-q", "-b", branch)
    return work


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
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("ALLOW_", "CCGM_", "GIT_", "CLAUDE"))
        and k not in ("PYTHONPATH", "PYTHONHOME")
    }
    env.update(HOME=str(home), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
               GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    root = Path(tempfile.mkdtemp(prefix="ccgm-guard-repos.")).resolve()
    _STATE.update(scratch=scratch, home=home, root=root, env=env)
    _STATE["main"] = _make_repo(root, "r-main", "main")
    _STATE["feat"] = _make_repo(root, "r-feat", "1217-demo")


def tearDownModule() -> None:
    for key in ("root", "home", "scratch"):
        shutil.rmtree(_STATE[key], ignore_errors=True)


def run_guard(tool: str, tool_input: dict, repo: Path) -> subprocess.CompletedProcess:
    payload = json.dumps({
        "session_id": "inline-override-test",
        "tool_name": tool,
        "tool_input": tool_input,
        "permission_mode": "default",
        "cwd": str(repo),
    })
    return subprocess.run(
        [sys.executable, str(GUARD)], input=payload, cwd=str(repo),
        capture_output=True, text=True, env=_STATE["env"], timeout=60,
    )


def guard_bash(cmd: str, repo_key: str = "main") -> subprocess.CompletedProcess:
    return run_guard("Bash", {"command": cmd}, _STATE[repo_key])


# (command, allowed). Every row runs on a repo checked out on `main`.
ROWS = [
    # Leading assignment of the same segment: allowed.
    ("ALLOW_MAIN_COMMIT=1 git commit -m x", True),
    ("ALLOW_MAIN_COMMIT=1 git add .", True),
    ("FOO=bar ALLOW_MAIN_COMMIT=1 git commit -m x", True),
    ("ALLOW_MAIN_COMMIT=1 FOO=bar git commit -m x", True),
    ("ALLOW_MAIN_COMMIT=1 git -C . commit -m x", True),
    ("ALLOW_MAIN_COMMIT=1 git add . && ALLOW_MAIN_COMMIT=1 git commit -m x", True),
    ("echo hi && ALLOW_MAIN_COMMIT=1 git commit -m x", True),
    ("ALLOW_MAIN_COMMIT=1 git status && ALLOW_MAIN_COMMIT=1 git commit -m x", True),
    ("(ALLOW_MAIN_COMMIT=1 git commit -m x)", True),
    ("true || ALLOW_MAIN_COMMIT=1 git add .", True),
    # Nothing to guard: no mutating git command in any segment.
    ("echo ALLOW_MAIN_COMMIT=1", True),
    ("ALLOW_MAIN_COMMIT=1 git status", True),
    ("git status && git log --oneline", True),
    # Substring, argument, comment: denied.
    ("git commit -m ALLOW_MAIN_COMMIT=1", False),
    ('git commit -m "ALLOW_MAIN_COMMIT=1"', False),
    ("git commit -m x ALLOW_MAIN_COMMIT=1", False),
    ("git add . # ALLOW_MAIN_COMMIT=1", False),
    ("git commit -m x --author=ALLOW_MAIN_COMMIT=1", False),
    # Different variable name that contains it: denied.
    ("XALLOW_MAIN_COMMIT=1 git commit -m x", False),
    ("NOT_ALLOW_MAIN_COMMIT=1 git commit -m x", False),
    ("ALLOW_MAIN_COMMIT_ALWAYS=1 git commit -m x", False),
    # Wrong value: denied.
    ("ALLOW_MAIN_COMMIT=0 git commit -m x", False),
    ("ALLOW_MAIN_COMMIT= git commit -m x", False),
    ("ALLOW_MAIN_COMMIT=10 git commit -m x", False),
    # Assignment lives in another segment: denied.
    ('echo ALLOW_MAIN_COMMIT=1 && git commit -m "x"', False),
    ("echo ALLOW_MAIN_COMMIT=1; git add .", False),
    ("echo ALLOW_MAIN_COMMIT=1 | git add .", False),
    ("echo ALLOW_MAIN_COMMIT=1\ngit commit -m x", False),
    ("ALLOW_MAIN_COMMIT=1 git status && git commit -m x", False),
    ("ALLOW_MAIN_COMMIT=1 git add . && git commit -m x", False),
    ("git add . && ALLOW_MAIN_COMMIT=1 git commit -m x", False),
    ("ALLOW_MAIN_COMMIT=1 echo hi; git commit -m x", False),
    ("export ALLOW_MAIN_COMMIT=1 && git commit -m x", False),
    ("export ALLOW_MAIN_COMMIT=1; git add .", False),
    ("(echo ALLOW_MAIN_COMMIT=1; git commit -m x)", False),
    ("(ALLOW_MAIN_COMMIT=1 git status) && git commit -m x", False),
    ("echo $(ALLOW_MAIN_COMMIT=1 git status) && git commit -m x", False),
    # Plain denials stay denied, in every segment position.
    ("git commit -m x", False),
    ("git add .", False),
    ("echo hi && git add .", False),
    ("(git commit -m x)", False),
    ("echo $(git add .)", False),
]


class TestHarness(unittest.TestCase):
    def test_hook_and_home_are_inside_isolation(self):
        self.assertTrue(GUARD.resolve().is_relative_to(WORKTREE.resolve()), GUARD)
        self.assertNotEqual(_STATE["home"].resolve(), temp_home.real_home())
        self.assertEqual(_STATE["env"]["HOME"], str(_STATE["home"]))
        self.assertFalse(any(k.startswith("ALLOW_") for k in _STATE["env"]))

    def test_fixture_is_on_main(self):
        out = subprocess.run(["git", "-C", str(_STATE["main"]), "branch", "--show-current"],
                             capture_output=True, text=True, env=_STATE["env"]).stdout.strip()
        self.assertEqual(out, "main")

    def test_table_has_both_outcomes(self):
        self.assertTrue(any(ok for _, ok in ROWS))
        self.assertTrue(any(not ok for _, ok in ROWS))


class TestInlineOverride(unittest.TestCase):
    def test_rows(self):
        for cmd, allowed in ROWS:
            with self.subTest(cmd=cmd, allowed=allowed):
                proc = guard_bash(cmd)
                want = 0 if allowed else 2
                self.assertEqual(
                    proc.returncode, want,
                    f"{cmd!r}: exit {proc.returncode}, want {want} "
                    f"({'allowed' if allowed else 'denied'})\n{proc.stderr[:400]}",
                )

    def test_feature_branch_never_needs_the_override(self):
        for cmd in ("git add .", "echo hi && git commit -m x", "(git add .)"):
            with self.subTest(cmd=cmd):
                self.assertEqual(guard_bash(cmd, "feat").returncode, 0)

    def test_process_environment_still_lifts_the_block(self):
        env = dict(_STATE["env"], ALLOW_MAIN_COMMIT="1")
        proc = subprocess.run(
            [sys.executable, str(GUARD)], cwd=str(_STATE["main"]), env=env,
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "git add ."},
                              "cwd": str(_STATE["main"])}),
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestDenialMessage(unittest.TestCase):
    def _assert_message(self, proc):
        self.assertEqual(proc.returncode, 2, proc.stderr)
        err = proc.stderr
        self.assertIn("BRANCH GUARD", err)
        self.assertIn(BRANCH_FORMAT, err)
        # One format only: the old <type>/<short-desc> scheme is gone.
        self.assertNotIn("<type>", err)
        self.assertNotIn("feature | fix", err)
        self.assertNotIn("feature/", err)
        # The message still names the escape hatch and a runnable checkout.
        self.assertIn("ALLOW_MAIN_COMMIT=1", err)
        self.assertIn("git checkout -b", err)
        self.assertIn("origin/main", err)

    def test_bash_denial_names_issue_branch_format(self):
        self._assert_message(guard_bash("git add ."))

    def test_chained_denial_names_issue_branch_format(self):
        self._assert_message(guard_bash('echo ALLOW_MAIN_COMMIT=1 && git commit -m "x"'))

    def test_file_tool_denial_names_issue_branch_format(self):
        target = str(_STATE["main"] / "new.txt")
        self._assert_message(run_guard("Write", {"file_path": target, "content": "x"}, _STATE["main"]))


if __name__ == "__main__":
    unittest.main()
