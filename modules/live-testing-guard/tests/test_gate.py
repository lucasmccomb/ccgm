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

    def test_simctl_verbs_denied_with_or_without_xcrun(self):
        rows = [
            "simctl launch booted com.example.app",
            "/usr/bin/simctl boot SOME-DEVICE",
            "env X=1 simctl io booted screenshot x.png",
            "xcrun -r simctl boot SOME-DEVICE",
            "xcrun --run simctl launch booted com.example.app",
            "xcrun -sdk iphonesimulator -r simctl openurl booted https://example.com",
            "sudo xcrun --run simctl io booted recordVideo x.mp4",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, OTHER))
                self.assertIsNone(self.decide(command, RUNNER))
        for command in ("simctl list devices", "xcrun -r simctl bootstatus booted"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, OTHER))

    def test_osascript_denied_off_runner_unless_inline_script_matches_the_allowlist(self):
        denied = [
            "osascript script.scpt",
            "osascript /tmp/a.applescript",
            "osascript",
            "osascript -i",
            "echo 'beep' | osascript",
            "osascript <<EOF\nreturn 1\nEOF",
            "osascript -e 'return 1' extra.scpt",
            "osascript -e \"$SCRIPT\"",
            "osascript -e 'tell application \"Finder\" to get name'",
            "osascript -e 'tell app \"System Events\" to get name'",
            "osascript -e 'display dialog \"hi\"'",
            "osascript -e 'beep'",
            "osascript -e 'say \"x\"'",
            "osascript -e 'set volume 0'",
            "osascript -e 'do shell script \"id\"'",
            "osascript -e 'return (do shell script \"id\")'",
            "osascript -e 'return \"a\" & (do shell script \"id\")'",
            "osascript -e 'display notification \"x\"; beep'",
            "osascript -e 'display notification \"x\" & (do shell script \"id\")'",
            "osascript -e 'return 1' -e 'beep'",
            "osascript -l JavaScript -e '1+1'",
            "osascript -l AppleScript -e 'return 1'",
            "osascript -s h -e 'return 1'",
            "osascript -e 'return \"$HOME\"'",
            "osascript -e 'return \"a\\\"b\"'",
            "osascript -e 'ACTIVATE'",
            "osascript -e 'key code 36'",
            "bash -c 'osascript -e \"return 1\"'",
            "osascript -e 'return 1' | xargs echo $(",
        ]
        for command in denied:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, OTHER))
                self.assertIsNone(self.decide(command, RUNNER))
        allowed = [
            "osascript -e 'return 1'",
            "osascript -e 'return \"hello world\"'",
            "osascript -e 'display notification \"done\"'",
            "osascript -e 'display notification \"done\" with title \"CI\"'",
            "osascript -e 'display notification \"done\" with title \"CI\" subtitle \"x\"'",
            "osascript -e 'return 1' -e 'return 2'",
            "/usr/bin/osascript -e 'return 3.5'",
            "env X=1 osascript -e 'return -2'",
        ]
        for command in allowed:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, OTHER))

    def config_commands(self):
        c = str(self.config)
        return [
            f"rm {c}", f"rm -f {c}", f"mv {c} /tmp/x", f"cp /tmp/x {c}", f"echo '{{}}' > {c}",
            f"echo '{{}}' >> {c}", f"echo hi >| {c}", f"cat /tmp/x | tee {c}", f"truncate -s 0 {c}",
            f"chmod 000 {c}", f"sed -i '' s/a/b/ {c}", f"python3 -c 'open(\"{c}\", \"w\")'",
            f"ln -sf /dev/null {c}", f"dd if=/dev/null of={c}", "rm ~/.claude/live-testing.json",
            "rm $HOME/.claude/live-testing.json", f"rm {self.claude}/../.claude/live-testing.json",
            f"cd {self.claude} && rm live-testing.json", f"rm {self.claude}/live-\"testing\".json",
            f"npm test && rm {c}", f"sudo rm {c}", f"env X=1 /bin/rm {c}", "rm \"$DIR/live-testing.json\"",
            "RM LIVE-TESTING.JSON", "rm Live-Testing.json",
            "pushd +1; rm live-testing.json",
            "printf 'rm ~/.claude/live-testing.json' |& sh",
            "fish -c 'rm ~/.claude/live-testing.json'",
            f"rg --pre sh x {c}", f"cat {c} | xargs rm", f"cat {c} > /tmp/x", f"cat {c}; ls", f"cat {c} && ls",
            f"cat {c} & ls", f"cat {c} $X", f"less {c}", f"jq . {c}", f"grep runner {c}", f"git log -- {c}",
            "echo live-testing.json", f"cp {c} /tmp/backup.json", f"ln -s {c} /tmp/l", f"cat {c} | head",
            f"ls {c} extra | sh", "x=" + "a" * 20000 + "; ls live-testing.json",
            "bash -c 'rm ~/.claude/live-testing.json'", "echo 'unterminated && cat live-testing.json",
        ]

    def test_command_text_naming_the_config_is_denied_on_any_machine(self):
        for command in self.config_commands():
            with self.subTest(command=command[:80]):
                for uuid in (OTHER, RUNNER):
                    self.assertIsNotNone(self.decide(command, uuid))

    def test_a_single_plain_read_only_command_may_name_the_config(self):
        c, d = str(self.config), str(self.claude)
        for command in (f"cat {c}", f"head -n 1 {c}", f"tail {c}", f"wc -c {c}", f"stat {c}",
                        f"ls -l {c}", f"file {c}", f"ls {d}", "cat ~/.claude/live-testing.json"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, OTHER), command)

    def test_the_gate_is_fully_off_with_no_config_file(self):
        self.config.unlink()
        rows = [
            f"echo '{{}}' > {self.config}", "rm ~/.claude/live-testing.json", "open -a Safari", "rm -rf ~/.claude",
            "grep -rn foo ~/.claude", "git commit -m 'docs: live-testing notes'", "tar czf b.tgz ~/.claude",
            f"ccgm-machine-id --write-runner {RUNNER}",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, OTHER), command)

    def test_self_protection_applies_when_the_config_exists_but_is_unusable(self):
        self.write_config("{not json")
        self.assertIsNotNone(self.decide("rm ~/.claude/live-testing.json", OTHER))
        self.assertIsNotNone(self.decide("rm -rf ~/.claude", OTHER))
        self.assertIsNone(self.decide("npm test", OTHER))

    def test_the_self_protection_message_does_not_claim_a_change_it_cannot_see(self):
        reason = self.decide("grep -r x ~/.claude/live-testing.json extra", OTHER)
        self.assertIsNotNone(reason)
        self.assertNotIn("changes", reason)
        self.assertIn("live-testing.json", reason)

    def test_relative_path_to_the_config_is_denied(self):
        for command, cwd in (("rm live-testing.json", self.claude), ("rm ../.claude/./live-testing.json", self.home / "x")):
            got = self.gate.decide(command, uuid_provider=lambda: OTHER, config_path=self.config, cwd=str(cwd))
            self.assertIsNotNone(got, command)

    def test_write_runner_is_denied_on_any_machine(self):
        rows = [
            f"ccgm-machine-id --write-runner {RUNNER}",
            f"{MACHINE_ID} --write-runner {RUNNER}",
            f"~/.claude/bin/ccgm-machine-id --write-runner {RUNNER}",
            f"env X=1 ccgm-machine-id --write-runner {RUNNER}",
            f"python3 {MACHINE_ID} --write-runner {RUNNER}",
            f"npm test && ccgm-machine-id --write-runner {RUNNER}",
            f"bash -c 'ccgm-machine-id --write-runner {RUNNER}'",
        ]
        for command in rows:
            with self.subTest(command=command):
                for uuid in (OTHER, RUNNER):
                    self.assertIsNotNone(self.decide(command, uuid))
        self.assertIsNone(self.decide("ccgm-machine-id", OTHER))

    def test_a_program_that_is_not_read_only_may_not_take_home_or_dot_claude(self):
        d = str(self.claude)
        rows = [
            "rm -rf ~/.claude", "rm -rf ~/.claude/", "rm -rf ~/.claude/*", "rm -rf ~", "rm -rf ~/", "rm -rf ~/*",
            "rm -rf $HOME", "rm -rf ${HOME}/.claude", "rm -rf $HOME/.claude/*", "rm -rf $HOME/",
            "chmod -R 000 ~/.claude", "mv ~/.claude /tmp/x", "tar czf x.tgz ~", "env X=1 rm -rf ~/.claude",
            "sudo rm -rf ~/.claude", "rm -rf /", f"rm -rf {d}", f"rm -rf {d}/", f"rm -rf {d}/*",
            f"cd {d} && rm -rf $HOME", "cp -r ~/.claude /tmp/backup", "rsync -a ~/ /tmp/x", "git -C ~ status",
            f"git -C {d} status",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)
        (self.home / "x").mkdir(exist_ok=True)
        for command, cwd in (("rm -rf .", self.claude), ("rm -rf ../.claude", self.home / "x"),
                             ("rm -rf ..", self.claude), ("rm -rf ../..", self.claude), ("chmod -R 700 .", self.home)):
            with self.subTest(command=command, cwd=str(cwd)):
                got = self.gate.decide(command, uuid_provider=lambda: RUNNER, config_path=self.config, cwd=str(cwd))
                self.assertIsNotNone(got, command)

    def test_a_segment_the_hook_cannot_read_is_denied_when_it_mentions_home_or_dot_claude(self):
        home = os.path.expanduser("~")
        rows = [
            "sudo -s ls ~", "sudo -i rm -x ~/y", "sudo -s rm $HOME/x", "sudo -s rm ${HOME}/x",
            "sudo -i touch ~/.claude/x", f"sudo -s touch {home}/x", "env -S 'ls' rm ~/y",
            "sudo --no-such-option rm ~/y", "timeout --no-such-option 5 rm $HOME",
            "rm " + "a " * 10000 + "~/zzz", "rm " + "a " * 10000 + "$HOME/zzz",
            "rm " + "a " * 10000 + "x/.claude/zzz", "rm " + "a " * 10000 + f"{home}/zzz",
        ]
        for command in rows:
            with self.subTest(command=command[:60]):
                self.assertIsNotNone(self.decide(command, RUNNER), command[:60])
        for command in ("sudo -s ls", "sudo -i make", "rm " + "a " * 10000 + "zzz", "timeout --no-such-option 5 ls"):
            with self.subTest(command=command[:60]):
                self.assertIsNone(self.decide(command, RUNNER), command[:60])

    def test_an_argument_is_checked_as_written_after_equals_and_after_a_short_flag(self):
        rows = [
            "git -C~ status", "git -C~/.claude status", "git -C$HOME status", "make -C${HOME}/.claude",
            "tar --directory=~/.claude -xf x.tar", "tar --directory=~ -xf x.tar", "rsync --files-from=$HOME x y",
            "cp --target-directory=~/.claude x", "tar --path=$HOME/.claude/ x", "chmod --reference=~ x",
            "tar -C~ -xf x.tar", "tar -C${HOME}/ -xf x.tar", "git --work-tree=$HOME/.claude status",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)
        for command in ("git -C~/work status", "tar --directory=~/work -xf x.tar", "make -C~/proj",
                        "cp --target-directory=~/.claude/x x", "git -C /tmp/y status"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)

    def test_the_module_itself_can_be_tested_added_and_edited(self):
        rows = [
            "python3 -m unittest modules/live-testing-guard/tests/test_gate.py",
            "git add modules/live-testing-guard/hooks/live-testing-gate.py",
            "git add modules/live-testing-guard/ && git commit -m '#1: x'",
            "sed -i '' s/a/b/ modules/live-testing-guard/rules/live-testing-guard.md",
            "bash tests/test-modules.sh modules/live-testing-guard",
            "cat modules/live-testing-guard/README.md | head",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)
        for command in ("rm ~/.claude/live-testing.json", "rm modules/live-testing-guard/x/../live-testing.json",
                        "git add live-testing.json", "cat modules/live-testing-guard/x | tee live-testing.json"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)

    def test_cd_pwd_echo_and_printf_may_take_home_unless_they_redirect(self):
        for command in ("cd ~", "cd ~/.claude", "cd $HOME", "pushd ~", "popd", "pwd", "echo ~", "echo $HOME",
                        "printf %s ~/.claude", "cd ~ && npm test", "echo ~ | head"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)
        for command in ("echo ~ > /tmp/x", "printf %s ~ >> /tmp/x", "cd ~ < /tmp/x", "rm ~", "cd ~ && rm -r ~/.claude"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)

    def test_prose_and_commit_messages_that_say_live_testing_pass(self):
        rows = [
            "git commit -m 'fix live-testing config docs'", "git log --grep live-testing", "grep -rn 'live-testing' modules",
            "rg live-testing .", "gh pr create --title 'live-testing doctor check' --body-file /tmp/b.md",
            "echo live-testing", "git checkout -b 1265-live-testing-gate origin/main", "git add live-testing-notes.md",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)
        for command in ("git add live-testing.json", "git log -- LIVE-TESTING.JSON", "cat 'live-'testing.json | head"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)

    def test_inspection_programs_may_take_home_and_dot_claude(self):
        rows = [
            "grep -rn foo ~/.claude", "rg pattern ~/.claude/", "find ~/.claude -name '*.md'", "du -sh ~/.claude",
            "find ~ -maxdepth 2 -name '*.log'", "tree ~/.claude", "jq . ~/.claude/settings.json",
            "diff -r ~/.claude/rules x", "realpath ~", "du -sh ~ | sort", "find $HOME -type f",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)
        for command in ("find ~/.claude -delete", "find ~ -exec rm {} +", "find ~ -execdir x {} ;",
                        "find ~ -ok rm {} ;", "find ~ -fprint /tmp/x", "find ~ -fprintf /tmp/x %p",
                        "find ~ -fls /tmp/y", "rg --pre sh x ~/.claude", "rg --pre=sh x ~"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.decide(command, RUNNER), command)

    def test_a_bare_dot_argument_counts_only_for_programs_that_are_not_read_only(self):
        for cwd in (self.claude, self.home):
            for command in ("grep -rn foo .", "ls ..", "jq . settings.json", "rg foo ../..", "du -sh .", "diff . ..",
                            "find . -name x"):
                with self.subTest(command=command, cwd=str(cwd)):
                    got = self.gate.decide(command, uuid_provider=lambda: RUNNER, config_path=self.config,
                                           cwd=str(cwd))
                    self.assertIsNone(got, command)
        got = self.gate.decide("rm -rf .", uuid_provider=lambda: RUNNER, config_path=self.config, cwd=str(self.claude))
        self.assertIsNotNone(got)

    def test_ordinary_commands_on_files_under_dot_claude_stay_allowed(self):
        wt = self.claude / "worktrees" / "e4"
        wt.mkdir(parents=True)
        rows = [
            "jq . ~/.claude/settings.json | head", "cat ~/.claude/settings.json | jq .", "rm ~/.claude/x.txt",
            f"rm {self.claude}/x.txt", "cp x ~/.claude/y", "ls ~", "ls -la ~/.claude | head", "npm test",
            f"git -C {wt} status", f"cd {wt} && git add modules/*", "cd /nonexistent-dir && npm test", "ls ~/",
            "rm -rf ./build", "rm -rf node_modules", "echo x | sh", "bash tests/x.sh | head",
        ]
        for command in rows:
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command, RUNNER), command)
        got = self.gate.decide("git add .", uuid_provider=lambda: RUNNER, config_path=self.config, cwd=str(wt))
        self.assertIsNone(got)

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

    def test_a_config_that_is_not_utf8_denies_table_commands_and_allows_the_rest(self):
        for raw in (b"\xff\xfe\x00", b"\x80abc", b'{"runner_uuid": "\xff"}'):
            self.config.write_bytes(raw)
            with self.subTest(raw=raw):
                for uuid in (OTHER, RUNNER):
                    self.assertIsNotNone(self.decide("open -a Safari", uuid))
                self.assertIsNone(self.decide("npm test", OTHER))
                self.assertIsNone(self.decide("git status", OTHER))

    def test_a_dangling_symlink_at_the_config_path_denies(self):
        self.config.unlink()
        self.config.symlink_to(self.tmp / "nowhere.json")
        self.assertIsNotNone(self.decide("open -a Safari", RUNNER))
        self.assertIsNone(self.decide("npm test", RUNNER))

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

    def test_a_non_utf8_config_exits_2_not_1(self):
        self.config.write_bytes(b"\xff\xfe\x00")
        proc = self.run_hook("open -a Safari")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(self.run_hook("npm test").returncode, 0)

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

    def test_errors_on_a_config_that_is_not_utf8_or_is_a_dangling_symlink(self):
        self.install_hook()
        self.config.write_bytes(b"\xff\xfe\x00")
        self.assertEqual([f["severity"] for f in self.check.run(self.claude)], ["error"])
        self.config.unlink()
        self.config.symlink_to(self.tmp / "nowhere.json")
        self.assertEqual([f["severity"] for f in self.check.run(self.claude)], ["error"])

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
