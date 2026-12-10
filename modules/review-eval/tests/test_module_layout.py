"""review-eval ships the files its manifest lists, and the CLI shows help."""
import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path

from helpers import CLI, MODULE, cli, load_cli


class LayoutTests(unittest.TestCase):
    def test_cli_is_executable_python(self):
        self.assertTrue(os.access(CLI, os.X_OK))
        self.assertTrue(CLI.read_text().startswith("#!/usr/bin/env python3"))

    def test_manifest_lists_existing_files(self):
        m = json.loads((MODULE / "module.json").read_text())
        self.assertEqual(m["name"], "review-eval")
        for f in m["files"]:
            with self.subTest(f):
                self.assertTrue((MODULE / f).is_file())

    def test_judge_prompt_has_both_placeholders(self):
        text = (MODULE / "skills/review-eval/references/judge-prompt.md").read_text()
        self.assertIn("{{KEY}}", text)
        self.assertIn("{{FINDING}}", text)

    def test_disprove_prompt_has_the_pattern_placeholder(self):
        text = (MODULE / "skills/mine-misses/references/disprove-prompt.md").read_text()
        self.assertIn("{{PATTERN}}", text)
        self.assertIn('"disproved"', text)

    def test_help_lists_the_commands(self):
        out = cli("--help").stdout
        for c in ("build", "controls", "run", "judge", "score", "outcomes"):
            self.assertIn(c, out)


class DefaultReviewerTests(unittest.TestCase):
    """The reviewer runs inside an evaluated repo: its settings and hooks must not load unchecked."""

    def setUp(self):
        self.m = load_cli()

    def test_default_command_has_no_bypass_permissions(self):
        self.assertNotIn("bypassPermissions", self.m.DEFAULT_REVIEWER)
        self.assertNotIn("dangerously", self.m.DEFAULT_REVIEWER)

    def test_default_command_skips_repo_settings_and_mcp_and_lists_tools(self):
        argv = shlex.split(self.m.DEFAULT_REVIEWER)
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "user")
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        tools = argv[argv.index("--allowedTools") + 1].split(",")
        self.assertIn("Edit(.context/**)", tools)
        self.assertNotIn("Write", tools)
        self.assertNotIn("Bash", tools)

    def test_default_command_allows_only_read_only_git_and_denies_config_forms(self):
        argv = shlex.split(self.m.DEFAULT_REVIEWER)
        tools = argv[argv.index("--allowedTools") + 1].split(",")
        git_rules = [t for t in tools if t.startswith("Bash")]
        self.assertEqual(sorted(git_rules), sorted(f"Bash(git {s}:*)" for s in
                                                   ("diff", "log", "show", "rev-parse", "blame")))
        self.assertFalse([t for t in tools if t in ("Bash(git *)", "Bash(git:*)", "Bash(*)")])
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        for rule in ("Bash(git config:*)", "Bash(git -c:*)", "Bash(git --exec-path:*)", "Bash(git --config-env:*)",
                     "Bash(git * --output*)", "Bash(git * --ext-diff*)", "Bash(git * --textconv*)",
                     "Bash(git * --no-index*)"):
            self.assertIn(rule, denied)

    def test_git_safe_env_disables_system_and_user_config_and_pager(self):
        e = self.m.GIT_SAFE_ENV
        self.assertEqual((e["GIT_CONFIG_NOSYSTEM"], e["GIT_CONFIG_GLOBAL"], e["GIT_PAGER"]),
                         ("1", "/dev/null", "cat"))
        # GIT_CONFIG_COUNT entries override the repo's own config for the reviewer's git calls
        pairs = {e[f"GIT_CONFIG_KEY_{i}"]: e[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))}
        self.assertEqual(pairs, {"core.hooksPath": "/dev/null", "core.fsmonitor": "false"})

    def test_runner_git_calls_disable_hooks_and_fsmonitor(self):
        self.assertIn("core.hooksPath=/dev/null", self.m.GIT)
        self.assertIn("core.fsmonitor=false", self.m.GIT)

    def test_unsafe_reviewer_is_the_only_one_with_bypass(self):
        self.assertIn("bypassPermissions", self.m.UNSAFE_REVIEWER)

    def test_unsafe_bypass_flag_swaps_the_command_and_rejects_a_custom_reviewer(self):
        with tempfile.TemporaryDirectory() as d:
            ev = Path(d)
            (ev / "evalset.json").write_text(json.dumps({"examples": []}))
            p = cli("run", "--evalset", ev, "--reviewer", "true", "--unsafe-bypass")
            self.assertEqual(p.returncode, 2)
            self.assertIn("--unsafe-bypass", p.stderr)


if __name__ == "__main__":
    unittest.main()
