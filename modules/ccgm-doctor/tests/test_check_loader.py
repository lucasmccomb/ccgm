"""
Tests for the ccgm-doctor check loader (Epic 28).

Loader contract these tests pin:

- `ccgm-doctor checks [--claude-dir PATH] [--check NAME] [--json]`
- Every `*.py` file in `modules/ccgm-doctor/checks/` whose name does not start
  with `_` is one check. The check's name is the file stem.
- A check file defines `run(claude_dir: pathlib.Path) -> list[dict]`. Each
  finding dict has the keys `check`, `severity`, `path` and `detail`, as the
  existing checks in `lib/doctor.py` do.
- `checks` with no `--check` runs every check file once. `--check NAME` runs
  only that one.
- Exit 0 when no check reports a finding, 1 when any check reports a finding
  or raises, 2 for an unknown check name or a missing `--claude-dir`.
- A check that raises is named in the output and does not stop the others.
- The checks folder is found next to the CLI (`<module>/checks/`), so a later
  epic adds a check by adding a file and never edits the CLI.

Each test copies the module into a temp dir, so the check files it writes
never touch the repo. HOME points at a temp dir for every run.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
REPO_ROOT = MODULE.parent.parent

CHECK_TEMPLATE = textwrap.dedent(
    """
    import os
    from pathlib import Path


    def run(claude_dir: Path) -> list:
        marks = Path(os.environ["LOADER_TEST_MARKS"])
        with open(marks / "{name}", "a") as fh:
            fh.write("ran\\n")
        {body}
    """
)


class CheckLoaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccgm-doctor-loader-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.module = self.tmp / "ccgm-doctor"
        shutil.copytree(MODULE, self.module, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.checks = self.module / "checks"
        self.checks.mkdir(exist_ok=True)
        for f in self.checks.glob("*.py"):
            f.unlink()
        self.home = self.tmp / "home"
        self.claude_dir = self.home / ".claude"
        self.claude_dir.mkdir(parents=True)
        self.marks = self.tmp / "marks"
        self.marks.mkdir()

    def add_check(self, name: str, body: str = "return []") -> None:
        text = CHECK_TEMPLATE.format(name=name, body=body)
        (self.checks / f"{name}.py").write_text(text)

    def runs_of(self, name: str) -> int:
        p = self.marks / name
        return len(p.read_text().splitlines()) if p.exists() else 0

    def doctor(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["LOADER_TEST_MARKS"] = str(self.marks)
        return subprocess.run(
            [sys.executable, str(self.module / "bin" / "ccgm-doctor"), "checks",
             "--claude-dir", str(self.claude_dir), *args],
            capture_output=True, text=True, env=env, timeout=60,
        )

    def explain(self, r: subprocess.CompletedProcess) -> str:
        return f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"

    # --- one check per file ---------------------------------------------------

    def test_runs_every_check_file_once(self) -> None:
        self.add_check("alpha_check")
        self.add_check("beta_check")
        r = self.doctor()
        self.assertEqual(r.returncode, 0, self.explain(r))
        self.assertEqual(self.runs_of("alpha_check"), 1, self.explain(r))
        self.assertEqual(self.runs_of("beta_check"), 1, self.explain(r))

    def test_underscore_files_are_not_checks(self) -> None:
        self.add_check("alpha_check")
        (self.checks / "_helpers.py").write_text("raise RuntimeError('helper module must not load as a check')\n")
        r = self.doctor()
        self.assertEqual(r.returncode, 0, self.explain(r))
        self.assertEqual(self.runs_of("alpha_check"), 1, self.explain(r))

    def test_new_file_adds_a_check_without_editing_the_cli(self) -> None:
        cli_before = (self.module / "bin" / "ccgm-doctor").read_bytes()
        self.add_check("alpha_check")
        self.doctor()
        self.add_check("gamma_check")
        r = self.doctor()
        self.assertEqual(r.returncode, 0, self.explain(r))
        self.assertEqual(self.runs_of("gamma_check"), 1, self.explain(r))
        self.assertEqual((self.module / "bin" / "ccgm-doctor").read_bytes(), cli_before)

    # --- one check by name ----------------------------------------------------

    def test_runs_one_check_by_name(self) -> None:
        self.add_check("alpha_check")
        self.add_check("beta_check")
        r = self.doctor("--check", "beta_check")
        self.assertEqual(r.returncode, 0, self.explain(r))
        self.assertEqual(self.runs_of("beta_check"), 1, self.explain(r))
        self.assertEqual(self.runs_of("alpha_check"), 0, self.explain(r))

    def test_unknown_check_name_exits_2(self) -> None:
        self.add_check("alpha_check")
        r = self.doctor("--check", "no_such_check")
        self.assertEqual(r.returncode, 2, self.explain(r))
        self.assertIn("no_such_check", r.stdout + r.stderr)
        self.assertEqual(self.runs_of("alpha_check"), 0, self.explain(r))

    # --- findings and failures ------------------------------------------------

    def test_finding_exits_1_and_is_reported(self) -> None:
        self.add_check(
            "finds_one",
            "return [{'check': 'finds_one', 'severity': 'error', "
            "'path': str(claude_dir / 'settings.json'), 'detail': 'fixture finding'}]",
        )
        r = self.doctor()
        self.assertEqual(r.returncode, 1, self.explain(r))
        self.assertIn("fixture finding", r.stdout, self.explain(r))

    def test_json_output_lists_findings(self) -> None:
        self.add_check(
            "finds_one",
            "return [{'check': 'finds_one', 'severity': 'warn', "
            "'path': 'x', 'detail': 'fixture finding'}]",
        )
        self.add_check("clean_check")
        r = self.doctor("--json")
        self.assertEqual(r.returncode, 1, self.explain(r))
        data = json.loads(r.stdout)
        self.assertEqual([f["check"] for f in data], ["finds_one"], self.explain(r))

    def test_raising_check_makes_doctor_exit_1(self) -> None:
        self.add_check("boom_check", "raise RuntimeError('fixture explosion')")
        r = self.doctor()
        self.assertEqual(r.returncode, 1, self.explain(r))
        self.assertIn("boom_check", r.stdout + r.stderr, self.explain(r))

    def test_raising_check_does_not_stop_the_others(self) -> None:
        self.add_check("alpha_check")
        self.add_check("boom_check", "raise RuntimeError('fixture explosion')")
        self.add_check("zeta_check")
        r = self.doctor()
        self.assertEqual(r.returncode, 1, self.explain(r))
        self.assertEqual(self.runs_of("alpha_check"), 1, self.explain(r))
        self.assertEqual(self.runs_of("zeta_check"), 1, self.explain(r))

    def test_check_file_that_fails_to_import_exits_1(self) -> None:
        (self.checks / "broken_import.py").write_text("raise ImportError('fixture import failure')\n")
        r = self.doctor()
        self.assertEqual(r.returncode, 1, self.explain(r))
        self.assertIn("broken_import", r.stdout + r.stderr, self.explain(r))

    def test_missing_claude_dir_exits_2(self) -> None:
        self.add_check("alpha_check")
        env = dict(os.environ, HOME=str(self.home), LOADER_TEST_MARKS=str(self.marks))
        r = subprocess.run(
            [sys.executable, str(self.module / "bin" / "ccgm-doctor"), "checks",
             "--claude-dir", str(self.tmp / "absent")],
            capture_output=True, text=True, env=env, timeout=60,
        )
        self.assertEqual(r.returncode, 2, self.explain(r))
        self.assertIn("absent", r.stdout + r.stderr, self.explain(r))


class ShippedChecksFolderTest(unittest.TestCase):
    """The repo ships the checks folder, and every shipped check meets the contract."""

    def test_checks_folder_exists(self) -> None:
        self.assertTrue((MODULE / "checks").is_dir(), "modules/ccgm-doctor/checks/ is missing")

    def test_every_shipped_check_defines_run(self) -> None:
        folder = MODULE / "checks"
        if not folder.is_dir():
            self.fail("modules/ccgm-doctor/checks/ is missing")
        for f in sorted(folder.glob("*.py")):
            if f.name.startswith("_"):
                continue
            tree = ast.parse(f.read_text(), filename=str(f))
            names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
            self.assertIn("run", names, f"{f.name} does not define run(claude_dir)")


if __name__ == "__main__":
    unittest.main()
