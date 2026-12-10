"""Tests for the live-testing gate (Epic 4, issue #1265).

Contract these tests pin:

- `hooks/live-testing-gate.py` is a PreToolUse:Bash hook. It denies (exit 2)
  a command on the deny table unless this machine's UUID equals `runner_uuid`
  in `~/.claude/live-testing.json`.
- Deny table: `open -a`, `open` of a `.app` bundle, `xcrun simctl
  launch|boot|io|openurl`, `osascript` with keystroke, click or activate,
  `cliclick`, and `killall` or `pkill` of a GUI app.
- It judges every segment of a chained command (shared splitter). Wrappers
  and absolute paths count like the bare program name. A command the lexer
  cannot read whose raw text mentions a deny-table program is denied.
- No config file: the gate is off and `ccgm-doctor` warns. A config file that
  cannot be read or parsed: every deny-table command is denied.
- The UUID provider is injectable. No test reads the real machine's UUID, and
  every UUID here is fake. HOME points at a temp dir for every subprocess.

Run: python3 -m unittest modules/live-testing-guard/tests/test_gate.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
REPO_ROOT = MODULE.parent.parent
HOOK = MODULE / "hooks" / "live-testing-gate.py"
MACHINE_ID = MODULE / "bin" / "ccgm-machine-id"
DOCTOR_CHECK = REPO_ROOT / "modules" / "ccgm-doctor" / "checks" / "live_testing.py"
DOCTOR_CLI = REPO_ROOT / "modules" / "ccgm-doctor" / "bin" / "ccgm-doctor"

RUNNER = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccgm-live-gate-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.claude = self.home / ".claude"
        self.claude.mkdir(parents=True)
        self.config = self.claude / "live-testing.json"

    def write_config(self, text: str) -> None:
        self.config.write_text(text)


class GateDecisionTest(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.gate = load(HOOK, "live_testing_gate")
        self.write_config(json.dumps({"runner_uuid": RUNNER}))

    def decide(self, command: str, uuid=OTHER):
        def provider():
            if isinstance(uuid, Exception):
                raise uuid
            return uuid

        return self.gate.decide(command, uuid_provider=provider, config_path=self.config)

    def test_open_app_denied_off_runner_allowed_on_runner(self):
        self.assertIsNotNone(self.decide("open -a Safari", OTHER))
        self.assertIsNone(self.decide("open -a Safari", RUNNER))

    def test_runner_uuid_compare_ignores_case_and_dashes(self):
        self.assertIsNone(self.decide("open -a Safari", RUNNER.upper().replace("-", "")))

    def test_ordinary_commands_allowed_on_any_machine(self):
        for command in ("npm test", "git status", "ls -la", "open README.md", "echo hi"):
            for uuid in (OTHER, RUNNER):
                with self.subTest(command=command, uuid=uuid):
                    self.assertIsNone(self.decide(command, uuid))

    def test_deny_table_off_runner(self):
        rows = [
            "open -a Safari",
            "open -a 'Google Chrome' https://example.com",
            "open -na Xcode",
            "open -b com.example.app",
            "open /Applications/Foo.app",
            "open Foo.app/",
            "xcrun simctl launch booted com.example.app",
            "xcrun simctl boot SOME-DEVICE",
            "xcrun --sdk iphonesimulator simctl io booted screenshot x.png",
            "xcrun simctl openurl booted https://example.com",
            "osascript -e 'tell application \"System Events\" to keystroke \"a\"'",
            "osascript -e 'tell application \"X\" to click button 1'",
            "osascript -e 'tell application \"Safari\" to activate'",
            "cliclick c:100,100",
            "killall Safari",
            "killall -9 Finder",
            "pkill -f Simulator",
            "pkill Slack",
            "killall 'Google Chrome'",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, OTHER))
                self.assertIsNone(self.decide(command, RUNNER))

    def test_headless_lookalikes_allowed_off_runner(self):
        rows = [
            "xcrun simctl list devices",
            "xcrun simctl bootstatus booted",
            "osascript -e 'display dialog \"hi\"'",
            "killall node",
            "pkill -f vite",
            "echo 'open -a Safari'",
            "git commit -m 'open -a Safari handling'",
            "grep -rn cliclick docs/",
            "open https://example.com",
            "git log --grep=\"click\"",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, OTHER))

    def test_wrappers_and_absolute_paths_count(self):
        rows = [
            "env FOO=1 open -a Safari",
            "command open -a Safari",
            "exec open -a Safari",
            "nohup open -a Safari",
            "sudo open -a Safari",
            "timeout 5 open -a Safari",
            "/usr/bin/open -a Safari",
            "env /usr/bin/osascript -e 'tell app \"X\" to activate'",
            "sudo -u root /usr/bin/killall Safari",
            "nohup timeout 5 /usr/local/bin/cliclick c:1,1",
            "FOO=1 open -a Safari",
            "'open' -a Safari",
            "op\"en\" -a Safari",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, OTHER))

    def test_every_segment_of_a_chain_is_judged(self):
        rows = [
            "npm test && open -a Safari",
            "npm test; killall Safari",
            "git status | cliclick c:1,1",
            "echo hi || open -a Safari",
            "npm test &\nopen -a Safari",
            "(cd x && open -a Safari)",
            "{ open -a Safari; }",
            "echo $(open -a Safari)",
            "echo `open -a Safari`",
            "if true; then open -a Safari; fi",
            "cat <<EOF\nhi\nEOF\nopen -a Safari",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, OTHER))
                self.assertIsNone(self.decide(command, RUNNER))

    def test_unreadable_command_that_mentions_a_table_program_is_denied(self):
        rows = [
            "bash -c 'open -a Safari'",
            "sh -c \"osascript -e 'tell app \\\"X\\\" to activate'\"",
            "echo hi | xargs open -a",
            "echo 'unterminated && open -a Safari",
            "eval 'cliclick c:1,1'",
            "ssh host killall Safari",
            "echo $((1 + open -a Safari",
            "x=" + "a" * 20000 + "; open -a Safari",
        ]
        for command in rows:
            with self.subTest(command=command[:60]):
                self.assertIsNotNone(self.decide(command, OTHER))

    def test_unreadable_command_without_a_table_program_is_allowed(self):
        for command in ("bash -c 'npm test'", "echo 'unterminated && npm test", "x=" + "a" * 20000 + "; ls"):
            with self.subTest(command=command[:40]):
                self.assertIsNone(self.decide(command, OTHER))

    def test_no_config_file_means_the_gate_is_off(self):
        self.config.unlink()
        calls = []
        result = self.gate.decide(
            "open -a Safari", uuid_provider=lambda: calls.append(1) or OTHER, config_path=self.config
        )
        self.assertIsNone(result)
        self.assertEqual(calls, [], "gate off must not read the machine UUID")

    def test_invalid_json_denies_every_table_command_and_nothing_else(self):
        for text in ("{not json", "", "[]", "null", '{"runner_uuid": 5}', '{"runner_uuid": ""}', "{}"):
            self.write_config(text)
            with self.subTest(config=text):
                for uuid in (OTHER, RUNNER):
                    self.assertIsNotNone(self.decide("open -a Safari", uuid))
                    self.assertIsNotNone(self.decide("killall Safari", uuid))
                    self.assertIsNotNone(self.decide("bash -c 'cliclick c:1,1'", uuid))
                self.assertIsNone(self.decide("npm test", OTHER))
                self.assertIsNone(self.decide("git status", OTHER))

    def test_unreadable_config_denies(self):
        self.config.unlink()
        self.config.mkdir()  # reading a directory raises OSError, not FileNotFoundError
        self.assertIsNotNone(self.decide("open -a Safari", RUNNER))
        self.assertIsNone(self.decide("npm test", RUNNER))

    def test_uuid_that_cannot_be_read_denies(self):
        self.assertIsNotNone(self.decide("open -a Safari", RuntimeError("no ioreg")))
        self.assertIsNotNone(self.decide("open -a Safari", None))
        self.assertIsNone(self.decide("npm test", RuntimeError("no ioreg")))

    def test_denial_names_the_runner_gate(self):
        reason = self.decide("open -a Safari", OTHER)
        self.assertIn("runner", reason)
        self.assertIn("live-testing", reason)


class HookProcessTest(TempDirCase):
    """The real hook as a subprocess, with a temp HOME and no real UUID read."""

    def run_hook(self, command: str, **extra) -> subprocess.CompletedProcess:
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, **extra}
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        return subprocess.run(
            [sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=env
        )

    def test_gate_off_without_config(self):
        proc = self.run_hook("open -a Safari")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_bad_config_denies_with_exit_2_in_every_permission_mode(self):
        self.write_config("{not json")
        for mode in ("default", "bypassPermissions", "acceptEdits"):
            with self.subTest(mode=mode):
                proc = self.run_hook("open -a Safari", permission_mode=mode)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("live-testing.json", proc.stderr)
                self.assertEqual(self.run_hook("npm test", permission_mode=mode).returncode, 0)

    def test_non_bash_tools_and_bad_input_are_ignored(self):
        self.write_config("{not json")
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        for stdin in ("", "not json", json.dumps({"tool_name": "Edit", "tool_input": {"command": "open -a X"}})):
            proc = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, stdin)


class RegistrationTest(unittest.TestCase):
    def test_module_registers_the_hook_once_as_pretooluse_bash(self):
        partial = json.loads((MODULE / "settings.partial.json").read_text())
        groups = partial["hooks"]["PreToolUse"]
        found = [
            (g.get("matcher"), h["command"])
            for g in groups
            for h in g["hooks"]
            if "live-testing-gate.py" in h["command"]
        ]
        self.assertEqual(found, [("Bash", "python3 $HOME/.claude/hooks/live-testing-gate.py")])

    def test_no_other_module_registers_it(self):
        owners = []
        for path in (REPO_ROOT / "modules").glob("*/settings.partial.json"):
            if "live-testing-gate" in path.read_text():
                owners.append(path.parent.name)
        self.assertEqual(owners, ["live-testing-guard"])

    def test_module_json_installs_hook_cli_and_partial(self):
        meta = json.loads((MODULE / "module.json").read_text())
        files = meta["files"]
        self.assertEqual(files["hooks/live-testing-gate.py"]["target"], "hooks/live-testing-gate.py")
        self.assertEqual(files["bin/ccgm-machine-id"]["target"], "bin/ccgm-machine-id")
        self.assertEqual(files["settings.partial.json"]["target"], "settings.json")
        self.assertTrue(files["settings.partial.json"]["merge"])
        self.assertIn("hooks", meta["dependencies"])
        self.assertIn("settings", meta["dependencies"])


class MachineIdTest(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.cli = load(MACHINE_ID, "ccgm_machine_id")

    def test_reads_the_ioreg_uuid_on_macos(self):
        out = f'  | {{\n    "IOPlatformUUID" = "{RUNNER.upper()}"\n    "IOPlatformSerialNumber" = "X"\n  }}\n'
        calls = []

        def run(argv):
            calls.append(argv)
            return out

        self.assertEqual(self.cli.read_uuid("darwin", run=run, read_text=lambda p: ""), RUNNER.upper())
        self.assertEqual(calls[0][0], "ioreg")

    def test_reads_etc_machine_id_on_linux(self):
        seen = []

        def read_text(path):
            seen.append(path)
            return "0123456789abcdef0123456789abcdef\n"

        self.assertEqual(
            self.cli.read_uuid("linux", run=lambda argv: "", read_text=read_text), "0123456789abcdef0123456789abcdef"
        )
        self.assertEqual(seen, ["/etc/machine-id"])

    def test_unreadable_source_raises(self):
        with self.assertRaises(self.cli.MachineIdError):
            self.cli.read_uuid("darwin", run=lambda argv: "no uuid here", read_text=lambda p: "")
        with self.assertRaises(self.cli.MachineIdError):
            self.cli.read_uuid("win32", run=lambda argv: "", read_text=lambda p: "")

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        return subprocess.run([sys.executable, str(MACHINE_ID), *args], capture_output=True, text=True, env=env)

    def test_write_runner_writes_the_config_with_owner_only_mode(self):
        proc = self.run_cli("--write-runner", RUNNER)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(self.config.read_text()), {"runner_uuid": RUNNER})
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)

    def test_write_runner_rejects_a_bad_uuid_and_writes_nothing(self):
        for bad in ("", "not-a-uuid", "../../etc/passwd"):
            with self.subTest(value=bad):
                proc = self.run_cli("--write-runner", bad)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(self.config.exists())
        self.assertEqual(self.run_cli("--write-runner").returncode, 2)


class DoctorCheckTest(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.check = load(DOCTOR_CHECK, "live_testing_check")

    def install_hook(self) -> None:
        (self.claude / "hooks").mkdir(exist_ok=True)
        (self.claude / "hooks" / "live-testing-gate.py").write_text("# installed\n")

    def test_silent_when_the_gate_is_not_installed(self):
        self.assertEqual(self.check.run(self.claude), [])

    def test_warns_when_there_is_no_config_file(self):
        self.install_hook()
        findings = self.check.run(self.claude)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["check"], "live_testing")
        self.assertEqual(findings[0]["severity"], "warn")
        self.assertIn("ccgm-machine-id --write-runner", findings[0]["detail"])

    def test_errors_on_a_config_that_cannot_be_parsed(self):
        self.install_hook()
        for text in ("{not json", "{}", '{"runner_uuid": 3}'):
            self.write_config(text)
            with self.subTest(config=text):
                findings = self.check.run(self.claude)
                self.assertEqual([f["severity"] for f in findings], ["error"])

    def test_clean_with_a_valid_config(self):
        self.install_hook()
        self.write_config(json.dumps({"runner_uuid": RUNNER}))
        self.assertEqual(self.check.run(self.claude), [])

    def test_loader_prints_the_warning(self):
        self.install_hook()
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        proc = subprocess.run(
            [sys.executable, str(DOCTOR_CLI), "checks", "--check", "live_testing", "--claude-dir", str(self.claude)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("live_testing", proc.stdout)
        self.assertIn("live-testing.json", proc.stdout)


if __name__ == "__main__":
    unittest.main()
