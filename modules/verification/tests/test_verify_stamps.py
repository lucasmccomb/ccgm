#!/usr/bin/env python3
"""Tests for bin/ccgm-verify-stamps on a fixture repository."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "bin", "ccgm-verify-stamps")
)


class VerifyStamps(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self._tmp.name)
        self.home = os.path.join(self.root, "home")
        os.makedirs(os.path.join(self.home, ".claude", "verification-gate"))
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.commit("#1: no trailer")
        self.commit("#2: stamped none", "Verified: none")
        self.commit("#3: stamped tests", "Verified: tests")
        self.commit("#4: stamped combo", "Verified: verify,review")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args, env=None):
        subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, env=env)

    def commit(self, subject, trailer=None, date=None):
        msg = subject if not trailer else f"{subject}\n\n{trailer}"
        env = dict(os.environ)
        if date:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
        self.git("commit", "-q", "--allow-empty", "-m", msg, env=env)

    def log(self, *records):
        with open(os.path.join(self.home, ".claude", "verification-gate", "log.jsonl"), "w") as fh:
            for r in records:
                fh.write(json.dumps(r) + "\n")

    def run_script(self, *args):
        env = dict(os.environ, HOME=self.home)
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                              text=True, env=env, cwd=self.repo)

    def test_lists_none_and_missing_only(self):
        out = self.run_script().stdout
        self.assertIn("#1: no trailer", out)
        self.assertIn("missing", out)
        self.assertIn("#2: stamped none", out)
        self.assertNotIn("#3", out)
        self.assertNotIn("#4", out)
        self.assertIn("none or no trailer in", out.splitlines()[0])
        self.assertTrue(out.splitlines()[0].endswith(": 2"))

    def test_repo_flag_from_another_directory(self):
        env = dict(os.environ, HOME=self.home)
        proc = subprocess.run([sys.executable, SCRIPT, "--repo", self.repo],
                              capture_output=True, text=True, env=env, cwd=self.root)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("#2: stamped none", proc.stdout)

    def test_since_filters_commits(self):
        # History is date-ordered: the old commit must come first.
        self.repo = os.path.join(self.root, "dated")
        os.makedirs(self.repo)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.commit("#5: old none", "Verified: none", date="2020-01-01T00:00:00")
        self.commit("#6: new none", "Verified: none")
        out = self.run_script("--since", "2021-01-01").stdout
        self.assertNotIn("#5", out)
        self.assertIn("#6", out)
        self.assertIn("#5", self.run_script().stdout)

    def test_log_summary_counts_would_block(self):
        other = os.path.join(self.root, "other")
        self.log(
            {"time": "2026-12-01T10:00:00+0000", "repo": self.repo, "stamp": "none", "would_block": True},
            {"time": "2026-12-02T10:00:00+0000", "repo": self.repo, "stamp": "tests", "would_block": False},
            {"time": "2026-12-03T10:00:00+0000", "repo": other, "stamp": "none", "would_block": True,
             "blocked": True},
        )
        out = self.run_script().stdout
        self.assertIn("3 commits logged, 2 would be blocked (1 blocked, 0 escaped", out)
        scoped = self.run_script("--repo", self.repo).stdout
        self.assertIn("2 commits logged, 1 would be blocked", scoped)
        since = self.run_script("--since", "2026-12-02").stdout
        self.assertIn("2 commits logged, 1 would be blocked", since)

    def test_missing_log_and_bad_lines(self):
        self.assertIn("0 commits logged, 0 would be blocked", self.run_script().stdout)
        path = os.path.join(self.home, ".claude", "verification-gate", "log.jsonl")
        with open(path, "w") as fh:
            fh.write("garbage\n")
        self.assertIn("0 commits logged", self.run_script().stdout)

    def test_not_a_repo_exits_2(self):
        env = dict(os.environ, HOME=self.home)
        proc = subprocess.run([sys.executable, SCRIPT, "--repo", self.root],
                              capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
