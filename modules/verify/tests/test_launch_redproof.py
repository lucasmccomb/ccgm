"""ccgm-verify-criteria launch and red-proof."""
import json
import unittest

from helpers import KitCase, UNIT, sha256_file


class LaunchTests(KitCase):
    def setUp(self):
        super().setUp()
        self.make_repo()

    def test_launch_writes_record_and_spec_copy(self):
        r = self.launch()
        run = self.run_dir()
        rec = json.loads((run / "launch.json").read_text())
        self.assertEqual(rec["base_sha"], self.base)
        self.assertEqual(rec["spec_sha256"], sha256_file(self.spec))
        self.assertEqual(rec["unit"], UNIT)
        copy = run / "spec.json"
        self.assertEqual(copy.read_bytes(), self.spec.read_bytes())

    def test_launch_base_is_head_at_launch_time(self):
        self.write("extra.txt", "x\n")
        head = self.commit("later test-author commit")
        self.launch()
        rec = json.loads((self.run_dir() / "launch.json").read_text())
        self.assertEqual(rec["base_sha"], head)
        self.assertNotEqual(head, self.base)

    def test_launch_refuses_a_spec_that_fails_lint(self):
        spec = self.good_spec()
        spec["criteria"].append({"id": "AC-2", "text": "prose only"})
        self.spec.write_text(json.dumps(spec))
        r = self.criteria("launch", self.spec, "--unit", UNIT)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertFalse((self.run_dir() / "launch.json").exists())

    def test_launch_unit_must_match_spec_unit(self):
        r = self.criteria("launch", self.spec, "--unit", "U-999")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertFalse((self.run_dir("U-999") / "launch.json").exists())

    def test_launch_does_not_write_a_receipt(self):
        self.launch()
        self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_launch_requires_unit_flag(self):
        self.assertNotEqual(self.criteria("launch", self.spec).rc, 0)


class RedProofTests(KitCase):
    def setUp(self):
        super().setUp()
        self.make_repo()

    def test_all_verifies_failing_on_base_passes(self):
        r = self.criteria("red-proof", self.spec, "--base", self.base, "--json")
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(r.json()["already_passing"], [])

    def test_runs_on_the_base_commit_not_the_working_tree(self):
        self.build_impl()  # working tree and HEAD are green now
        r = self.criteria("red-proof", self.spec, "--base", self.base, "--json")
        self.assertEqual(r.rc, 0, r.text)

    def test_fails_when_a_verify_already_passes_on_base(self):
        head = self.build_impl()
        r = self.criteria("red-proof", self.spec, "--base", head, "--json")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertEqual(sorted(r.json()["already_passing"]), ["AC-1", "NC-1"])

    def test_fails_when_only_one_verify_passes_on_base(self):
        self.write("impl.txt", "feature\n")
        mid = self.commit("half")
        r = self.criteria("red-proof", self.spec, "--base", mid, "--json")
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertEqual(r.json()["already_passing"], ["AC-1"])

    def test_unknown_base_fails(self):
        self.assertNotEqual(self.criteria("red-proof", self.spec, "--base", "f" * 40).rc, 0)

    def test_leaves_the_working_tree_and_head_alone(self):
        before = self.git("status", "--porcelain")
        self.criteria("red-proof", self.spec, "--base", self.base)
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_writes_no_receipt(self):
        self.criteria("red-proof", self.spec, "--base", self.base)
        self.assertFalse(list(self.ccgm_home.rglob("receipt.json")))


if __name__ == "__main__":
    unittest.main()
