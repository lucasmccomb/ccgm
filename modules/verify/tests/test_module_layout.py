"""modules/verify ships the files the epic names, and the CLIs are runnable."""
import json
import os
import unittest

from helpers import CRITERIA, MODULE, RECEIPT, SCHEMAS


class LayoutTests(unittest.TestCase):
    def test_clis_exist_are_executable_python(self):
        for p in (CRITERIA, RECEIPT):
            with self.subTest(p.name):
                self.assertTrue(p.is_file(), f"missing {p}")
                self.assertTrue(os.access(p, os.X_OK), f"{p} not executable")
                self.assertTrue(p.read_text().startswith("#!/usr/bin/env python3"))

    def test_schemas_exist(self):
        for n in ("criteria", "receipt", "verdict"):
            self.assertTrue((SCHEMAS / f"{n}.schema.json").is_file(), n)

    def test_agents_exist_with_frontmatter(self):
        for n in ("test-author", "verifier"):
            p = MODULE / "agents" / f"{n}.md"
            with self.subTest(n):
                self.assertTrue(p.is_file(), f"missing {p}")
                self.assertTrue(p.read_text().startswith("---\n"))
                self.assertIn(f"name: {n}", p.read_text().split("---")[1])

    def test_verifier_agent_runs_the_runner_and_returns_the_receipt_path(self):
        text = (MODULE / "agents" / "verifier.md").read_text()
        self.assertIn("ccgm-verify-criteria run", text)
        self.assertIn("receipt", text)

    def test_module_manifest_lists_every_shipped_file(self):
        m = json.loads((MODULE / "module.json").read_text())
        self.assertEqual(m["name"], "verify")
        for f in ("bin/ccgm-verify-criteria", "bin/ccgm-verify-receipt",
                  "schemas/criteria.schema.json", "schemas/receipt.schema.json",
                  "schemas/verdict.schema.json", "agents/test-author.md", "agents/verifier.md"):
            with self.subTest(f):
                self.assertIn(f, m["files"])


if __name__ == "__main__":
    unittest.main()
