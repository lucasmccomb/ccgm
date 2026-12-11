#!/usr/bin/env python3
"""Tests for the commit verification stamp and gate (lib/verification_gate.py
and its dispatcher check). The hook runs as a subprocess under a throwaway
HOME whose ~/.claude/lib and ~/.claude/hooks point at this checkout."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_MODULE = os.path.abspath(os.path.join(_HERE, ".."))
_LIB = os.path.join(_MODULE, "lib")
_HOOKS = os.path.join(_MODULE, "hooks")
DISPATCH = os.path.join(_HOOKS, "pretooluse-bash-dispatch.py")


def use(name, inp, uid):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": uid, "name": name, "input": inp}]}}


def result(uid, error=False):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": uid, "is_error": error, "content": "x"}]}}


def bash(cmd, uid):
    return use("Bash", {"command": cmd}, uid)


def skill(name, uid):
    return use("Skill", {"skill": name}, uid)


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.home = os.path.join(self.root, "home")
        claude = os.path.join(self.home, ".claude")
        os.makedirs(claude)
        for name, src in (("lib", _LIB), ("hooks", _HOOKS)):
            os.symlink(src, os.path.join(claude, name))
        self.claude = claude
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        for args in (["init", "-q"], ["checkout", "-q", "-b", "1215-test"],
                     ["config", "user.email", "t@example.com"], ["config", "user.name", "T"],
                     ["commit", "-q", "--allow-empty", "-m", "#1: init"]):
            subprocess.run(["git", "-C", self.repo] + args, check=True, capture_output=True)
        self.transcript = os.path.join(self.root, "t.jsonl")
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home

    def tearDown(self):
        if self._old_home is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    def write_transcript(self, *entries):
        with open(self.transcript, "w") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")

    def set_mode(self, mode):
        with open(os.path.join(self.claude, "verification-gate.json"), "w") as fh:
            json.dump({"mode": mode}, fh)

    def log_lines(self):
        path = os.path.join(self.claude, "verification-gate", "log.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def run_hook(self, command, session="s1", bypass=True, transcript=True, mode=None):
        payload = {
            "tool_name": "Bash", "tool_input": {"command": command, "description": "d"},
            "cwd": self.repo, "session_id": session, "tool_use_id": "current",
            "permission_mode": mode or ("bypassPermissions" if bypass else "default"),
        }
        if transcript:
            payload["transcript_path"] = self.transcript
        env = dict(os.environ, HOME=self.home, CCGM_HOOKS_DIR=_HOOKS)
        env.pop("ALLOW_MAIN_COMMIT", None)
        return subprocess.run([sys.executable, DISPATCH], input=json.dumps(payload),
                              capture_output=True, text=True, env=env)

    def updated_command(self, proc):
        if not proc.stdout.strip():
            return None
        return json.loads(proc.stdout)["hookSpecificOutput"].get("updatedInput", {}).get("command")


COMMIT = 'git commit -m "#1215: change"'


class TranscriptKinds(Env):
    def kinds(self, *entries, command=COMMIT):
        self.write_transcript(*entries)
        sys.path.insert(0, _LIB)
        import verification_gate as vg
        return vg.observed_kinds(self.transcript, command)

    def test_verify_skill(self):
        self.assertEqual(self.kinds(skill("verify", "a")), ["verify"])

    def test_verify_prefixed_skill(self):
        self.assertEqual(self.kinds(skill("verify-ui", "a")), ["verify"])

    def test_not_verify_lookalike(self):
        self.assertEqual(self.kinds(skill("verification-rules", "a")), [])

    def test_review_skills(self):
        for name in ("ce-review", "code-review", "review-pr", "pr-review-toolkit:review-pr"):
            self.assertEqual(self.kinds(skill(name, "a")), ["review"], name)

    def test_test_commands(self):
        for cmd in ("pytest -q", "python3 -m pytest tests/", "python3 -m unittest", "npm test",
                    "pnpm run test:run", "npx vitest run", "jest --ci", "go test ./...",
                    "cargo test", "bats tests/", "bash tests/test-modules.sh",
                    "cd pkg && pnpm test", "CI=1 npm test"):
            self.assertEqual(self.kinds(bash(cmd, "a"), result("a")), ["tests"], cmd)

    def test_non_test_commands(self):
        for cmd in ("grep pytest README.md", "echo go test", "ls tests/", "npm install"):
            self.assertEqual(self.kinds(bash(cmd, "a"), result("a")), [], cmd)

    def test_failed_test_run_does_not_count(self):
        self.assertEqual(self.kinds(bash("pytest", "a"), result("a", error=True)), [])

    def test_all_kinds_in_stable_order(self):
        got = self.kinds(bash("pytest", "a"), result("a"), skill("code-review", "b"),
                         skill("verify", "c"))
        self.assertEqual(got, ["verify", "review", "tests"])

    def test_previous_commit_resets_window(self):
        got = self.kinds(skill("verify", "a"), bash(COMMIT, "b"), result("b"),
                         bash("ls", "c"), result("c"))
        self.assertEqual(got, [])

    def test_work_after_previous_commit_counts(self):
        got = self.kinds(skill("verify", "a"), bash(COMMIT, "b"), result("b"),
                         bash("pytest", "c"), result("c"))
        self.assertEqual(got, ["tests"])

    def test_blocked_commit_does_not_reset_window(self):
        got = self.kinds(skill("verify", "a"), bash(COMMIT, "b"), result("b", error=True))
        self.assertEqual(got, ["verify"])

    def test_current_commit_already_in_transcript_does_not_reset(self):
        got = self.kinds(skill("verify", "a"), bash(COMMIT, "b"))
        self.assertEqual(got, ["verify"])

    def test_user_slash_command(self):
        entry = {"type": "user", "message": {"role": "user", "content":
                 "<command-name>/verify</command-name>"}}
        self.assertEqual(self.kinds(entry), ["verify"])

    def test_unreadable_transcript_is_none(self):
        sys.path.insert(0, _LIB)
        import verification_gate as vg
        self.assertIsNone(vg.observed_kinds(os.path.join(self.root, "missing.jsonl")))


class CommitDetection(Env):
    def lib(self):
        sys.path.insert(0, _LIB)
        import verification_gate as vg
        return vg

    def test_not_commits_get_no_trailer(self):
        vg = self.lib()
        for cmd in ('gh pr create --body "git commit later"', 'echo "git commit"',
                    "git commit-tree abc", "echo git commit", 'git log --grep "commit"',
                    'git "commit'):
            self.assertIsNone(vg.insert_trailer(cmd, cmd, "none"), cmd)
            self.assertFalse(vg.is_commit_segment(cmd), cmd)

    def test_commits_with_prefixes_and_global_options(self):
        vg = self.lib()
        for cmd in ("git commit -m x", "FOO=1 git -C repo commit -m x", "command git commit -m x",
                    "env A=1 git -c user.name=x commit -m x", "git --no-pager commit -m x",
                    "/usr/bin/git commit -m x", "git commit"):
            self.assertTrue(vg.is_commit_segment(cmd), cmd)
        self.assertEqual(
            vg.insert_trailer("FOO=1 git -C repo commit -m x", "FOO=1 git -C repo commit -m x", "none"),
            'FOO=1 git -C repo commit --trailer "Verified: none" -m x')

    def test_trailer_goes_after_second_segments_commit_only(self):
        self.write_transcript()
        cmd = 'git add . && git commit -m "#1215: git commit wording"'
        new = self.updated_command(self.run_hook(cmd))
        self.assertEqual(new, 'git add . && git commit --trailer "Verified: none" '
                              '-m "#1215: git commit wording"')
        self.assertEqual(new.count("--trailer"), 1)

    def test_rewrite_that_changes_argv_elsewhere_is_skipped(self):
        vg = self.lib()
        seg = 'git commit -m "a b"'
        # Pretend the commit word ended inside the quoted message.
        orig = vg.commit_end
        vg.commit_end = lambda s: s.index("a b") + 1
        try:
            self.assertIsNone(vg.insert_trailer(seg, seg, "none"))
        finally:
            vg.commit_end = orig
        end = orig(seg)
        good = seg[:end] + ' --trailer "Verified: none"' + seg[end:]
        self.assertTrue(vg.argv_gains_only_trailer(seg, good, end, "none"))
        for bad in (seg[:end] + ' --trailer "Verified: none" -a' + seg[end:],
                    seg[:end] + ' --trailer "Verified: none"x' + seg[end:],
                    seg[:end] + ' --trailer "Verified: other"' + seg[end:],
                    good.replace("a b", "a c")):
            self.assertFalse(vg.argv_gains_only_trailer(seg, bad, end, "none"), bad)

    def test_heredoc_with_apostrophe_is_still_stamped(self):
        self.write_transcript()
        cmd = 'git commit -m "$(cat <<\'EOF\'\n#1215: don\'t break\nEOF\n)"'
        self.assertEqual(self.updated_command(self.run_hook(cmd)).count("--trailer"), 1)

    def test_heredoc_body_is_unchanged(self):
        self.write_transcript()
        cmd = 'git commit -m "$(cat <<\'EOF\'\n#1215: git commit wording\n\nbody\nEOF\n)"'
        new = self.updated_command(self.run_hook(cmd))
        self.assertEqual(new.count("--trailer"), 1)
        self.assertEqual(new.replace(' --trailer "Verified: none"', "", 1), cmd)

    def test_non_commit_commands_through_the_hook_are_not_rewritten(self):
        self.write_transcript()
        for cmd in ('gh pr create --body "git commit later"', 'echo "git commit"',
                    "git commit-tree abc"):
            proc = self.run_hook(cmd)
            self.assertIsNone(self.updated_command(proc), cmd)
        self.assertEqual(self.log_lines(), [])

    def test_quoted_commit_text_does_not_reset_window(self):
        entries = [skill("verify", "a"), bash('echo "git commit"', "b"), result("b"),
                   bash("ls", "c"), result("c")]
        self.write_transcript(*entries)
        self.assertEqual(self.lib().observed_kinds(self.transcript), ["verify"])


class VerdictRecheck(Env):
    """The rewritten command is judged again; a different verdict drops the rewrite."""

    def settings(self, allow=(), deny=()):
        with open(os.path.join(self.claude, "settings.json"), "w") as fh:
            json.dump({"permissions": {"allow": [f"Bash({a})" for a in allow],
                                       "deny": [f"Bash({d})" for d in deny]}}, fh)

    def decision(self, proc):
        return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else {}

    def setUp(self):
        super().setUp()
        self.write_transcript(skill("verify", "a"))

    def test_allowed_before_and_after_keeps_rewrite(self):
        self.settings(allow=["git commit:*"])
        out = self.decision(self.run_hook(COMMIT, bypass=False))
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertIn("Verified: verify", out["updatedInput"]["command"])

    def test_lexer_reads_the_stamped_commit_without_ambiguity(self):
        sys.path.insert(0, _LIB)
        from shell_segments import segment_command
        cmd = 'git commit --trailer "Verified: verify,tests" -m "#1215: change"'
        self.assertEqual(segment_command(cmd), ([cmd], False))

    def test_allow_pattern_that_only_matches_original_drops_rewrite(self):
        self.settings(allow=["git commit -m:*"])
        out = self.decision(self.run_hook(COMMIT, bypass=False))
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertNotIn("updatedInput", out)

    def test_deny_pattern_that_only_matches_rewrite_drops_rewrite(self):
        self.settings(allow=["git commit:*"], deny=["git commit --trailer:*"])
        out = self.decision(self.run_hook(COMMIT, bypass=False))
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertNotIn("updatedInput", out)

    def test_bypass_pass_verdict_unchanged_keeps_rewrite(self):
        out = self.decision(self.run_hook(COMMIT, bypass=True))
        self.assertIn("updatedInput", out)

    def test_pass_verdict_rewrite_allowed_only_in_bypass_permissions(self):
        out = self.decision(self.run_hook(COMMIT, mode="bypassPermissions"))
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertIn("Verified: verify", out["updatedInput"]["command"])

    def test_pass_verdict_rewrite_dropped_in_other_modes(self):
        for mode in ("auto", "dontAsk", "default", "acceptEdits"):
            proc = self.run_hook(COMMIT, mode=mode)
            self.assertEqual(proc.returncode, 0, mode)
            self.assertEqual(proc.stdout.strip(), "", mode)

    def test_rewrite_is_still_logged_once(self):
        self.settings(allow=["git commit -m:*"])
        self.run_hook(COMMIT, bypass=False)
        self.assertEqual(len(self.log_lines()), 1)


class ModeHandling(Env):
    def lib(self):
        sys.path.insert(0, _LIB)
        import verification_gate as vg
        return vg

    def test_default_is_observe(self):
        self.assertEqual(self.lib().read_mode(), "observe")

    def test_modes_read_from_file(self):
        for mode in ("off", "observe", "enforce"):
            self.set_mode(mode)
            self.assertEqual(self.lib().read_mode(), mode)

    def test_bad_mode_or_file_falls_back_to_observe(self):
        with open(os.path.join(self.claude, "verification-gate.json"), "w") as fh:
            fh.write('{"mode": "strict"}')
        self.assertEqual(self.lib().read_mode(), "observe")
        with open(os.path.join(self.claude, "verification-gate.json"), "w") as fh:
            fh.write("not json")
        self.assertEqual(self.lib().read_mode(), "observe")

    def test_off_does_nothing(self):
        self.set_mode("off")
        self.write_transcript(skill("verify", "a"))
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(self.updated_command(proc))
        self.assertEqual(self.log_lines(), [])


class HookEndToEnd(Env):
    def test_observe_stamps_and_logs(self):
        self.write_transcript(skill("verify", "a"), bash("pytest", "b"), result("b"))
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.updated_command(proc),
                         'git commit --trailer "Verified: verify,tests" -m "#1215: change"')
        (line,) = self.log_lines()
        self.assertEqual((line["stamp"], line["would_block"], line["branch"], line["mode"]),
                         ("verify,tests", False, "1215-test", "observe"))
        self.assertTrue(os.path.samefile(line["repo"], self.repo))

    def test_observe_never_blocks_a_none_commit(self):
        self.write_transcript()
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Verified: none", self.updated_command(proc))
        (line,) = self.log_lines()
        self.assertEqual((line["stamp"], line["would_block"]), ("none", True))

    def test_chained_command_only_commit_segment_is_stamped(self):
        self.write_transcript()
        proc = self.run_hook(f"git add -A && {COMMIT}")
        self.assertEqual(self.updated_command(proc),
                         'git add -A && git commit --trailer "Verified: none" -m "#1215: change"')

    def test_stamp_is_not_caught_by_attribution_check(self):
        self.write_transcript(skill("verify", "a"))
        first = self.updated_command(self.run_hook(COMMIT))
        proc = self.run_hook(first)  # the stamped command passes every git rule
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_default_mode_without_allow_is_not_widened(self):
        # Nothing approved the command: a rewrite must not approve it either.
        self.write_transcript(skill("verify", "a"))
        proc = self.run_hook(COMMIT, bypass=False)
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(self.updated_command(proc))
        self.assertEqual(len(self.log_lines()), 1)

    def test_amend_without_message_is_skipped(self):
        self.write_transcript()
        proc = self.run_hook("git commit --amend --no-edit")
        self.assertIsNone(self.updated_command(proc))
        self.assertEqual(self.log_lines(), [])

    def test_amend_with_message_is_stamped(self):
        self.write_transcript()
        proc = self.run_hook('git commit --amend -m "#1215: reword"')
        self.assertIn("Verified: none", self.updated_command(proc))

    def test_non_commit_commands_are_untouched(self):
        self.write_transcript()
        proc = self.run_hook("git status")
        self.assertEqual(proc.stdout.strip(), "")
        self.assertEqual(self.log_lines(), [])

    def test_self_declared_trailer_is_not_duplicated(self):
        self.write_transcript(skill("verify", "a"))
        proc = self.run_hook('git commit -m "#1215: x" --trailer "Verified: verify"')
        self.assertIsNone(self.updated_command(proc))
        self.assertTrue(self.log_lines()[0]["self_declared"])

    def test_heredoc_commit_keeps_valid_shape(self):
        self.write_transcript(skill("verify", "a"))
        cmd = 'git commit -m "$(cat <<\'EOF\'\n#1215: change\n\nbody\nEOF\n)"'
        proc = self.run_hook(cmd)
        new = self.updated_command(proc)
        self.assertTrue(new.startswith('git commit --trailer "Verified: verify" -m "$(cat'))

    def test_missing_transcript_fails_open(self):
        proc = self.run_hook(COMMIT, transcript=False)
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, ""))
        self.assertEqual(self.log_lines(), [])

    def test_unreadable_transcript_fails_open_even_in_enforce(self):
        self.set_mode("enforce")
        proc = self.run_hook(COMMIT)  # transcript file does not exist
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.log_lines(), [])


class Enforce(Env):
    def setUp(self):
        super().setUp()
        self.set_mode("enforce")
        self.write_transcript()

    def test_none_commit_is_blocked(self):
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Unverified:", proc.stderr)
        self.assertTrue(self.log_lines()[0]["blocked"])

    def test_verified_commit_passes(self):
        self.write_transcript(skill("code-review", "a"))
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Verified: review", self.updated_command(proc))

    def test_unverified_line_allows_and_is_stamped_none(self):
        cmd = 'git commit -m "#1215: docs" -m "Unverified: docs only, nothing to run"'
        proc = self.run_hook(cmd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Verified: none", self.updated_command(proc))
        line = self.log_lines()[0]
        self.assertEqual((line["would_block"], line["unverified"]), (False, True))

    def test_unverified_line_in_heredoc_allows(self):
        cmd = 'git commit -m "$(cat <<\'EOF\'\n#1215: docs\n\nUnverified: docs only\nEOF\n)"'
        self.assertEqual(self.run_hook(cmd).returncode, 0)

    def test_empty_unverified_reason_does_not_bypass(self):
        cmd = 'git commit -m "#1215: docs" -m "Unverified:"'
        self.assertEqual(self.run_hook(cmd).returncode, 2)

    def test_third_commit_in_a_session_is_let_through(self):
        codes = [self.run_hook(COMMIT, session="s9").returncode for _ in range(4)]
        self.assertEqual(codes, [2, 2, 0, 2])
        logged = self.log_lines()
        self.assertTrue(logged[2]["escaped"])
        self.assertNotIn("blocked", logged[2])

    def test_block_counts_are_per_session(self):
        self.run_hook(COMMIT, session="a")
        self.run_hook(COMMIT, session="a")
        self.assertEqual(self.run_hook(COMMIT, session="b").returncode, 2)

    def test_block_survives_default_permission_mode(self):
        self.assertEqual(self.run_hook(COMMIT, bypass=False).returncode, 2)


class FailOpen(Env):
    def test_internal_error_passes(self):
        self.set_mode("enforce")
        self.write_transcript()
        # Break the log directory: a file where the directory should be.
        open(os.path.join(self.claude, "verification-gate"), "w").close()
        proc = self.run_hook(COMMIT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
