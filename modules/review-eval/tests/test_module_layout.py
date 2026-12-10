"""review-eval ships the files its manifest lists, and the CLI shows help."""
import json
import os
import unittest

from helpers import CLI, MODULE, cli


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

    def test_help_lists_the_five_commands(self):
        out = cli("--help").stdout
        for c in ("build", "controls", "run", "judge", "score"):
            self.assertIn(c, out)


if __name__ == "__main__":
    unittest.main()
