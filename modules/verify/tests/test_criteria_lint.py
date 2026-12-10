"""ccgm-verify-criteria lint: the plan gate for criteria files."""
import copy
import json
import unittest

from helpers import KitCase, UNIT


class LintTests(KitCase):
    def setUp(self):
        super().setUp()
        self.make_repo()

    def lint(self, spec, name="spec.json"):
        p = self.tmp / name
        p.write_text(json.dumps(spec))
        return self.criteria("lint", p, "--json")

    def test_good_spec_passes(self):
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue(r.json()["ok"])

    def test_prose_only_criterion_fails(self):
        spec = self.good_spec()
        spec["criteria"].append({"id": "AC-2", "text": "The page feels fast"})
        r = self.lint(spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertFalse(r.json()["ok"])
        self.assertIn("AC-2", json.dumps(r.json()["errors"]))

    def test_rubric_only_criterion_is_accepted(self):
        spec = self.good_spec()
        spec["criteria"].append(
            {"id": "J-1", "text": "Looks consistent", "kind": "judge", "rubric": "rubrics/a.md"})
        self.assertEqual(self.lint(spec).rc, 0)

    def test_no_negative_criterion_fails(self):
        spec = self.good_spec()
        spec["criteria"] = [c for c in spec["criteria"] if c.get("kind") != "negative"]
        r = self.lint(spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("negative", json.dumps(r.json()["errors"]))

    def test_empty_protected_paths_fails(self):
        spec = self.good_spec()
        spec["protected_paths"] = []
        r = self.lint(spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("protected_paths", json.dumps(r.json()["errors"]))

    def test_missing_protected_paths_fails(self):
        spec = self.good_spec()
        del spec["protected_paths"]
        self.assertNotEqual(self.lint(spec).rc, 0)

    def test_spec_file_is_protected_by_rule(self):
        # The spec is not in protected_paths. Lint still passes and reports
        # it in the effective list, repo-relative.
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn(f"specs/{UNIT}.json", self.good_spec()["protected_paths"])
        self.assertIn(f"specs/{UNIT}.json", r.json().get("protected_paths", []))

    def test_unreadable_or_invalid_json_fails(self):
        p = self.tmp / "bad.json"
        p.write_text("{not json")
        self.assertNotEqual(self.criteria("lint", p).rc, 0)
        self.assertNotEqual(self.criteria("lint", self.tmp / "missing.json").rc, 0)

    def test_duplicate_criterion_ids_fail(self):
        spec = self.good_spec()
        spec["criteria"].append(copy.deepcopy(spec["criteria"][0]))
        self.assertNotEqual(self.lint(spec).rc, 0)

    def test_verify_without_cmd_fails(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"] = {"expect_exit": 0}
        self.assertNotEqual(self.lint(spec).rc, 0)

    def test_lint_writes_no_receipt_and_no_run_folder(self):
        self.criteria("lint", self.spec)
        self.assertFalse((self.ccgm_home / "verify").exists())


if __name__ == "__main__":
    unittest.main()
