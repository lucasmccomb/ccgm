"""`ccgm-verify-criteria baseline` keeps the behavior of ccgm-verify-baseline.

Cases are ported from modules/verification/tests/test-verify-baseline.sh. A
parity test also runs the old CLI beside the new verb while it still exists.
"""
import json
import os
import subprocess
import sys
import unittest

from helpers import KitCase, CRITERIA, OLD_BASELINE


class BaselineTests(KitCase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "bl-repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")

    def bl(self, *args, cwd=None):
        return self.criteria("baseline", *args, cwd=cwd)

    def baseline_file(self):
        return self.repo / ".git" / "ccgm-verify-baseline.json"

    def stored(self):
        return json.loads(self.baseline_file().read_text())["checks"]

    def test_new_failure_exits_1(self):
        self.assertEqual(self.bl("--write-baseline", "--check", "a=exit 0").rc, 0)
        self.assertTrue(self.baseline_file().is_file())
        r = self.bl("--check", "a=exit 1")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("NEW", r.text)

    def test_pre_existing_failure_exits_0(self):
        self.assertEqual(self.bl("--write-baseline", "--check", "a=exit 1").rc, 0)
        r = self.bl("--check", "a=exit 1")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("PRE-EXISTING", r.text)

    def test_fixed_check_exits_0(self):
        self.bl("--write-baseline", "--check", "a=exit 1")
        r = self.bl("--check", "a=exit 0")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("FIXED", r.text)

    def test_missing_baseline_exits_2_and_names_the_fix(self):
        r = self.bl("--check", "a=exit 0")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("--write-baseline", r.text)

    def test_no_checks_exits_2(self):
        r = self.bl("--write-baseline")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("no checks", r.text)

    def test_outside_a_git_repo_exits_2(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(self.bl("--write-baseline", "--check", "a=exit 0", cwd=plain).rc, 2)

    def test_extra_failing_test_id_is_new(self):
        (self.repo / "f1.sh").write_text('echo "FAILED tests/x.py::t1 - boom"\nexit 1\n')
        (self.repo / "f2.sh").write_text(
            'echo "FAILED tests/x.py::t1 - boom"\necho "FAILED tests/x.py::t2 - bang"\nexit 1\n')
        (self.repo / "f3.sh").write_text('echo "FAILED tests/x.py::t9 - zzz"\nexit 1\n')
        self.bl("--write-baseline", "--check", "t=sh f1.sh")
        r = self.bl("--check", "t=sh f2.sh", "--json")
        self.assertEqual(r.rc, 1, r.text)
        self.assertEqual(r.json()["new"], ["t: tests/x.py::t2"])
        self.assertEqual(self.bl("--check", "t=sh f1.sh").rc, 0)
        r = self.bl("--check", "t=sh f3.sh")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("t1", r.text)  # old id listed as fixed

    def test_failing_both_times_without_ids_is_pre_existing(self):
        self.bl("--write-baseline", "--check", "a=echo oops; exit 1")
        self.assertEqual(self.bl("--check", "a=echo different oops; exit 3").rc, 0)

    def test_json_shape(self):
        self.bl("--write-baseline", "--check", "a=exit 0")
        r = self.bl("--check", "a=exit 0", "--json")
        self.assertEqual(r.rc, 0, r.text)
        d = r.json()
        self.assertEqual(d["status"], "pass")
        self.assertEqual(d["new"], [])
        self.assertEqual(sorted(d), ["fixed", "new", "pre_existing", "status"])

    def test_duration_noise_is_not_a_new_failure(self):
        self.bl("--write-baseline", "--check", 't=echo "FAIL: slow one (10ms)"; exit 1')
        self.assertEqual(self.bl("--check", 't=echo "FAIL: slow one (950ms)"; exit 1').rc, 0)

    def test_id_extraction_per_runner_format(self):
        cases = [
            (' FAIL  src/a.test.ts > suite > does thing (12ms)', 'src/a.test.ts > suite > does thing'),
            ('FAIL src/b.test.ts (1.2 s)', 'src/b.test.ts'),
            ('  ✗ handles empty input [3ms]', 'handles empty input'),
            ('  × handles nulls 4ms', 'handles nulls'),
            ('FAILED tests/x.py::test_a - AssertionError: no', 'tests/x.py::test_a'),
            ('not ok 3 widget renders', 'widget renders'),
            ('FAIL: generic thing', 'generic thing'),
            ('\x1b[31mFAILED tests/y.py::test_b\x1b[0m', 'tests/y.py::test_b'),
            ('2026-10-04T12:00:01Z FAIL: timed thing (0.5s)', 'timed thing'),
        ]
        for text, want in cases:
            with self.subTest(want):
                (self.repo / "out.txt").write_text(text + "\n")
                self.assertEqual(
                    self.bl("--write-baseline", "--check", "t=cat out.txt; exit 1").rc, 0)
                self.assertIn(want, self.stored()["t"]["failures"])

    def test_package_json_autodetect_order(self):
        (self.repo / "package.json").write_text(json.dumps({"scripts": {
            "build": "exit 0", "test": "exit 1", "lint": "exit 0",
            "typecheck": "exit 0", "test:run": "exit 0"}}))
        r = self.bl("--write-baseline")
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(list(self.stored()), ["lint", "typecheck", "test:run", "build"])

    def test_ccgm_verify_json_fallback(self):
        (self.repo / ".ccgm-verify.json").write_text(json.dumps({"alpha": "exit 0", "beta": "exit 1"}))
        self.assertEqual(self.bl("--write-baseline").rc, 0)
        r = self.bl()
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("beta", r.text)

    def test_check_flag_beats_package_json(self):
        (self.repo / "package.json").write_text(json.dumps({"scripts": {"lint": "exit 1"}}))
        self.bl("--write-baseline", "--check", "only=exit 0")
        self.assertEqual(list(self.stored()), ["only"])


@unittest.skipUnless(OLD_BASELINE.is_file(), "old ccgm-verify-baseline already removed")
class ParityWithOldCliTests(KitCase):
    SCENARIOS = [
        (["--check", "a=exit 0"], ["--check", "a=exit 1"]),
        (["--check", "a=exit 1"], ["--check", "a=exit 1"]),
        (["--check", "a=exit 1"], ["--check", "a=exit 0"]),
        (["--check", "a=echo hi; exit 1", "--check", "b=exit 0"],
         ["--check", "a=echo hi; exit 1", "--check", "b=exit 2"]),
    ]

    def make(self, name):
        repo = self.tmp / name
        repo.mkdir()
        self._run(["git", "init", "-q", "-b", "main"], repo)
        return repo

    def test_same_exit_codes_and_json(self):
        for i, (write, gate) in enumerate(self.SCENARIOS):
            with self.subTest(i):
                outs = []
                for label, argv in (("old", [sys.executable, str(OLD_BASELINE)]),
                                    ("new", [sys.executable, str(CRITERIA), "baseline"])):
                    repo = self.make(f"{label}{i}")
                    w = self._run(argv + ["--write-baseline"] + write, repo)
                    g = self._run(argv + gate + ["--json"], repo)
                    outs.append((w.rc, g.rc, g.json()))
                self.assertEqual(outs[0], outs[1])


if __name__ == "__main__":
    unittest.main()
