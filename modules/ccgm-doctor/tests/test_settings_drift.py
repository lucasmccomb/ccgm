"""
Tests for the settings-drift check of ccgm-doctor (Epic 2, #1219).

The check lives in modules/ccgm-doctor/checks/settings_drift.py and runs
through the loader from Epic 28:

    ccgm-doctor checks --check settings_drift --claude-dir PATH [--json]

Contract these tests pin:

- A module's declared hooks are the (event, matcher, script) entries in
  `<ccgmRoot>/modules/<m>/settings.partial.json` for each module the install
  manifest (`<claude-dir>/.ccgm-manifest.json`, keys `ccgmRoot` and `modules`)
  lists. A module the manifest does not list declares nothing.
- A declared hook with no live registration is one finding.
- A live hook is CCGM's when its script sits under `$HOME/.claude/hooks` and
  that file resolves into the CCGM root, or the manifest `files` list names
  it. A CCGM hook no installed module declares is one finding.
- A hook CCGM did not write (a regular file the manifest does not list, a
  path outside ~/.claude/hooks) is never a finding.
- The same script registered twice for one event and matcher is one finding.
- Exit 0 and no findings when live settings and declarations agree; exit 1
  on any finding.

Each test builds a CCGM root and a home under a temp dir. HOME points at the
temp dir for every run.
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

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
CLI = MODULE / "bin" / "ccgm-doctor"


def entry(script: str, prefix: str = "python3 ") -> dict:
    return {"type": "command", "command": f"{prefix}$HOME/.claude/hooks/{script}", "timeout": 5000}


class SettingsDriftTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccgm-drift-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "ccgm"
        self.home = self.tmp / "home"
        self.claude = self.home / ".claude"
        (self.claude / "hooks").mkdir(parents=True)
        self.root.mkdir()
        self.modules: list[str] = []
        self.files: list[str] = []

    # -- builders ---------------------------------------------------------

    def add_module(self, name: str, scripts: list[str], event: str = "PreToolUse",
                   matcher: str = "Bash", installed: bool = True, link: bool = True) -> None:
        """Declare a module with hooks; install its scripts as live symlinks."""
        mod = self.root / "modules" / name
        (mod / "hooks").mkdir(parents=True)
        (mod / "module.json").write_text(json.dumps({"name": name, "files": {}}))
        partial = {"hooks": {event: [{"matcher": matcher, "hooks": [entry(s) for s in scripts]}]}}
        (mod / "settings.partial.json").write_text(json.dumps(partial))
        for s in scripts:
            src = mod / "hooks" / s
            src.write_text("#!/usr/bin/env python3\n")
            if installed:
                live = self.claude / "hooks" / s
                if link:
                    live.symlink_to(src)
                else:
                    shutil.copy(src, live)
                self.files.append(str(live))
        if installed:
            self.modules.append(name)

    def write_install(self, live_hooks: dict) -> None:
        """Write the manifest and the live settings.json."""
        manifest = {"version": "1.0.0", "ccgmRoot": str(self.root), "modules": self.modules,
                    "files": self.files, "mergedFiles": []}
        (self.claude / ".ccgm-manifest.json").write_text(json.dumps(manifest))
        (self.claude / "settings.json").write_text(json.dumps({"hooks": live_hooks}))

    def live(self, *scripts: str, event: str = "PreToolUse", matcher: str = "Bash") -> dict:
        return {event: [{"matcher": matcher, "hooks": [entry(s) for s in scripts]}]}

    def run_check(self) -> tuple[int, list[dict], str]:
        env = {**os.environ, "HOME": str(self.home)}
        proc = subprocess.run(
            [sys.executable, str(CLI), "checks", "--check", "settings_drift",
             "--claude-dir", str(self.claude), "--json"],
            capture_output=True, text=True, env=env, cwd=str(self.tmp), timeout=60,
        )
        findings: list[dict] = []
        if proc.returncode in (0, 1):
            findings = json.loads(proc.stdout)
        return proc.returncode, findings, proc.stdout + proc.stderr

    def assertDrift(self, script: str) -> list[dict]:
        rc, findings, out = self.run_check()
        self.assertEqual(rc, 1, f"expected exit 1, got {rc}: {out}")
        hits = [f for f in findings if script in json.dumps(f)]
        self.assertTrue(hits, f"no finding names {script}: {out}")
        for f in hits:
            self.assertEqual(f.get("check"), "settings_drift")
        return hits

    # -- cases ------------------------------------------------------------

    def test_check_file_exists(self) -> None:
        self.assertTrue((MODULE / "checks" / "settings_drift.py").is_file())

    def test_agreement_exits_zero(self) -> None:
        self.add_module("fx-guard", ["fx-a.py", "fx-b.py"])
        self.write_install(self.live("fx-a.py", "fx-b.py"))
        rc, findings, out = self.run_check()
        self.assertEqual((rc, findings), (0, []), out)

    def test_declared_hook_missing_from_live_settings(self) -> None:
        self.add_module("fx-guard", ["fx-a.py", "fx-b.py"])
        self.write_install(self.live("fx-a.py"))
        self.assertDrift("fx-b.py")
        # the registered one is not blamed
        _, findings, _ = self.run_check()
        self.assertFalse([f for f in findings if "fx-a.py" in json.dumps(f)])

    def test_declared_hook_missing_on_every_event(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        self.write_install({})
        self.assertDrift("fx-a.py")

    def test_live_ccgm_hook_no_module_declares(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        # fx-old.py was installed from the clone once; no module declares it now.
        old = self.root / "modules" / "gone" / "hooks" / "fx-old.py"
        old.parent.mkdir(parents=True)
        old.write_text("#!/usr/bin/env python3\n")
        (self.claude / "hooks" / "fx-old.py").symlink_to(old)
        self.files.append(str(self.claude / "hooks" / "fx-old.py"))
        self.write_install(self.live("fx-a.py", "fx-old.py"))
        self.assertDrift("fx-old.py")

    def test_copy_mode_hook_listed_in_manifest_counts_as_ccgm(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        stale = self.claude / "hooks" / "fx-stale.py"
        stale.write_text("#!/usr/bin/env python3\n")
        self.files.append(str(stale))
        self.write_install(self.live("fx-a.py", "fx-stale.py"))
        self.assertDrift("fx-stale.py")

    def test_foreign_hooks_are_never_listed(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        (self.claude / "hooks" / "mine.py").write_text("#!/usr/bin/env python3\n")
        outside = self.tmp / "elsewhere"
        outside.mkdir()
        (outside / "ext.py").write_text("#!/usr/bin/env python3\n")
        (self.claude / "hooks" / "ext-link.py").symlink_to(outside / "ext.py")
        live = self.live("fx-a.py", "mine.py", "ext-link.py")
        live["Stop"] = [{"matcher": "", "hooks": [
            {"type": "command", "command": "/usr/local/bin/other-tool --flag", "timeout": 5000}]}]
        self.write_install(live)
        rc, findings, out = self.run_check()
        self.assertEqual((rc, findings), (0, []), out)

    def test_module_not_installed_declares_nothing(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        self.add_module("fx-extra", ["fx-x.py"], installed=False)
        self.write_install(self.live("fx-a.py"))
        rc, findings, out = self.run_check()
        self.assertEqual((rc, findings), (0, []), out)

    def test_duplicate_registration_exits_one(self) -> None:
        # Must-fail case from the epic: a seeded duplicate registration.
        self.add_module("fx-guard", ["fx-a.py"])
        live = self.live("fx-a.py")
        live["PreToolUse"].append({"matcher": "Bash", "hooks": [entry("fx-a.py")]})
        self.write_install(live)
        self.assertDrift("fx-a.py")

    def test_duplicate_in_one_group_exits_one(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        self.write_install(self.live("fx-a.py", "fx-a.py"))
        self.assertDrift("fx-a.py")

    def test_duplicate_spelled_two_ways_exits_one(self) -> None:
        # `python3 $HOME/...py` and the bare `$HOME/...py` run the same script.
        self.add_module("fx-guard", ["fx-a.py"])
        live = self.live("fx-a.py")
        live["PreToolUse"][0]["hooks"].append(entry("fx-a.py", prefix=""))
        self.write_install(live)
        self.assertDrift("fx-a.py")

    def test_same_script_on_two_events_is_not_a_duplicate(self) -> None:
        self.add_module("fx-guard", ["fx-a.py"])
        mod_partial = self.root / "modules" / "fx-guard" / "settings.partial.json"
        partial = json.loads(mod_partial.read_text())
        partial["hooks"]["PostToolUse"] = [{"matcher": "Bash", "hooks": [entry("fx-a.py")]}]
        mod_partial.write_text(json.dumps(partial))
        live = self.live("fx-a.py")
        live["PostToolUse"] = [{"matcher": "Bash", "hooks": [entry("fx-a.py")]}]
        self.write_install(live)
        rc, findings, out = self.run_check()
        self.assertEqual((rc, findings), (0, []), out)

    def test_human_output_exits_one_and_names_the_hook(self) -> None:
        self.add_module("fx-guard", ["fx-a.py", "fx-b.py"])
        self.write_install(self.live("fx-a.py"))
        env = {**os.environ, "HOME": str(self.home)}
        proc = subprocess.run(
            [sys.executable, str(CLI), "checks", "--check", "settings_drift",
             "--claude-dir", str(self.claude)],
            capture_output=True, text=True, env=env, cwd=str(self.tmp), timeout=60,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("fx-b.py", proc.stdout)


if __name__ == "__main__":
    unittest.main()
